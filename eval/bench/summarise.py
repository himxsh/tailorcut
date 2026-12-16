"""Turn eval/bench/out/<task>/*.json into eval/bench/results.md.

For every task and every chunk the product ran on, three questions:
  1. What did the gate decide on its own held-out rows (what a user would have seen)?
  2. Frozen spec, scored on a big unseen eval pool: was that decision right?
     false accept = gate passed, but on the eval pool the specialist is more than 3 points under the bar.
     false reject = gate rejected, but the specialist clears the bar on the eval pool.
  3. Baselines on the same eval pool: the original LLM (before), a naive spec with no tuning, and Tailorcut.
Plus, for label and yes/no tasks, a cascade curve: let the specialist answer only its most confident
rows and send the rest to the LLM. How many rows can it take while staying at the bar?
"""
from __future__ import annotations

import hashlib
import json
import math
import statistics
from pathlib import Path

OUT = Path(__file__).resolve().parent / "out"
RESULTS = Path(__file__).resolve().parent / "results.md"
SLACK = 0.03


def wilson(p: float, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return 0.0, 1.0
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


def pct(x: float | None) -> str:
    return "-" if x is None else f"{100 * x:.1f}"


def confidence(raw) -> float | None:
    if isinstance(raw, dict):
        probs = raw.get("probabilities")
        if isinstance(probs, dict) and probs:
            return max(probs.values())
        if isinstance(raw.get("score"), (int, float)):
            return float(raw["score"])
    return None


def _split(records: list[dict]) -> tuple[list[dict], list[dict]]:
    """A fixed half/half split by row id, so the cutoff is chosen on rows it is not scored on."""
    a = [r for r in records if int(hashlib.sha1(r["id"].encode()).hexdigest(), 16) % 2 == 0]
    b = [r for r in records if int(hashlib.sha1(r["id"].encode()).hexdigest(), 16) % 2 == 1]
    return a, b


def _mix(rows: list[tuple[float, dict]], cut: float) -> dict:
    """Specialist answers rows with confidence >= cut, the LLM the rest."""
    n = len(rows)
    mine = [r for c, r in rows if c >= cut]
    rest = [r for c, r in rows if c < cut]
    agree = sum(r["after"] == r["before"] for r in mine) + len(rest)
    right = sum(r["after"] == r["gold"] for r in mine) + sum(r["before"] == r["gold"] for r in rest)
    return {"coverage": len(mine) / n, "agreement": agree / n, "accuracy": right / n,
            "before_accuracy": sum(r["before"] == r["gold"] for _, r in rows) / n}


def cascade(records: list[dict], threshold: float) -> dict | None:
    """Pick the lowest confidence cutoff that meets the gate on one half of the eval pool, then measure
    coverage, agreement and accuracy with that cutoff on the other half (and the other way round)."""
    rows = [r for r in records if r.get("before_error") is None and r.get("after_error") is None]
    if not rows or any(confidence(r.get("raw")) is None for r in rows):
        return None
    out = []
    for pick, test in (_split(rows), _split(rows)[::-1]):
        p = [(confidence(r["raw"]), r) for r in pick]
        t = [(confidence(r["raw"]), r) for r in test]
        cuts = sorted({c for c, _ in p})
        ok = [c for c in cuts if (m := _mix(p, c))["agreement"] >= threshold
              and m["accuracy"] >= m["before_accuracy"] - 0.02]
        cut = min(ok) if ok else float("inf")
        out.append(_mix(t, cut) | {"cut": cut})
    return {k: statistics.mean(o[k] for o in out) for k in ("coverage", "agreement", "accuracy", "before_accuracy")} | {
        "n": len(rows)}


def credits_per_row(records: list[dict]) -> tuple[float, float]:
    b = [r["credits_before"] for r in records if r.get("credits_before")]
    a = [r["credits_after"] for r in records if r.get("credits_after")]
    return (statistics.mean(b) if b else 0.0, statistics.mean(a) if a else 0.0)


def task_summary(task_dir: Path) -> dict | None:
    chunks = sorted(task_dir.glob("chunk*.json"), key=lambda p: int(p.stem[5:]))
    if not chunks:
        return None
    naive = json.loads((task_dir / "naive.json").read_text()) if (task_dir / "naive.json").exists() else None
    rows = []
    for p in chunks:
        d = json.loads(p.read_text())
        run, ev = d["run"], d.get("eval")
        held = run.get("held_out_gate") or {}
        rows.append({
            "chunk": d["chunk"], "status": run.get("status"), "reason": run.get("reason", ""),
            # quality on the rows that ran; specialist errors (SIE server errors) are reported on their own
            "held_score": held.get("adjusted_agreement", held.get("score")), "held_n": held.get("n"),
            "eval": ev, "eval_score": ev.get("adjusted_agreement", ev.get("score")) if ev else None,
            "llm_failed": sum(1 for x in ev.get("records", []) if x.get("before_error")) if ev else 0,
            "eval_passed": ev.get("passed") if ev else None,
            "threshold": (ev or held or {}).get("threshold"),
            "spent": (run.get("credits") or {}).get("total"),
        })
    kind = next((r["eval"]["kind"] for r in rows if r["eval"]), None)
    return {"task": task_dir.name, "kind": kind, "rows": rows, "naive": naive}


def main() -> None:
    import argparse

    global OUT, RESULTS
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=OUT, help="output root to read (default eval/bench/out)")
    ap.add_argument("--results", type=Path, default=None, help="where to write (default eval/bench/results.md)")
    args = ap.parse_args()
    OUT, RESULTS = args.out, args.results or (RESULTS if args.out == OUT else args.out / "results.md")
    tasks = [s for d in sorted(OUT.iterdir()) if d.is_dir() and (s := task_summary(d))]
    L = ["# Real-data benchmark: does the gate make the right call?", "",
         "Each task is a small app in `eval/bench/app` with one LLM call (DeepSeek V4.1 Flash on SIE). Public "
         "datasets from Hugging Face give the inputs and the true answers. For every chunk Tailorcut runs exactly as "
         "a user would: it writes the spec from the chunk, tunes on half of it, and decides on the other half. The spec "
         "it produced is then frozen and scored on a separate eval pool it never saw (up to 1,000 rows).", "",
         f"A false accept is a pass whose eval score is more than {SLACK:.0%} under the bar. A false reject is a reject "
         "whose spec passes the full gate on the eval pool.", ""]

    L += ["## Summary", "", "| task | kind | chunks | passed | false accepts | false rejects | held-out score (mean, min–max) | "
          "eval score (mean) | bar | LLM accuracy | naive accuracy | Tailorcut accuracy (best chunk) |",
          "|---|---|---:|---:|---:|---:|---|---:|---:|---:|---:|---:|"]
    totals = {"chunks": 0, "passed": 0, "fa": 0, "fr": 0, "agree": 0}
    detail, casc = [], []
    for t in tasks:
        rs = [r for r in t["rows"] if r["status"] in ("migrated", "rejected")]
        if not rs:
            continue
        thr = next((r["threshold"] for r in rs if r["threshold"]), None) or 0
        passed = [r for r in rs if r["status"] == "migrated"]
        fa = [r for r in passed if r["eval_score"] is not None and r["eval_score"] < thr - SLACK]
        fr = [r for r in rs if r["status"] == "rejected" and r["eval_passed"]]
        agree = sum(1 for r in rs if r["eval_passed"] is not None and (r["status"] == "migrated") == bool(r["eval_passed"]))
        held = [r["held_score"] for r in rs if r["held_score"] is not None]
        evs = [r["eval_score"] for r in rs if r["eval_score"] is not None]
        with_eval = [r for r in rs if r["eval"]]
        best = max(with_eval, key=lambda r: r["eval"].get("after_accuracy") or 0, default=None)
        before_acc = best["eval"].get("before_accuracy") if best else None
        naive_acc = t["naive"].get("after_accuracy") if t["naive"] else None
        L.append(f"| {t['task']} | {t['kind']} | {len(rs)} | {len(passed)} | {len(fa)} | {len(fr)} | "
                 f"{pct(statistics.mean(held)) if held else '-'} ({pct(min(held)) if held else '-'}–{pct(max(held)) if held else '-'}) | "
                 f"{pct(statistics.mean(evs)) if evs else '-'} | {pct(thr)} | {pct(before_acc)} | {pct(naive_acc)} | "
                 f"{pct(best['eval'].get('after_accuracy')) if best else '-'} |")
        totals["chunks"] += len(rs)
        totals["passed"] += len(passed)
        totals["fa"] += len(fa)
        totals["fr"] += len(fr)
        totals["agree"] += agree

        detail += [f"### {t['task']} ({t['kind']})", "", "| chunk | gate | held-out | eval score [95% CI] (n) | eval says | "
                   "LLM acc | specialist acc | specialist errors | LLM calls failed (dropped) | credits/row LLM → specialist |",
                   "|---:|---|---:|---|---|---:|---:|---:|---:|---|"]
        for r in t["rows"]:
            ev = r["eval"]
            if ev:
                sc = r["eval_score"]
                lo, hi = wilson(sc, ev["n"])
                cb, ca = credits_per_row(ev.get("records", []))
                detail.append(f"| {r['chunk']} | {"passed" if r["status"] == "migrated" else r["status"]} | {pct(r['held_score'])} (n={r['held_n']}) | "
                              f"{pct(sc)} [{pct(lo)}–{pct(hi)}] ({ev['n']}) | {'pass' if ev['passed'] else 'fail'} | "
                              f"{pct(ev.get('before_accuracy'))} | {pct(ev.get('after_accuracy'))} | {ev.get('errors', 0)} | "
                              f"{r['llm_failed']} | {cb:.1f} → {ca:.1f} |")
            else:
                detail.append(f"| {r['chunk']} | {"passed" if r["status"] == "migrated" else r["status"]} | {pct(r['held_score'])} | - | - | - | - | - | - | - |")
        reasons = sorted({r["reason"] for r in t["rows"] if r["status"] == "rejected" and r["reason"]})
        if reasons:
            detail += ["", "Reject reasons: " + " / ".join(f"_{x[:220]}_" for x in reasons[:3])]
        detail.append("")

        if t["kind"] in ("label", "yes_no"):
            cs = [c for r in with_eval if (c := cascade(r["eval"].get("records", []), thr))]
            if cs:
                casc.append((t["task"], cs, thr))

    n = totals["chunks"]
    if n:
        L += ["", f"**{n} gate decisions** on real data: {totals['passed']} passed, {n - totals['passed']} rejected. "
              f"The held-out decision matched the eval pool's verdict in {totals['agree']} of {n}. "
              f"False accepts: **{totals['fa']}**. False rejects: {totals['fr']}.", ""]

    if casc:
        L += ["## Cascade: how much can the specialist take if it only answers when confident?", "",
              "Let the specialist answer only rows where its confidence is at or above a cutoff; the LLM answers the "
              "rest. The cutoff is the lowest one that meets the gate (agreement with the LLM at the bar, accuracy no "
              "more than 2 points under the LLM's) on one half of the eval pool; the numbers are measured on the "
              "other half, both ways round, for every chunk's spec. Median over chunks, min–max in brackets.", "",
              "| task | bar | chunks | share the specialist answers | agreement with the LLM | accuracy | LLM accuracy |",
              "|---|---:|---:|---|---:|---:|---:|"]
        for name, cs, thr in casc:
            cov = [c["coverage"] for c in cs]
            med = lambda k: statistics.median(c[k] for c in cs)  # noqa: E731
            L.append(f"| {name} | {pct(thr)} | {len(cs)} | **{pct(statistics.median(cov))}%** ({pct(min(cov))}–{pct(max(cov))}) | "
                     f"{pct(med('agreement'))} | {pct(med('accuracy'))} | {pct(med('before_accuracy'))} |")
        L.append("")

    L += ["## Per chunk", ""] + detail
    RESULTS.write_text("\n".join(L) + "\n")
    print("\n".join(L[:40]))


if __name__ == "__main__":
    main()
