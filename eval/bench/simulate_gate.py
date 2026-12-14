"""Which gate rule makes the fewest wrong calls? Replay the saved benchmark answers offline (no SIE calls).

Every chunk's frozen spec was scored on up to 1,000 unseen rows (eval/bench/out/<task>/chunk*.json), with the
LLM's answer, the specialist's answer, the true answer and the specialist's probabilities for every row. That
is enough to replay Tailorcut's decision many times over:

  draw a tune half and a held-out half (80 + 80 rows, like a 160-sample run) from the rows,
  [cascade only] pick the confidence cutoff on the tune half,
  decide on the held-out half with the gate rule being tested,
  then check that decision against the truth: the same system scored on all the remaining rows.

A false accept is a pass whose truth is more than 3 points under the bar (or 5 points under the LLM's
accuracy). A false reject is a reject whose truth clears the gate. "Calls saved" is the share of LLM calls the
accepted systems take over, counting only the ones that really are good.

Writes eval/bench/gate_simulation.md.
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from tailorcut import shadow  # noqa: E402

OUT = ROOT / "eval" / "bench" / "out"
BAR = {"label": 0.95, "yes_no": 0.95, "extract": 0.90, "rank": 0.80}
SLACK, ACC_DROP, ACC_SLACK = 0.03, 0.02, 0.05


def load_specs() -> list[dict]:
    """One entry per chunk spec: per-row arrays of agree / ok / right_before / right_after / confidence."""
    specs = []
    for f in sorted(OUT.glob("*/chunk*.json")):
        d = json.loads(f.read_text())
        ev, spec = d.get("eval"), d["run"].get("spec")
        if not ev or not spec:
            continue
        kind = ev["kind"]
        rows = [r for r in ev["records"] if not r.get("before_error")]
        cols = {"agree": [], "ok": [], "rb": [], "ra": [], "conf": [], "err": []}
        for r in rows:
            c = shadow.compare(kind, r["before"], r["after"], r["gold"])
            cols["agree"].append(c["agree"])
            cols["ok"].append(c["ok"])
            cols["rb"].append(float(c["right_before"]))
            cols["ra"].append(float(c["right_after"] or 0))
            conf = shadow.confidence_of(r.get("raw"), spec)
            cols["conf"].append(-1.0 if conf is None else conf)
            cols["err"].append(1.0 if r.get("after_error") else 0.0)
        specs.append({"task": f.parent.name, "chunk": f.stem, "kind": kind, "spec": spec, "records": rows,
                      **{k: np.array(v) for k, v in cols.items()}})
    return specs


def system(sp: dict, idx: np.ndarray, cut: float | None) -> dict:
    """Score the swap (cut None) or the cascade at `cut` on rows idx: metric, accuracies, share, errors."""
    ok, ra, rb, err = sp["ok"][idx], sp["ra"][idx], sp["rb"][idx], sp["err"][idx]
    if cut is None:
        mine = np.ones(len(idx), bool)
    else:
        mine = (sp["conf"][idx] >= cut) & (err == 0)
    metric = np.where(mine, ok, 1.0).mean()
    acc = np.where(mine, ra, rb).mean()
    return {"metric": float(metric), "acc": float(acc), "acc_before": float(rb.mean()), "share": float(mine.mean()),
            "errors": int((err[mine] > 0).sum()), "n": len(idx)}


def passes(r: dict, bar: float, z: float, tol: float, margin: float = 0.0) -> bool:
    if r["n"] == 0 or r["errors"] or r["metric"] < bar + margin or r["acc"] < r["acc_before"] - ACC_DROP:
        return False
    return shadow.wilson_lower(r["metric"], r["n"], z) >= bar - tol if z > 0 else True


def pick(sp: dict, idx: np.ndarray, bar: float, margin: float, min_share: float) -> float | None:
    """Fast twin of shadow.pick_cutoff: lowest cutoff whose cascade passes by `margin` on rows idx."""
    for cut in np.unique(sp["conf"][idx][sp["conf"][idx] >= 0]):
        r = system(sp, idx, float(cut))
        if r["share"] < min_share:
            return None
        if passes(r, bar, 0, 0, margin):
            return float(cut)
    return None


def truth_ok(r: dict, bar: float) -> tuple[bool, bool]:
    """(good: clears the gate on the truth rows, bad: more than the slack under it)."""
    good = r["metric"] >= bar and r["acc"] >= r["acc_before"] - ACC_DROP
    bad = r["metric"] < bar - SLACK or r["acc"] < r["acc_before"] - ACC_SLACK
    return good, bad


def check_twin(specs: list[dict], rng: random.Random) -> int:
    """The fast cutoff search must agree with the product's shadow.pick_cutoff."""
    rules = {"gate": {"label_agreement": .95, "yes_no_agreement": .95, "extract_field_match": .9,
                      "rank_overlap_at_5": .8, "max_accuracy_drop_vs_before": ACC_DROP,
                      "forgive_correct_disagreements": True},
             "cascade": {"enabled": True, "tune_margin": 0.02, "min_share": 0.2}}
    checked = 0
    for sp in [s for s in specs if s["kind"] in ("label", "yes_no")][:12]:
        idx = np.array(rng.sample(range(len(sp["records"])), 80))
        rows = [sp["records"][i] for i in idx]
        samples = [{"id": r["id"], "gold": r["gold"], "args": {}} for r in rows]
        before = {r["id"]: {"output": r["before"], "credits": r["credits_before"], "ms": 0} for r in rows}
        after = {r["id"]: {"output": r["after"], "error": r["after_error"], "raw": r["raw"],
                           "credits": r["credits_after"], "ms": 0} for r in rows}
        slow = shadow.pick_cutoff(sp["kind"], sp["spec"], samples, before, after, rules)
        fast = pick(sp, idx, BAR[sp["kind"]], 0.02, 0.2)
        assert (slow and slow["cutoff"]) == fast or (slow is None and fast is None), (sp["task"], slow, fast)
        checked += 1
    return checked


def simulate(specs, rule, half: int, reps: int, cascade: bool, margin: float, seed: int = 1) -> dict:
    z, tol = rule
    rng = np.random.default_rng(seed)
    tally = {"decisions": 0, "accepted": 0, "false_accept": 0, "false_reject": 0, "saved": 0.0}
    per_task: dict[str, dict] = {}
    for sp in specs:
        n = len(sp["records"])
        if n < 2 * half + 100:
            continue
        bar = BAR[sp["kind"]]
        t = per_task.setdefault(sp["task"], {"decisions": 0, "accepted": 0, "false_accept": 0, "saved": 0.0})
        for _ in range(reps):
            order = rng.permutation(n)
            tune, held, rest = order[:half], order[half:2 * half], order[2 * half:]
            cut = None
            swap_held = system(sp, held, None)
            if passes(swap_held, bar, z, tol):
                accepted, cut = True, None
            elif cascade and sp["kind"] in ("label", "yes_no"):
                cut = pick(sp, tune, bar, margin, 0.2)
                accepted = cut is not None and passes(system(sp, held, cut), bar, z, tol)
            else:
                accepted = False
            truth = system(sp, rest, cut)
            good, bad = truth_ok(truth, bar)
            if not accepted and cascade and sp["kind"] in ("label", "yes_no"):
                # was there any good system to accept? the swap, or the cascade at the cutoff tune picked
                good = truth_ok(system(sp, rest, None), bar)[0] or (cut is not None and good)
            tally["decisions"] += 1
            t["decisions"] += 1
            if accepted:
                tally["accepted"] += 1
                t["accepted"] += 1
                if bad:
                    tally["false_accept"] += 1
                    t["false_accept"] += 1
                elif good or not bad:
                    tally["saved"] += truth["share"]
                    t["saved"] += truth["share"]
            elif good:
                tally["false_reject"] += 1
    return {"tally": tally, "per_task": per_task}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--reps", type=int, default=200)
    args = ap.parse_args()
    specs = load_specs()
    n_twin = check_twin(specs, random.Random(3))
    rules = [(0.0, 0.0), (1.0, 0.03), (1.28, 0.03), (1.645, 0.03), (1.28, 0.05)]
    L = ["# Gate rules, replayed on the saved benchmark answers", "",
         f"{len(specs)} frozen specs from 15 tasks, each replayed {args.reps} times with a fresh random tune / "
         "held-out draw. The truth for each decision is the same system scored on every remaining row of its "
         "eval pool. No SIE calls: this re-uses the answers saved by run_bench.py. "
         f"The fast cutoff search used here was checked against `shadow.pick_cutoff` on {n_twin} specs.", "",
         "Rule: pass needs the measured rate at the bar, and the low end of its Wilson interval at z within the "
         "tolerance of the bar. z = 0 is today's gate (the measured rate alone).", ""]
    for half in (80, 160):
        L += [f"## {2 * half} samples per site ({half} tune + {half} held-out)", "",
              "| mode | rule (z, tolerance) | cascade tune margin | accepted | false accepts | share of accepts that are false | false rejects | LLM calls saved (good accepts, avg per decision) |",
              "|---|---|---:|---:|---:|---:|---:|---:|"]
        for cascade in (False, True):
            for margin in ((0.0,) if not cascade else (0.0, 0.02)):
                for rule in rules:
                    r = simulate(specs, rule, half, args.reps, cascade, margin)["tally"]
                    d = r["decisions"] or 1
                    L.append(f"| {'cascade' if cascade else 'full swap'} | z={rule[0]}, ±{rule[1]:.0%} | "
                             f"{margin:.0%} | {r['accepted'] / d:.1%} | {r['false_accept'] / d:.2%} | "
                             f"{r['false_accept'] / max(r['accepted'], 1):.1%} | {r['false_reject'] / d:.1%} | "
                             f"{r['saved'] / d:.1%} |")
        L.append("")
    best = simulate(specs, (1.28, 0.03), 80, args.reps, True, 0.02)["per_task"]
    L += ["## Per task: cascade, z=1.28 ±3%, margin 2%, 160 samples", "",
          "| task | decisions | accepted | false accepts | LLM calls saved per decision |", "|---|---:|---:|---:|---:|"]
    for task, t in sorted(best.items()):
        d = t["decisions"] or 1
        L.append(f"| {task} | {t['decisions']} | {t['accepted'] / d:.0%} | {t['false_accept'] / d:.1%} | {t['saved'] / d:.0%} |")
    path = ROOT / "eval" / "bench" / "gate_simulation.md"
    path.write_text("\n".join(L) + "\n")
    print("\n".join(L))


if __name__ == "__main__":
    main()
