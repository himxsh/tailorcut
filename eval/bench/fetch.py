"""Download a class-balanced pool of real labelled rows per benchmark task.

  uv run python eval/bench/fetch.py [task ...] [--pool 1800]

Rows come from the Hugging Face datasets-server API (100 rows per request). For classification,
each class is fetched on its own with /filter so rare classes (spam is 13% of SMS) still fill
their share. The pool is interleaved class by class, so any consecutive slice of it is balanced:
run_bench.py takes chunks from the front and the large evaluation pool from the back.
Downloaded rows are data only: parsed as JSON (or Python literals), never executed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import sys
import time
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1] / "src"))

from tasks import TASKS, banking_setup  # noqa: E402

API = "https://datasets-server.huggingface.co"
DATA = HERE / "data"


def get(path: str, params: dict, tries: int = 6) -> dict:
    for attempt in range(tries):
        try:
            resp = httpx.get(f"{API}/{path}", params=params, timeout=90)
            if resp.status_code == 200:
                return resp.json()
            if resp.status_code not in (429, 500, 502, 503, 504):
                raise RuntimeError(f"{path} {params}: HTTP {resp.status_code} {resp.text[:200]}")
        except httpx.HTTPError:
            pass
        time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"{path} {params}: gave up")


def page(task: dict, offset: int, where: str | None) -> tuple[list[dict], int]:
    params = {"dataset": task["dataset"], "config": task["config"], "split": task["split"],
              "offset": offset, "length": 100}
    if where:
        data = get("filter", {**params, "where": where})
    else:
        data = get("rows", params)
    return [r["row"] for r in data.get("rows", [])], int(data.get("num_rows_total") or 0)


def sample_id(args: dict) -> str:
    return hashlib.sha256(json.dumps(args, sort_keys=True).encode()).hexdigest()[:12]


def collect(task: dict, where: str | None, want: int, rng: random.Random, convert, max_pages: int = 60) -> list[dict]:
    """Up to `want` converted rows from random pages of (filtered) rows."""
    rows, total = page(task, 0, where)
    pages = max(1, (total + 99) // 100)
    order = list(range(pages))
    rng.shuffle(order)
    out, seen = [], set()
    first = True
    for i, p in enumerate(order[:max_pages]):
        batch = rows if (first and p == 0) else page(task, p * 100, where)[0]
        first = False
        rng.shuffle(batch)
        for row in batch:
            got = convert(row)
            if got is None:
                continue
            args, gold = got
            sid = sample_id(args)
            if sid in seen:
                continue
            seen.add(sid)
            out.append({"id": sid, "args": args, "gold": gold})
        if len(out) >= want:
            break
    return out[:want]


def build(name: str, pool_size: int) -> Path:
    task = TASKS[name]
    rng = random.Random(f"tailorcut-bench:{name}")
    if name == "banking_intent":
        info = get("first-rows", {"dataset": task["dataset"], "config": task["config"], "split": task["split"]})
        banking_setup([f for f in info["features"] if f["name"] == "label"][0]["type"]["names"])
    size = task.get("pool", pool_size)
    if task.get("rank"):
        convert = lambda r: _rank_row(r, rng)  # noqa: E731
        by_class = {None: collect(task, None, size, rng, convert)}
    elif task["kind"] == "extract":
        by_class = {None: collect(task, task.get("where"), size, rng, task["row"], max_pages=200)}
    else:
        values = task["class_values"]
        per = -(-size // len(values))
        by_class = {}
        for label, value in values.items():
            cond = f'"{task["class_col"]}"=' + (str(value) if isinstance(value, int) else f"'{value}'")
            if task.get("extra_where"):
                cond = f"{cond} AND {task['extra_where']}"
            by_class[label] = collect(task, cond, per, rng, task["row"], max_pages=max(3, per // 100 + 3))
            print(f"  {name}: {label!r}: {len(by_class[label])}", file=sys.stderr)
    # interleave class by class so every consecutive slice is balanced
    pool, seen = [], set()
    lists = [v for v in by_class.values()]
    for i in range(max(len(v) for v in lists)):
        for v in lists:
            if i < len(v) and v[i]["id"] not in seen:
                seen.add(v[i]["id"])
                pool.append(v[i])
    pool = pool[:size]
    out = DATA / name / "pool.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("".join(json.dumps(r) + "\n" for r in pool), encoding="utf-8")
    meta = {"task": name, "dataset": task["dataset"], "config": task["config"], "split": task["split"],
            "rows": len(pool), "per_class": {str(k): len(v) for k, v in by_class.items()}}
    (DATA / name / "meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    print(f"{name}: {len(pool)} rows -> {out}", file=sys.stderr)
    return out


def _rank_row(row: dict, rng: random.Random):
    from tasks import _rank

    return _rank(row, rng)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("tasks", nargs="*")
    ap.add_argument("--pool", type=int, default=1800)
    args = ap.parse_args()
    names = args.tasks or list(TASKS)
    failed = []
    for name in names:
        try:
            build(name, args.pool)
        except Exception as exc:  # one dataset failing should not stop the rest
            failed.append(name)
            print(f"{name}: FAILED {exc}", file=sys.stderr)
    if failed:
        print("failed: " + ", ".join(failed), file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
