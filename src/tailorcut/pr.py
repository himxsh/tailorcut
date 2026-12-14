"""What a migrated call site ships with, and how it gets to the repo.

For every site that passed the gate:
- the rewritten file, plus `_tailorcut/sie_client.py` next to the app's top-level package
- `tailorcut/evidence/<site>.md`: the gate's numbers, the disagreements, cost and latency
- `tests/tailorcut/test_<site>_shadow.py` + recorded samples: replays held-out inputs on SIE and
  fails if agreement with the original model's recorded answers drops below the gate

Default is a dry run: a PR bundle (patch, body, files) under `.tailorcut/prs/<site>/`. `--apply`
writes the files into the working tree. `--open-prs` makes one branch, commit and pull request
per site with git and gh.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from tailorcut import rewrite, shadow
from tailorcut.samples import slug as site_slug
from tailorcut.scan import CallSite, Usage

CREDIT_USD = 0.00001


def site_from_dict(d: dict) -> CallSite:
    return CallSite(**{**d, "usage": Usage(**d["usage"])})


def _pct(x) -> str:
    return "–" if x is None else f"{x:.1%}"


def _num(x, digits=1) -> str:
    return "–" if x is None else f"{x:.{digits}f}"


def evidence_md(run: dict, rules: dict) -> str:
    site, cls, held, tune = run["site"], run["classification"], shadow.deciding_gate(run), run["tune_gate"] or {}
    cost = held.get("cost", {})
    spec = run["spec"] or {}
    b, a = cost.get("before_credits_per_call") or 0, cost.get("after_credits_per_call") or 0
    lines = [
        f"# `{site['function']}()` → `{spec.get('model')}`",
        "",
        f"**{run['status'].upper()}**: {run['reason']}",
        "",
        *([shadow.cascade_note(run), ""] if shadow.cascade_note(run) else []),
        f"Call site: `{site['file']}:{site['line']}` · kind: **{cls['kind']}** "
        f"(classifier confidence {cls['confidence']:.2f}) · before: `{rules['before_model']}` on SIE",
        "",
        "## Held-out result (decides the gate)",
        "",
        "| | |",
        "|---|---|",
        f"| Samples | {held.get('n')} held-out ({run['samples'].get('source')}, written by `{run['samples'].get('writer')}` "
        f"for a known answer), {run['samples'].get('tune')} more used for tuning |",
        f"| Agreement with the original | {_pct(held.get('agreement'))} |",
    ]
    if held.get("adjusted_agreement") is not None:
        lines.append(f"| …counting cases where the specialist gave the known right answer | "
                     f"{_pct(held.get('adjusted_agreement'))} (gate: {held.get('threshold', 0):.0%}) |")
    else:
        lines.append(f"| Gate | {held.get('threshold', 0):.0%} |")
    if held.get("before_accuracy") is not None:
        lines.append(f"| Accuracy on known answers, before → after | {_pct(held['before_accuracy'])} → "
                     f"{_pct(held['after_accuracy'])} |")
    lines += [
        f"| Credits per call, before → after | {_num(b)} → {_num(a)} "
        f"({'–' if cost.get('saving') is None else f'{cost['saving']:.0%} less'}) |",
        f"| Cost per 1M calls, before → after | ${b * CREDIT_USD * 1e6:,.0f} → ${a * CREDIT_USD * 1e6:,.0f} |",
        f"| Median latency, before → after | {_num(cost.get('before_ms'), 0)} ms → {_num(cost.get('after_ms'), 0)} ms |",
        f"| Errors in the rewritten code | {held.get('errors', 0)} |",
        "",
    ]
    if run["samples"].get("before_errors"):
        lines += [f"The original function raised on {run['samples']['before_errors']} of {run['samples']['n']} samples "
                  f"(e.g. `{run['samples'].get('before_error_example')}`); those samples are left out of the comparison.", ""]
    if held.get("reasons"):
        lines += ["Why it did not pass:", ""] + [f"- {r}" for r in held["reasons"]] + [""]
    fails = held.get("failures") or []
    if fails:
        lines += ["## Where they disagreed (held-out)", "", "| Input | Before | After | Known answer |", "|---|---|---|---|"]
        for f in fails[:10]:
            text = " / ".join(str(v) for v in f["args"].values()).replace("|", "\\|").replace("\n", " ")[:160]
            lines.append(f"| {text} | `{_short(f['before'])}` | `{_short(f['after'])}` | `{_short(f['gold'])}` |")
        lines.append("")
    lines += ["## How the conversion was found", "", "| # | By | Model | Tune-half result |", "|---|---|---|---|"]
    for i, att in enumerate(run["attempts"], 1):
        g = att.get("gate") or {}
        res = "; ".join(att.get("problems") or []) or (att.get("error") or "")
        if g:
            res = f"agreement {_pct(g.get('agreement'))}" + (" ✓" if g.get("passed") else "") + (
                f" ({'; '.join(g['reasons'])[:140]})" if g.get("reasons") else "")
        lines.append(f"| {i} | {att.get('by')} | `{att.get('model')}` | {res.replace('|', '/')} |")
    if spec.get("threshold") is not None:
        lines += ["", f"Decision threshold tuned on the tune half: `{spec['positive']}` needs p ≥ {spec['threshold']}."]
    if run.get("escalation") and run["escalation"].get("lesson"):
        lines += ["", f"Escalation agent's lesson: _{run['escalation']['lesson']}_"]
    lines += ["", "## The conversion", "", "```json", json.dumps(spec, indent=2), "```", "",
              f"Tailorcut spent {sum(run['credits'].values()):,.0f} credits (${sum(run['credits'].values()) * CREDIT_USD:.3f}) "
              f"on this site: " + ", ".join(f"{k} {v:,.0f}" for k, v in run["credits"].items()) + "."]
    return "\n".join(lines) + "\n"


def _short(v, n=60) -> str:
    s = json.dumps(v) if not isinstance(v, str) else v
    s = s.replace("|", "/").replace("\n", " ").replace("`", "'")
    return s if len(s) <= n else s[:n] + "…"


TEST_TEMPLATE = '''"""Shadow regression test for `{function}()`, added by Tailorcut.

Replays {n} recorded held-out inputs through the migrated function on SIE and fails if it agrees
with the original model's recorded answers (or the known right answer) less than {threshold:.0%}
of the time. Needs SIE_API_KEY; skipped without it.
"""

import json
import os
import re
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / {import_root!r}))

RECORDS = json.loads((HERE / "{slug}.samples.json").read_text(encoding="utf-8"))
THRESHOLD = {threshold}
KIND = {kind!r}


def _norm(v):
    if isinstance(v, bool) or v is None:
        return v
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, (list, tuple)):
        return [_norm(x) for x in v]
    if isinstance(v, dict):
        return {{k: _norm(x) for k, x in v.items()}}
    t = re.sub(r"\\s+", " ", str(v)).strip().lower().strip(".")
    t2 = re.sub(r"[$€£₹,]", "", t)
    try:
        return float(t2)
    except ValueError:
        return t or None


def _score(got, rec):
    """1.0 when `got` matches the recorded original answer or the known right answer."""
    if KIND == "extract":
        fields = set(rec["before"] or {{}}) | set(got or {{}})
        return sum(_norm((got or {{}}).get(f)) in (_norm((rec["before"] or {{}}).get(f)),
                   _norm((rec["gold"] or {{}}).get(f) if rec["gold"] else object())) for f in fields) / max(len(fields), 1)
    if KIND == "rank":
        before, got = [str(x) for x in rec["before"] or []], [str(x) for x in got or []]
        k = min(5, len(before)) or 1
        overlap = len(set(before[:k]) & set(got[:k])) / k
        return 1.0 if rec["gold"] is not None and got[:1] == [str(rec["gold"])] else overlap
    return 1.0 if _norm(got) in (_norm(rec["before"]), _norm(rec["gold"])) else 0.0


@pytest.mark.skipif(not os.environ.get("SIE_API_KEY"), reason="needs SIE_API_KEY")
def test_{function}_still_agrees_with_original():
    from {module} import {function}

    scores = [_score({function}(**rec["args"]), rec) for rec in RECORDS]
    agreement = sum(scores) / len(scores)
    assert agreement >= THRESHOLD, f"agreement {{agreement:.1%}} < {{THRESHOLD:.0%}}"
'''


def build(repo: Path, run: dict, rules: dict) -> dict[str, str]:
    """Every file the PR adds or changes, as {repo-relative path: content}."""
    site = site_from_dict(run["site"])
    slug = site_slug(site)
    old = (repo / site.file).read_text(encoding="utf-8")
    files = {site.file: rewrite.apply(old, site, run["spec"])}
    root = rewrite.import_root(repo, site.file)
    rel_root = root.relative_to(repo.resolve()) if root != repo.resolve() else Path(".")
    pkg = (rel_root / rewrite.HELPER_PACKAGE).as_posix()
    files[f"{pkg}/__init__.py"] = '"""Helpers added by Tailorcut: specialist-model calls on Superlinked SIE."""\n'
    files[f"{pkg}/sie_client.py"] = rewrite.TEMPLATE.read_text(encoding="utf-8")
    files[f"tailorcut/evidence/{slug}.md"] = evidence_md(run, rules)
    held = shadow.deciding_gate(run)
    records = [{k: r[k] for k in ("args", "gold", "before")} for r in held["records"]]
    files[f"tests/tailorcut/{slug}.samples.json"] = json.dumps(records, indent=1, default=str) + "\n"
    files[f"tests/tailorcut/test_{slug}_shadow.py"] = TEST_TEMPLATE.format(
        function=site.function, n=len(records), threshold=held["threshold"], import_root=rel_root.as_posix(),
        slug=slug, kind=run["spec"]["kind"], module=rewrite.module_name(repo, site.file))
    return files


def pr_title(run: dict) -> str:
    site, spec = run["site"], run["spec"]
    return f"Move {site['function']}() to {spec['model'].split('/')[-1]} on SIE"


def pr_body(run: dict, rules: dict) -> str:
    held = shadow.deciding_gate(run)
    cost = held["cost"]
    site = run["site"]
    body = [
        f"Tailorcut found that `{site['function']}()` in `{site['file']}` asks a big chat model to do a "
        f"**{run['classification']['kind']}** job, and moved that one call to `{run['spec']['model']}` on "
        f"Superlinked SIE. The code that reads the reply is unchanged: the helper returns the same reply shape.",
        "",
        *([shadow.cascade_note(run), ""] if shadow.cascade_note(run) else []),
        f"- Held-out agreement with the original: **{_pct(held['agreement'])}**"
        + (f" ({_pct(held['adjusted_agreement'])} counting known-right answers)" if held.get("adjusted_agreement") is not None else ""),
    ]
    if held.get("before_accuracy") is not None:
        body.append(f"- Accuracy on known answers: {_pct(held['before_accuracy'])} → {_pct(held['after_accuracy'])}")
    body += [
        f"- Credits per call: {_num(cost['before_credits_per_call'])} → {_num(cost['after_credits_per_call'])}"
        + (f" (**{cost['saving']:.0%} less**)" if cost.get("saving") is not None else ""),
        f"- Median latency: {_num(cost.get('before_ms'), 0)} ms → {_num(cost.get('after_ms'), 0)} ms",
        "",
        "Files:",
        f"- `{site['file']}`: the call expression now calls `_tailorcut.sie_client`",
        "- `_tailorcut/sie_client.py`: the helper (needs `sie-sdk` and `SIE_API_KEY`)",
        "- `tailorcut/evidence/…md`: full numbers, disagreements and how the conversion was found",
        "- `tests/tailorcut/test_…_shadow.py`: replays the recorded held-out inputs; fails if agreement drops",
        "",
        "🤖 Generated with [Claude Code](https://claude.com/claude-code)",
    ]
    return "\n".join(body) + "\n"


def write_bundle(repo: Path, run: dict, rules: dict, out_dir: Path) -> dict:
    """Dry run: patch + body + files under out_dir. The repo is not touched."""
    files = build(repo, run, rules)
    if out_dir.exists():
        shutil.rmtree(out_dir)
    (out_dir / "files").mkdir(parents=True)
    patch = []
    for rel, content in files.items():
        target = out_dir / "files" / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        old_path = repo / rel
        old = old_path.read_text(encoding="utf-8") if old_path.exists() else ""
        patch.append(rewrite.unified_diff(old, content, rel) if old else
                     rewrite.unified_diff("", content, rel).replace(f"--- a/{rel}", "--- /dev/null", 1))
    (out_dir / "patch.diff").write_text("".join(patch), encoding="utf-8")
    (out_dir / "title.txt").write_text(pr_title(run) + "\n", encoding="utf-8")
    (out_dir / "body.md").write_text(pr_body(run, rules), encoding="utf-8")
    return {"bundle": str(out_dir), "patch": str(out_dir / "patch.diff"), "files": sorted(files)}


def apply_files(repo: Path, run: dict, rules: dict) -> list[str]:
    files = build(repo, run, rules)
    for rel, content in files.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(content, encoding="utf-8")
    return sorted(files)


def open_pr(repo: Path, run: dict, rules: dict, base: str | None = None) -> str:
    """One branch, one commit, one pull request (git + gh). Only called with --open-prs."""
    git_root = Path(subprocess.check_output(["git", "rev-parse", "--show-toplevel"], cwd=repo, text=True).strip())
    prefix = repo.resolve().relative_to(git_root)
    site = site_from_dict(run["site"])
    branch = f"tailorcut/{site_slug(site)}"
    files = build(repo, run, rules)
    base = base or subprocess.check_output(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=git_root, text=True).strip()
    with tempfile.TemporaryDirectory(prefix="tailorcut-pr-") as tmp:
        wt = Path(tmp) / "wt"
        subprocess.run(["git", "worktree", "add", "-B", branch, str(wt), base], cwd=git_root, check=True,
                       capture_output=True)
        try:
            for rel, content in files.items():
                path = wt / prefix / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content, encoding="utf-8")
            subprocess.run(["git", "add", "-A"], cwd=wt, check=True)
            subprocess.run(["git", "commit", "-m", pr_title(run), "-m",
                            "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"], cwd=wt, check=True,
                           capture_output=True)
            subprocess.run(["git", "push", "-u", "origin", branch, "--force-with-lease"], cwd=wt, check=True,
                           capture_output=True)
            body = Path(tmp) / "body.md"
            body.write_text(pr_body(run, rules), encoding="utf-8")
            out = subprocess.run(["gh", "pr", "create", "--base", base, "--head", branch, "--title", pr_title(run),
                                  "--body-file", str(body)], cwd=wt, check=True, capture_output=True, text=True)
            return out.stdout.strip()
        finally:
            subprocess.run(["git", "worktree", "remove", "--force", str(wt)], cwd=git_root, capture_output=True)
