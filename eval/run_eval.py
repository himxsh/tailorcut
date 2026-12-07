"""Evaluate Tailorcut on the demo apps against three baselines, and write eval/results.md.

  uv run python eval/run_eval.py [--samples 160] [--modes full,glm_first,naive,no_memory]

- Classification: scanner + classifier vs eval/expected.yaml (offline, free).
- Migration, per mode, on the same samples (they are cached per app, so every mode sees the same inputs):
  full             first model converts with memory, escalation agent fixes failures
  naive            option names copied from the code, no descriptions, no tuning, no agent
  glm_first        full, but GLM-5.3-Flash writes the first specs (the default before the first eval)
  escalation_only  the escalation model does every attempt (same as full now that both are DeepSeek)
  no_memory        full, but memory is neither read nor written
The "full" mode starts from an empty memory file, so later sites can learn from earlier ones.
Stops if the SIE balance falls under rules.yaml budget.stop_below_usd.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import tempfile

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from tailorcut import cli, sie  # noqa: E402
from tailorcut.classify import classify  # noqa: E402
from tailorcut.config import load_rules  # noqa: E402
from tailorcut.report import rows, totals  # noqa: E402
from tailorcut.scan import scan_path  # noqa: E402

APPS = ["helpdesk_app", "invoice_app"]
OUT = ROOT / "eval" / "out"


def classification_scores(rules: dict) -> dict:
    expected = yaml.safe_load((ROOT / "eval" / "expected.yaml").read_text())
    total = right = 0
    misses = []
    for app, sites in expected.items():
        found, _ = scan_path(ROOT / "demo_apps" / app, rules["call_patterns"])
        got = {f"{s.file}::{s.function}": classify(s, rules) for s in found}
        for key, want in sites.items():
            total += 1
            ok = key in got and got[key].kind == want["kind"]
            right += ok
            if not ok:
                misses.append(f"{app}/{key}: expected {want['kind']}, got {got[key].kind if key in got else 'not found'}")
        for key in set(got) - set(sites):
            misses.append(f"{app}/{key}: found but not expected")
    return {"sites": total, "correct": right, "misses": misses}


def glm_rules() -> str:
    """rules.yaml with GLM-5.3-Flash as the first conversion model."""
    rules = load_rules()
    rules["rewrite"]["first_model"] = "zai-org/GLM-5.3-Flash:relay"
    path = Path(tempfile.mkdtemp()) / "rules.yaml"
    path.write_text(yaml.safe_dump(rules), encoding="utf-8")
    return str(path)


def run_mode(mode: str, samples: int) -> dict:
    OUT.mkdir(parents=True, exist_ok=True)
    memory = OUT / "memory.jsonl"
    for name in {"full": "memory.jsonl", "glm_first": "memory-glm_first.jsonl"}.get(mode, "").split():
        (OUT / name).unlink(missing_ok=True)
    results = {}
    for app in APPS:
        argv = ["run", str(ROOT / "demo_apps" / app), "--samples", str(samples),
                "--mode", "full" if mode == "no_memory" else mode, "--out", str(OUT / f"{app}-{mode}.json")]
        argv += ["--no-memory"] if mode == "no_memory" else ["--memory", str(memory)]
        if mode == "glm_first":  # full, with its own fresh memory and GLM writing the first specs
            argv[argv.index("--mode") + 1] = "full"
            argv[argv.index("--memory") + 1] = str(OUT / "memory-glm_first.jsonl")
            argv = ["--rules", glm_rules()] + argv
        code = cli.main(argv)
        results[app] = json.loads((OUT / f"{app}-{mode}.json").read_text())
        if code == 3:
            break
    return results


def summarise(mode_results: dict) -> dict:
    out = {}
    for mode, apps in mode_results.items():
        rs = [r for report in apps.values() for r in rows(report)]
        migrated = [r for r in rs if r["status"] == "migrated"]
        gated = [r for r in rs if r["n"]]
        before = sum(r["credits_before"] or 0 for r in migrated)
        after = sum(r["credits_after"] or 0 for r in migrated)
        ledger = {}
        for report in apps.values():  # per-site credits: the process-wide ledger spans every mode
            for site in report["sites"]:
                for k, v in (site.get("credits") or {}).items():
                    ledger[k] = ledger.get(k, 0) + v
        acc = [(r["acc_before"], r["acc_after"]) for r in gated if r["acc_before"] is not None]
        out[mode] = {
            "convertible": len(gated), "migrated": len(migrated),
            "mean_agreement_migrated": (sum(r["agreement"] for r in migrated) / len(migrated)) if migrated else None,
            "mean_gate_metric": (sum((r["adjusted"] if r["adjusted"] is not None else r["agreement"]) for r in gated)
                                 / len(gated)) if gated else None,
            "mean_acc_before": (sum(a for a, _ in acc) / len(acc)) if acc else None,
            "mean_acc_after": (sum(b for _, b in acc) / len(acc)) if acc else None,
            "saving": (1 - after / before) if before else None,
            "attempts_per_site": (sum(r["attempts"] for r in gated) / len(gated)) if gated else None,
            "conversion_credits": ledger.get("convert", 0) + ledger.get("escalate", 0),
            "per_site": {f"{r['site']} {r['function']}": r for r in rs},
        }
    return out


def write_markdown(cls_scores: dict, summary: dict, samples: int) -> Path:
    pct = lambda x: "–" if x is None else f"{x:.1%}"  # noqa: E731
    lines = ["# Tailorcut evaluation", "",
             f"Demo apps: {', '.join(APPS)}. {samples} synthetic samples per call site, labelled by construction; "
             "half tune, half held-out. Every number below is on the held-out half.", "",
             "## Finding and classifying call sites", "",
             f"{cls_scores['correct']}/{cls_scores['sites']} call sites found and given the expected kind."]
    lines += [f"- {m}" for m in cls_scores["misses"]]
    lines += ["", "## Migration, against baselines", "",
              "| Mode | Sites gated | Migrated | Gate metric, mean over gated sites | Accuracy on known answers, "
              "before → after (mean) | Credits saved on migrated calls | Attempts per site | Credits spent converting |",
              "|---|---|---|---|---|---|---|---|"]
    for mode, s in summary.items():
        aps = "–" if s["attempts_per_site"] is None else f"{s['attempts_per_site']:.1f}"
        lines.append(f"| {mode} | {s['convertible']} | {s['migrated']} | {pct(s['mean_gate_metric'])} | "
                     f"{pct(s['mean_acc_before'])} → {pct(s['mean_acc_after'])} | {pct(s['saving'])} | {aps} | "
                     f"{s['conversion_credits']:,.0f} |")
    lines += ["", "## Per call site", ""]
    modes = list(summary)
    lines.append("| Call site | Kind | " + " | ".join(modes) + " |")
    lines.append("|---|---|" + "---|" * len(modes))
    keys = list(next(iter(summary.values()))["per_site"]) if summary else []
    for key in keys:
        cells = []
        for mode in modes:
            r = summary[mode]["per_site"].get(key)
            if not r:
                cells.append("–")
            elif r["n"]:
                cells.append(f"{r['status']} {pct(r['agreement'])}"
                             + (f" (acc {pct(r['acc_before'])}→{pct(r['acc_after'])})" if r["acc_before"] is not None else ""))
            else:
                cells.append(r["status"])
        kind = next(summary[m]["per_site"][key]["kind"] for m in modes if key in summary[m]["per_site"])
        lines.append(f"| `{key}` | {kind} | " + " | ".join(cells) + " |")
    lines += ["", "Cells: result, raw held-out agreement with the original, and accuracy on known answers before → after.",
              "The gate uses agreement where a disagreement counts only if the specialist also missed the known answer, "
              "and allows at most a 2-point accuracy drop (rules.yaml)."]
    path = ROOT / "eval" / "results.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--samples", type=int, default=None)
    parser.add_argument("--modes", default="full,glm_first,naive,no_memory")
    parser.add_argument("--summarise-only", action="store_true", help="rebuild results.md from eval/out, no SIE calls")
    args = parser.parse_args()
    if args.summarise_only:
        rules = load_rules()
        mode_results = {m: {app: json.loads((OUT / f"{app}-{m}.json").read_text()) for app in APPS
                            if (OUT / f"{app}-{m}.json").exists()} for m in args.modes.split(",")}
        summary = summarise(mode_results)
        (OUT / "summary.json").write_text(json.dumps(summary, indent=1, default=str), encoding="utf-8")
        print(write_markdown(classification_scores(rules), summary, args.samples or rules["gate"]["samples_per_site"]))
        return 0
    rules = load_rules()
    samples = args.samples or rules["gate"]["samples_per_site"]
    cls_scores = classification_scores(rules)
    print(f"classification: {cls_scores['correct']}/{cls_scores['sites']}")
    start = sie.balance()["usd"]
    mode_results = {}
    for mode in args.modes.split(","):
        mode_results[mode] = run_mode(mode, samples)
    summary = summarise(mode_results)
    (OUT / "summary.json").write_text(json.dumps(summary, indent=1, default=str), encoding="utf-8")
    path = write_markdown(cls_scores, summary, samples)
    print(f"wrote {path}; SIE balance ${start:.2f} → ${sie.balance()['usd']:.2f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
