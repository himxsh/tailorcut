"""Which gate rule makes the fewest wrong calls? Replay saved benchmark answers offline (no SIE calls).

Every chunk's frozen spec was scored on up to 1,000 unseen rows (eval/bench/out/<task>/chunk*.json for the
first benchmark, eval/bench/out/live_t*/<task>/chunk*.json for the Dec 16 live re-runs), with the LLM's answer,
the specialist's answer, the true answer and the specialist's probabilities for every row. That is enough to
replay Tailorcut's decision many times over:

  draw a tune half and a held-out half (80 + 80 rows, like a 160-sample run) from the rows,
  if the full swap fails: pick the confidence cutoff on the tune half (as shadow.pick_cutoff does),
  decide on the held-out half with the gate rule being tested,
  then check that decision against the truth: the same system scored on all the remaining rows.

Two definitions of a wrong accept:
- "wrong" (strict, as the live verdicts in eval/LIVE_RESULTS_BENCH.md): the accepted system fails the gate on
  the truth rows: agreement under the bar, or accuracy more than 2 points under the LLM's.
- "far off" (loose, the first simulation's): more than 3 points under the bar, or 5 points under the LLM.
"Calls saved" is the share of LLM calls the accepted systems take over, counting only accepts that are not wrong.

Live rows whose call failed with a transient 402/429/503 are dropped (retries now cover those).

Writes eval/bench/gate_simulation.md.
"""
from __future__ import annotations

import argparse
import json
import math
import random
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from tailorcut import shadow  # noqa: E402

OUT = ROOT / "eval" / "bench" / "out"
LIVE = ("live_t1", "live_t2a", "live_t2b", "live_t2c", "live_t5")
BAR = {"label": 0.95, "yes_no": 0.95, "extract": 0.90, "rank": 0.80}
SLACK, ACC_DROP, ACC_SLACK = 0.03, 0.02, 0.05
TRANSIENT = ("Error code: 402", "Error code: 429", "Error code: 503")

# A gate rule: (name, z, tolerance, max accuracy drop, accuracy z).
OLD = ("old: z=1.28 tol 3%, drop 2%", 1.28, 0.03, 0.02, 0.0)
NEW = ("new: z=1.28 tol 0%, drop 1%", 1.28, 0.0, 0.01, 0.0)


def _transient(err) -> bool:
    return bool(err) and any(t in str(err) for t in TRANSIENT)


def load_specs(dirs: list[Path], source: str) -> list[dict]:
    """One entry per chunk spec: per-row arrays of ok / right_before / right_after / confidence / error."""
    specs = []
    for d in dirs:
        for f in sorted(d.glob("*/chunk*.json")):
            x = json.loads(f.read_text())
            ev, spec = x.get("eval"), x["run"].get("spec")
            if not ev or not spec:
                continue
            kind = ev["kind"]
            rows = [r for r in ev["records"] if not r.get("before_error") and not _transient(r.get("after_error"))]
            cols = {"ok": [], "rb": [], "ra": [], "conf": [], "err": []}
            for r in rows:
                c = shadow.compare(kind, r["before"], r["after"], r["gold"])
                cols["ok"].append(c["ok"])
                cols["rb"].append(float(c["right_before"]))
                cols["ra"].append(float(c["right_after"] or 0))
                conf = shadow.confidence_of(r.get("raw"), spec)
                cols["conf"].append(-1.0 if conf is None else conf)
                cols["err"].append(1.0 if r.get("after_error") else 0.0)
            specs.append({"source": source, "task": f.parent.name, "chunk": f.stem, "kind": kind, "spec": spec,
                          "records": rows, **{k: np.array(v) for k, v in cols.items()}})
    return specs


def system(sp: dict, idx: np.ndarray, cut: float | None) -> dict:
    """Score the swap (cut None) or the cascade at `cut` on rows idx."""
    ok, ra, rb, err = sp["ok"][idx], sp["ra"][idx], sp["rb"][idx], sp["err"][idx]
    mine = np.ones(len(idx), bool) if cut is None else (sp["conf"][idx] >= cut) & (err == 0)
    diff = np.where(mine, ra, rb) - rb
    n = len(idx)
    return {"metric": float(np.where(mine, ok, 1.0).mean()), "acc": float(rb.mean() + diff.mean()),
            "acc_before": float(rb.mean()), "dmean": float(diff.mean()),
            "dse": float(diff.std(ddof=1) / math.sqrt(n)) if n > 1 else 0.0, "share": float(mine.mean()),
            "errors": int((err[mine] > 0).sum()), "n": n}


def passes(r: dict, bar: float, z: float, tol: float, drop: float, acc_z: float, margin: float = 0.0) -> bool:
    """The gate as shadow.gate applies it (rows only: errors, agreement + Wilson bound, accuracy drop)."""
    if r["n"] == 0 or r["errors"] or r["metric"] < bar + margin:
        return False
    if z > 0 and shadow.wilson_lower(r["metric"], r["n"], z) < bar - tol:
        return False
    # the same test as shadow.accuracy_change_lower, from the precomputed mean and standard error
    return r["dmean"] >= -drop - 1e-12 and r["dmean"] - acc_z * r["dse"] >= -drop - 1e-12


def pick(sp: dict, idx: np.ndarray, bar: float, margin: float, min_share: float, drop: float) -> float | None:
    """Fast twin of shadow.pick_cutoff: lowest cutoff whose cascade passes by `margin` on rows idx (no bounds)."""
    for cut in np.unique(sp["conf"][idx][sp["conf"][idx] >= 0]):
        r = system(sp, idx, float(cut))
        if r["share"] < min_share:
            return None
        if passes(r, bar, 0, 0, drop, 0, margin):
            return float(cut)
    return None


def truth(r: dict, bar: float) -> tuple[bool, bool, bool]:
    """(good, wrong: fails the gate on the truth rows, far off: beyond the loose slack)."""
    good = r["metric"] >= bar and r["acc"] >= r["acc_before"] - ACC_DROP - 1e-12
    far = r["metric"] < bar - SLACK or r["acc"] < r["acc_before"] - ACC_SLACK
    return good, not good, far


def check_twin(specs: list[dict], rng: random.Random) -> int:
    """The fast cutoff search must agree with the product's shadow.pick_cutoff."""
    rules = {"gate": {"label_agreement": .95, "yes_no_agreement": .95, "extract_field_match": .9,
                      "rank_overlap_at_5": .8, "max_accuracy_drop_vs_before": ACC_DROP,
                      "forgive_correct_disagreements": True, "confidence_z": 1.28, "confidence_tolerance": 0.01,
                      "accuracy_confidence_z": 1.0},
             "cascade": {"enabled": True, "tune_margin": 0.02, "min_share": 0.2}}
    checked = 0
    for sp in [s for s in specs if s["kind"] in ("label", "yes_no") and not s["err"].any()][:16]:
        idx = np.array(rng.sample(range(len(sp["records"])), 80))
        rows = [sp["records"][i] for i in idx]
        samples = [{"id": r["id"], "gold": r["gold"], "args": {}} for r in rows]
        before = {r["id"]: {"output": r["before"], "credits": r["credits_before"], "ms": 0} for r in rows}
        after = {r["id"]: {"output": r["after"], "error": r["after_error"], "raw": r["raw"],
                           "credits": r["credits_after"], "ms": 0} for r in rows}
        slow = shadow.pick_cutoff(sp["kind"], sp["spec"], samples, before, after, rules)
        fast = pick(sp, idx, BAR[sp["kind"]], 0.02, 0.2, ACC_DROP)
        assert (slow and slow["cutoff"]) == fast or (slow is None and fast is None), (sp["task"], slow, fast)
        checked += 1
    return checked


DROPS = (0.02, 0.01, 0.0)


def draws(specs, half: int, reps: int, margin: float = 0.02, seed: int = 1) -> list[dict]:
    """Every (spec, random split) once: the full swap and, per allowed drop, the tune-picked cascade, each
    scored on the held-out half and on the truth rows. Rules are then judged on these without re-scoring."""
    rng = np.random.default_rng(seed)
    out = []
    for sp in specs:
        n = len(sp["records"])
        if n < 2 * half + 100:
            continue
        bar = BAR[sp["kind"]]
        casc = sp["kind"] in ("label", "yes_no")
        for _ in range(reps):
            order = rng.permutation(n)
            tune, held, rest = order[:half], order[half:2 * half], order[2 * half:]
            d = {"bar": bar, "swap": system(sp, held, None), "swap_truth": system(sp, rest, None), "casc": {}}
            if casc:
                cache = {}
                for drop in DROPS:
                    cut = pick(sp, tune, bar, margin, 0.2, drop)
                    if cut not in cache:
                        cache[cut] = None if cut is None else (system(sp, held, cut), system(sp, rest, cut))
                    d["casc"][drop] = cache[cut]
            out.append(d)
    return out


def simulate(ds: list[dict], rule) -> dict:
    """The product's flow: full swap on held-out; if it fails, the cascade with a tune-picked cutoff."""
    _, z, tol, drop, acc_z = rule
    t = {"decisions": 0, "accepted": 0, "wrong": 0, "far": 0, "false_reject": 0, "saved": 0.0}
    for d in ds:
        bar = d["bar"]
        c = d["casc"].get(drop)
        if passes(d["swap"], bar, z, tol, drop, acc_z):
            accepted, tr = True, d["swap_truth"]
        elif c is not None and passes(c[0], bar, z, tol, drop, acc_z):
            accepted, tr = True, c[1]
        else:
            accepted, tr = False, None
        t["decisions"] += 1
        if accepted:
            good, wrong, far = truth(tr, bar)
            t["accepted"] += 1
            t["wrong"] += wrong
            t["far"] += far
            if not wrong:
                t["saved"] += tr["share"]
        else:
            t["false_reject"] += truth(d["swap_truth"], bar)[0] or (c is not None and truth(c[1], bar)[0])
    return t


def replay_live(rule) -> list[dict]:
    """The real live decisions (tests 1, 2, 5), re-decided from their recorded held-out gate numbers."""
    _, z, tol, drop, acc_z = rule
    out = []
    for d in LIVE:
        for f in sorted((OUT / d).glob("*/chunk*.json")):
            x = json.loads(f.read_text())
            run = x["run"]
            hg, c = run.get("held_out_gate"), run.get("cascade") or {}
            if not hg:
                continue
            bar = hg["threshold"]

            def decide(g: dict, records: list[dict]) -> bool:
                if not g or g["n"] == 0 or g["errors"]:
                    return False
                m = g["adjusted_agreement"] if g.get("adjusted_agreement") is not None else g["agreement"]
                if m < bar or (z > 0 and shadow.wilson_lower(m, g["n"], z) < bar - tol):
                    return False
                if g.get("before_accuracy") is None:
                    return True
                diffs = []
                for r in records:
                    cmp = shadow.compare(g["kind"], r["before"], r["after"], r["gold"])
                    if cmp["right_before"] is not None and cmp["right_after"] is not None:
                        diffs.append(float(cmp["right_after"]) - float(cmp["right_before"]))
                if not diffs:  # no per-row records: fall back to the recorded accuracies
                    diffs = [g["after_accuracy"] - g["before_accuracy"]]
                return shadow.accuracy_change_lower(diffs, acc_z) >= -drop

            full = decide(hg, hg.get("records", []))
            cg = c.get("gate")
            casc = bool(cg) and decide(cg, cg.get("records", []))
            verdict = "full swap" if full else "cascade" if casc else "rejected"
            out.append({"test": d, "task": f.parent.name, "chunk": f.stem, "was": run["status"],
                        "was_how": ("cascade" if (run.get("spec") or {}).get("min_confidence") is not None
                                    else "full swap") if run["status"] == "migrated" else "rejected",
                        "now": verdict, "cascade_untried": not full and not cg and hg.get("passed")})
    return out


def live_truth() -> dict[tuple, str]:
    """good / WRONG per accepted live run, as in eval/LIVE_RESULTS_BENCH.md (gate on the eval pool,
    transient 429/503 rows dropped)."""
    res = {}
    for d in LIVE:
        for f in sorted((OUT / d).glob("*/chunk*.json")):
            x = json.loads(f.read_text())
            run, ev = x["run"], x.get("eval")
            if run["status"] != "migrated" or not ev:
                continue
            spec = run["spec"]
            cut = spec.get("min_confidence")
            rows = [r for r in ev["records"] if not r.get("before_error") and not _transient(r.get("after_error"))]
            ok, rb, ra = [], [], []
            for r in rows:
                conf = shadow.confidence_of(r.get("raw"), spec)
                after = r["before"] if cut is not None and (conf is None or conf < cut) else r["after"]
                c = shadow.compare(ev["kind"], r["before"], after, r["gold"])
                ok.append(c["ok"])
                rb.append(float(c["right_before"]))
                ra.append(float(c["right_after"] or 0))
            n = len(ok) or 1
            m, b, a = sum(ok) / n, sum(rb) / n, sum(ra) / n
            bar = BAR[ev["kind"]]
            res[(d, f.parent.name, f.stem)] = "good" if m >= bar and a >= b - ACC_DROP else \
                f"WRONG ({m:.1%}, acc {b:.1%}→{a:.1%})"
    return res


def row(name: str, t: dict) -> str:
    d = t["decisions"] or 1
    return (f"| {name} | {t['decisions']} | {t['accepted'] / d:.1%} | {t['wrong'] / d:.2%} | {t['far'] / d:.2%} | "
            f"{t['false_reject'] / d:.1%} | {t['saved'] / d:.1%} |")


HEAD = ["| rule | decisions | accepted | wrong accepts (strict) | far-off accepts (loose) | false rejects | LLM calls saved |",
        "|---|---:|---:|---:|---:|---:|---:|"]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--reps", type=int, default=100)
    args = ap.parse_args()
    old = load_specs([OUT], "old")
    old = [s for s in old if not s["task"].startswith("live_")]
    live = load_specs([OUT / d for d in LIVE], "live")
    n_twin = check_twin(old + live, random.Random(3))
    grid = [OLD]
    for z in (1.28, 1.645):
        for tol in (0.03, 0.02, 0.01, 0.0):
            for drop, acc_z in ((0.02, 0.0), (0.01, 0.0), (0.0, 0.0), (0.02, 1.0), (0.02, 1.28)):
                name = f"z={z} tol {tol:.0%}, drop {drop:.0%}" + (f" (paired bound z={acc_z})" if acc_z else "")
                grid.append((name, z, tol, drop, acc_z))
    grid += [NEW] if NEW[1:] not in [g[1:] for g in grid] else []
    L = ["# Gate rules, replayed on saved benchmark answers", "",
         f"{len(old)} frozen specs from the first benchmark (`eval/bench/out/<task>`) and {len(live)} from the Dec 16 "
         f"live runs (`eval/bench/out/live_t*`), each replayed {args.reps} times with a fresh random tune / held-out "
         "draw, in the product's flow (full swap on the held-out half; if it fails, a cascade whose cutoff is picked "
         "on the tune half with a 2-point margin). The truth for each decision is the same system scored on every "
         "remaining row of its eval pool. No SIE calls. Live rows that failed with a transient 402/429/503 are "
         f"dropped. The fast cutoff search was checked against `shadow.pick_cutoff` on {n_twin} specs.", "",
         "Rule: pass needs the measured rate at the bar, the low end of its Wilson interval at z within the "
         "tolerance of the bar, and the accuracy change on real answers no worse than minus the drop. With a "
         "paired bound, the accuracy change is the low end of a z-interval on the per-row change "
         "(right after − right before), so a drop measured on few rows has to be clearly small.", "",
         "Wrong (strict) = the accepted system fails the gate on the truth rows, which is how the live verdicts "
         "counted. Far off (loose) = more than 3 points under the bar or 5 under the LLM's accuracy.", ""]
    results = {}
    for half in (80, 160):
        dl, do = draws(live, half, args.reps), draws(old, half, args.reps)
        for label, ds in (("live records", dl), ("old records", do), ("old + live", do + dl)):
            L += [f"## {2 * half} samples ({half} tune + {half} held-out), {label}", "", *HEAD]
            for rule in grid:
                t = simulate(ds, rule)
                results[(half, label, rule[0])] = t
                L.append(row(rule[0], t))
            L.append("")
    L += ["## Chosen rule vs old, side by side", "", "| samples | records | rule | accepted | wrong accepts | LLM calls saved |",
          "|---|---|---|---:|---:|---:|"]
    for half in (80, 160):
        for label in ("live records", "old records", "old + live"):
            for rule in (OLD, NEW):
                t = results.get((half, label, rule[0])) or next(
                    v for (h, lab, name), v in results.items() if h == half and lab == label
                    and next(g for g in grid if g[0] == name)[1:] == rule[1:])
                d = t["decisions"] or 1
                L.append(f"| {2 * half} | {label} | {rule[0]} | {t['accepted'] / d:.1%} | {t['wrong'] / d:.2%} | "
                         f"{t['saved'] / d:.1%} |")
    truths = live_truth()
    L += ["", "## The real live decisions, re-decided with the chosen rule", "",
          "| test | task | chunk | was | truth on eval pool | new rule |", "|---|---|---|---|---|---|"]
    for r in replay_live(NEW):
        tr = truths.get((r["test"], r["task"], r["chunk"]), "-")
        now = r["now"] + (" (cascade would then be tried; not recorded)" if r["cascade_untried"] else "")
        was = r["was_how"]
        flag = " **flips**" if (r["was"] == "migrated") != (r["now"] != "rejected") else ""
        L.append(f"| {r['test']} | {r['task']} | {r['chunk']} | {was} | {tr} | {now}{flag} |")
    path = ROOT / "eval" / "bench" / "gate_simulation.md"
    path.write_text("\n".join(L) + "\n")
    print("\n".join(L))


if __name__ == "__main__":
    main()
