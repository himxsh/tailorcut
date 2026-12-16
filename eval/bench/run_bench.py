"""Run Tailorcut on real labelled data, many times, and check its decisions on data it never saw.

  uv run python eval/bench/run_bench.py [task ...] [--chunks 5] [--chunk-size 160] [--eval-size 1000] [--jobs 4]

Per task (pools come from fetch.py):
- Level 1: the normal product run (convert, tune, gate on a held-out half) on several disjoint
  chunks of the pool. Is the decision stable from chunk to chunk?
- Level 2: every spec those runs produced, frozen and scored on a large evaluation pool that no
  run saw. Does the gate's decision hold on fresh data? (false accepts / false rejects)
- Level 3: the naive spec (option names copied from the code) on the same evaluation pool, and
  the before model's own accuracy against the known answers.
Writes eval/bench/out/<task>/chunk<i>.json and naive.json. Summarise with summarise.py.
Nothing is written into any repository other than this one; no PRs are opened.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
import traceback
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(HERE))

APP = HERE / "app"
DATA = HERE / "data"
OUT = HERE / "out"
WORK = HERE / "work"


def bench_rules(stop_below: float) -> dict:
    from tailorcut.config import load_rules

    rules = load_rules(ROOT / "rules.yaml")
    rules["budget"]["stop_below_usd"] = stop_below
    return rules


def plan_chunks(n_pool: int, chunks: int, size: int, eval_size: int, min_eval: int = 150) -> tuple[int, int, int]:
    """(chunks, chunk size, eval size) that fit the pool, keeping a usable evaluation pool."""
    if n_pool - chunks * size < min_eval:
        size = min(size, 100)  # small datasets: smaller chunks, so there are still several of them
    while chunks > 1 and n_pool - chunks * size < min_eval:
        chunks -= 1
    if n_pool - chunks * size < min_eval:
        size = max(40, (n_pool - min_eval) // max(chunks, 1))
    return chunks, size, max(0, min(eval_size, n_pool - chunks * size))


def run_task(name: str, n_chunks: int, size: int, eval_size: int, stop_below: float, concurrency: int,
             only_chunks: list[int] | None, out_root: Path = OUT, retry_errors: bool = False) -> str:
    from tailorcut import convert, pipeline, sie
    from tailorcut.classify import classify
    from tailorcut.memory import Memory
    from tasks import TASKS

    task = TASKS[name]
    rules = bench_rules(stop_below)
    sites, _ = pipeline_sites(rules)
    site = next(s for s in sites if s.function == task["function"])
    cls = classify(site, rules)
    pool = [json.loads(line) for line in (DATA / name / "pool.jsonl").read_text().splitlines() if line.strip()]
    n_chunks, size, eval_size = plan_chunks(len(pool), n_chunks, size, eval_size)
    eval_rows = pool[n_chunks * size: n_chunks * size + eval_size]
    workdir = WORK / name
    if retry_errors:
        drop_transient_errors(workdir / "cache.sqlite")
    out_dir = out_root / name
    out_dir.mkdir(parents=True, exist_ok=True)
    log = out_dir / "log.txt"

    def note(msg: str) -> None:
        with log.open("a") as fh:
            fh.write(f"{time.strftime('%H:%M:%S')} {msg}\n")

    note(f"start: kind {cls.kind}, pool {len(pool)}, {n_chunks} chunks x {size}, eval {len(eval_rows)}")
    meta = {"task": name, "kind": cls.kind, "classification": cls.to_dict(), "pool": len(pool),
            "chunks": n_chunks, "chunk_size": size, "eval_size": len(eval_rows), "dataset": task["dataset"]}
    (out_dir / "meta.json").write_text(json.dumps(meta, indent=1))

    source = (APP / site.file).read_text(encoding="utf-8")
    # Level 3 baseline first: the naive spec, and with it the before model on the whole eval pool.
    naive_path = out_dir / "naive.json"
    if not naive_path.exists() and eval_rows:
        l0 = dict(sie.LEDGER.credits)
        spec = convert.naive_spec(source, site, cls, rules)
        res = pipeline.score_spec(APP, site, cls, rules, spec, eval_rows, workdir, concurrency)
        res["spec"] = spec
        res["credits"] = {k: round(v - l0.get(k, 0), 2) for k, v in sie.LEDGER.credits.items()}
        naive_path.write_text(json.dumps(res, default=str))
        note(f"naive on eval: agreement {res['agreement']:.3f}, acc {res['before_accuracy']} -> {res['after_accuracy']}")

    for i in range(n_chunks):
        if only_chunks and i not in only_chunks:
            continue
        path = out_dir / f"chunk{i}.json"
        if path.exists():
            continue
        rows = pool[i * size:(i + 1) * size]
        opts = pipeline.Options(n_samples=len(rows), mode="full", concurrency=concurrency, verbose=False,
                                samples=rows, seed=7)
        try:
            run = pipeline.run_site(APP, site, cls, rules, opts, Memory(None, enabled=False), workdir).to_dict()
        except sie.BudgetExceeded as exc:
            note(f"chunk {i}: budget stop: {exc}")
            return f"{name}: budget stop"
        result = {"chunk": i, "rows": len(rows), "run": run, "eval": None}
        if run.get("spec") and eval_rows:
            l0 = dict(sie.LEDGER.credits)
            ev = pipeline.score_spec(APP, site, cls, rules, run["spec"], eval_rows, workdir, concurrency)
            ev["credits"] = {k: round(v - l0.get(k, 0), 2) for k, v in sie.LEDGER.credits.items()}
            result["eval"] = ev
        path.write_text(json.dumps(result, default=str))
        hg = run.get("held_out_gate") or {}
        ev = result["eval"] or {}
        note(f"chunk {i}: {run['status']}, held-out {hg.get('adjusted_agreement') or hg.get('agreement')}, "
             f"eval {ev.get('adjusted_agreement') or ev.get('agreement')} (passed on eval: {ev.get('passed')})")
    return f"{name}: done"


TRANSIENT = ("Error code: 402", "Error code: 429", "Error code: 503")


def drop_transient_errors(path: Path) -> int:
    """The before cache keeps failed calls; drop the ones that failed for billing / rate / availability reasons."""
    import sqlite3

    if not path.exists():
        return 0
    conn = sqlite3.connect(path, timeout=60)
    with conn:
        n = sum(conn.execute("delete from before where result like ?", (f'%"error": "%{t}%',)).rowcount
                for t in TRANSIENT)
    conn.close()
    return n


_SITES = None


def pipeline_sites(rules: dict):
    global _SITES
    if _SITES is None:
        from tailorcut.scan import scan_path

        _SITES = scan_path(APP, rules["call_patterns"])
    return _SITES


def main() -> int:
    from tasks import TASKS

    ap = argparse.ArgumentParser()
    ap.add_argument("tasks", nargs="*")
    ap.add_argument("--chunks", type=int, default=5)
    ap.add_argument("--chunk-size", type=int, default=160)
    ap.add_argument("--eval-size", type=int, default=1000)
    ap.add_argument("--only-chunks", help="comma-separated chunk indexes to run (others skipped)")
    ap.add_argument("--jobs", type=int, default=4, help="tasks run in parallel")
    ap.add_argument("--concurrency", type=int, default=8, help="parallel calls per task")
    ap.add_argument("--out", type=Path, default=OUT, help="output root (default eval/bench/out)")
    ap.add_argument("--retry-errors", action="store_true",
                    help="drop cached 402/429/503 failures of the original call so they are re-run")
    ap.add_argument("--stop-below", type=float, default=1.0, help="stop when the SIE balance falls below this (USD)")
    args = ap.parse_args()
    names = args.tasks or [t for t in TASKS if (DATA / t / "pool.jsonl").exists()]
    only = [int(x) for x in args.only_chunks.split(",")] if args.only_chunks else None
    with ProcessPoolExecutor(max_workers=args.jobs) as pool:
        futs = {pool.submit(run_task, n, args.chunks, args.chunk_size, args.eval_size, args.stop_below,
                            args.concurrency, only, args.out.resolve(), args.retry_errors): n for n in names}
        for fut in as_completed(futs):
            try:
                print(fut.result(), flush=True)
            except Exception:
                print(f"{futs[fut]}: FAILED\n{traceback.format_exc()}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
