"""`tailorcut ci`: what the GitHub Action runs, in the user's own CI with the user's own secrets.

Modes:
- scan: find and classify LLM call sites. Offline, needs no keys.
- gate: scan, then shadow-test and gate every convertible site on SIE (needs SIE_API_KEY).
- pr:   gate, then put every rewrite that passed on one branch `tailorcut/convert-<short-sha>`, push it
        with the given token and open one pull request in the same repository.

Writes a Markdown report to $GITHUB_STEP_SUMMARY and the outputs below to $GITHUB_OUTPUT (both are
skipped when unset, so it also runs locally). Nothing converting is not an error: the exit code is
non-zero only for real failures (bad paths, missing keys in gate/pr mode, a crash, a failed push).
"""

from __future__ import annotations

import argparse
import base64
import dataclasses
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from tailorcut.classify import Classification, classify
from tailorcut.config import load_rules
from tailorcut.scan import CallSite, scan_path

MODES = ("scan", "gate", "pr")
# action.yml input -> the environment variable the composite step sets and `tailorcut ci` reads
INPUTS = {
    "mode": "TAILORCUT_MODE",
    "paths": "TAILORCUT_PATHS",
    "rules": "TAILORCUT_RULES",
    "samples": "TAILORCUT_SAMPLES",
    "sie-api-key": "SIE_API_KEY",
    "llm-api-key": "TAILORCUT_LLM_API_KEY",
    "github-token": "TAILORCUT_GITHUB_TOKEN",
    "base-branch": "TAILORCUT_BASE_BRANCH",
}
# inputs the action itself consumes (setup), not `tailorcut ci`
SETUP_INPUTS = ("python-version", "extra-deps")
OUTPUTS = ("sites-found", "convertible", "migrated", "pr-url")
PR_FOOTER = "🤖 Generated with [Claude Code](https://claude.com/claude-code)"


class CIError(RuntimeError):
    """A real failure: the action step fails."""


# ------------------------------------------------------------ GitHub Actions plumbing


def write_outputs(values: dict, path: str | None = None) -> None:
    """Append name=value lines to $GITHUB_OUTPUT (heredoc form for anything multi-line)."""
    path = path or os.environ.get("GITHUB_OUTPUT")
    if not path:
        return
    with open(path, "a", encoding="utf-8") as fh:
        for name, value in values.items():
            value = "" if value is None else str(value)
            if "\n" in value:
                fh.write(f"{name}<<TAILORCUT_EOF\n{value}\nTAILORCUT_EOF\n")
            else:
                fh.write(f"{name}={value}\n")


def write_summary(markdown: str, path: str | None = None) -> None:
    path = path or os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(markdown.rstrip() + "\n")


def _cell(text) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def _pct(x) -> str:
    return "–" if x is None else f"{x:.1%}"


# ------------------------------------------------------------ scanning


def split_paths(raw: str) -> list[str]:
    parts = [p.strip() for chunk in (raw or ".").splitlines() for p in chunk.replace(",", " ").split()]
    return [p for p in parts if p] or ["."]


def convertible(site: CallSite, cls: Classification, rules: dict) -> tuple[bool, str]:
    """Would `run` try this site? The same pre-checks pipeline.run_site makes before spending anything."""
    from tailorcut import rewrite

    if not cls.migrate:
        return False, "open-ended generation: left alone" if cls.kind == "generate" else f"{cls.kind}: no specialist model"
    if rules["kinds"][cls.kind].get("needs_reindex"):
        return False, "embedding swap needs a re-index: reported, not rewritten"
    if not site.function:
        return False, "module-level call"
    if site.shape in rewrite.UNREWRITABLE:
        return False, rewrite.UNREWRITABLE[site.shape]
    return True, f"→ {cls.target_model}"


def scan_roots(workspace: Path, paths: list[str], rules: dict) -> list[dict]:
    """[{root, rel, sites: [(site, cls)], errors}] for every requested path."""
    out = []
    for p in paths:
        root = (workspace / p).resolve()
        if not root.exists():
            raise CIError(f"path not found in the workspace: {p}")
        sites, errors = scan_path(root, rules["call_patterns"])
        out.append({"root": root, "rel": p, "sites": [(s, classify(s, rules)) for s in sites], "errors": errors})
    return out


# ------------------------------------------------------------ the report


def summary_markdown(mode: str, scanned: list[dict], runs: list[dict], rules: dict, counts: dict,
                     pr_url: str | None = None, notes: list[str] | None = None) -> str:
    by_id = {(str(r["_root"]), r["site"]["id"]): r for r in runs}
    lines = [f"## Tailorcut ({mode})", ""]
    line = (f"**{counts['sites-found']}** LLM call sites, **{counts['convertible']}** could move to a specialist "
            f"model on SIE")
    if mode != "scan":
        line += f", **{counts['migrated']}** passed the gate"
    lines += [line + ".", ""]
    if pr_url:
        lines += [f"Pull request: {pr_url}", ""]
    for note in notes or []:
        lines += [f"> {note}", ""]
    header = "| Call site | Kind | Conf. | Move to |" + (" Result | Held-out agreement | Credit saving |" if mode != "scan" else " Notes |")
    lines += [header, "|" + "---|" * (header.count("|") - 1)]
    for entry in scanned:
        for site, cls in entry["sites"]:
            where = f"`{_cell(Path(entry['rel']) / site.file)}:{site.line}` `{_cell(site.function or '<module>')}()`"
            ok, why = convertible(site, cls, rules)
            row = f"| {where} | {cls.kind}{' ?' if cls.needs_check else ''} | {cls.confidence:.2f} | " \
                  f"{_cell(cls.target_model or 'leave alone')} |"
            if mode == "scan":
                row += f" {_cell(why if not ok else ', '.join(cls.labels or cls.fields) or '')} |"
            else:
                r = by_id.get((str(entry["root"]), site.id))
                if r is None:
                    row += f" not tried | – | – |"
                else:
                    from tailorcut import shadow

                    held = shadow.deciding_gate(r)
                    saving = (held.get("cost") or {}).get("saving")
                    row += (f" **{r['status']}**: {_cell(r['reason'][:160])} | {_pct(held.get('agreement'))} | "
                            f"{'–' if saving is None else f'{saving:.0%}'} |")
            lines.append(row)
        for err in entry["errors"]:
            lines.append(f"\nSkipped `{_cell(err)}`")
    if counts["sites-found"] == 0:
        lines.append("\nNo LLM call sites found.")
    if mode == "scan" and counts["convertible"]:
        lines += ["", "Run with `mode: gate` (needs `sie-api-key`) to shadow-test these on held-out samples, "
                      "or `mode: pr` to also open a pull request for the ones that pass."]
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------ gating


def gate_sites(scanned: list[dict], rules: dict, n_samples: int | None, workdir: Path) -> tuple[list[dict], str | None]:
    """Run the existing pipeline on every convertible site. Returns (runs, stopped-reason)."""
    from tailorcut import pipeline, sie
    from tailorcut.memory import Memory

    floor = float(rules.get("budget", {}).get("stop_below_usd", 10))
    try:
        sie.check_budget(floor)
    except sie.BudgetExceeded as exc:
        return [], str(exc)
    memory = Memory(workdir / "memory.jsonl")
    opts = pipeline.Options(n_samples=n_samples or rules["gate"]["samples_per_site"])
    runs = []
    for entry in scanned:
        root = entry["root"]
        if not root.is_dir():
            continue
        site_workdir = workdir / (entry["rel"].strip("./").replace("/", "__") or "root")
        for site, cls in entry["sites"]:
            if not convertible(site, cls, rules)[0]:
                continue
            try:
                run = pipeline.run_site(root, site, cls, rules, opts, memory, site_workdir)
            except sie.BudgetExceeded as exc:
                return runs, str(exc)
            d = run.to_dict()
            d["_root"] = str(root)
            runs.append(d)
    return runs, None


# ------------------------------------------------------------ the pull request


def build_changes(runs: list[dict], rules: dict) -> dict[Path, str]:
    """Every file the PR writes, {absolute path: content}, with several rewrites in one file combined."""
    from tailorcut import pr, rewrite

    changes: dict[Path, str] = {}
    migrated = [r for r in runs if r["status"] == "migrated"]
    for r in migrated:
        root = Path(r["_root"])
        for rel, content in pr.build(root, r, rules).items():
            if rel != r["site"]["file"]:
                changes[root / rel] = content
    # the rewritten sources: bottom-up per file, so earlier rewrites never move later call sites
    by_file: dict[Path, list[dict]] = {}
    for r in migrated:
        by_file.setdefault(Path(r["_root"]) / r["site"]["file"], []).append(r)
    for path, rs in by_file.items():
        text, shift = path.read_text(encoding="utf-8"), 0
        for r in sorted(rs, key=lambda r: r["site"]["line"], reverse=True):
            site = pr.site_from_dict(r["site"])
            site = dataclasses.replace(site, line=site.line + shift, end_line=site.end_line + shift)
            had_import = rewrite.HELPER_IMPORT in text
            text = rewrite.apply(text, site, r["spec"])
            if not had_import and rewrite.HELPER_IMPORT in text:
                shift = 1  # add_import puts one line above every call site
        changes[path] = text
    return changes


def pr_text(runs: list[dict], rules: dict) -> tuple[str, str]:
    from tailorcut import pr

    migrated = [r for r in runs if r["status"] == "migrated"]
    if len(migrated) == 1:
        return pr.pr_title(migrated[0]), pr.pr_body(migrated[0], rules)
    title = f"Move {len(migrated)} LLM calls to specialist models on SIE"
    parts = [pr.pr_body(r, rules).replace(PR_FOOTER, "").strip() for r in migrated]
    body = f"Tailorcut moved {len(migrated)} call sites; each passed the held-out gate on its own.\n\n"
    body += "\n\n---\n\n".join(f"### `{r['site']['function']}()` in `{r['site']['file']}`\n\n{p}"
                               for r, p in zip(migrated, parts))
    return title, body + "\n\n" + PR_FOOTER + "\n"


def _git(args: list[str], cwd: Path, **kw) -> str:
    out = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True, **kw)
    return out.stdout.strip()


def open_pull_request(workspace: Path, runs: list[dict], rules: dict, token: str, base: str | None) -> str:
    """One branch, one commit with every passing rewrite, one PR. Returns the PR URL."""
    if not token:
        raise CIError("mode pr needs github-token (with contents: write and pull-requests: write)")
    git_root = Path(_git(["rev-parse", "--show-toplevel"], workspace)).resolve()
    sha = _git(["rev-parse", "--short=7", "HEAD"], git_root)
    branch = f"tailorcut/convert-{sha}"
    base = base or os.environ.get("GITHUB_BASE_REF") or os.environ.get("GITHUB_REF_NAME") \
        or _git(["rev-parse", "--abbrev-ref", "HEAD"], git_root)

    changes = build_changes(runs, rules)
    _git(["checkout", "-B", branch], git_root)
    for path, content in changes.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    rels = sorted(str(p.resolve().relative_to(git_root)) for p in changes)
    _git(["add", "--", *rels], git_root)
    title, body = pr_text(runs, rules)
    _git(["-c", "user.name=github-actions[bot]",
          "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com",
          "commit", "-m", title, "-m", "Generated by Tailorcut: every change passed the held-out shadow gate."],
         git_root)

    server = os.environ.get("GITHUB_SERVER_URL", "https://github.com").rstrip("/")
    repo = os.environ.get("GITHUB_REPOSITORY")
    remote = f"{server}/{repo}.git" if repo else "origin"
    auth = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    # reset any extraheader left by actions/checkout, then send this token (it never appears in argv as a URL)
    _git(["-c", f"http.{server}/.extraheader=", "-c", f"http.{server}/.extraheader=AUTHORIZATION: basic {auth}",
          "push", "--force", remote, f"HEAD:refs/heads/{branch}"], git_root)

    env = {**os.environ, "GH_TOKEN": token}
    with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as fh:
        fh.write(body)
        body_file = fh.name
    try:
        args = ["gh", "pr", "create", "--base", base, "--head", branch, "--title", title, "--body-file", body_file]
        if repo:
            args += ["--repo", repo]
        out = subprocess.run(args, cwd=git_root, env=env, capture_output=True, text=True)
        if out.returncode == 0:
            return out.stdout.strip().splitlines()[-1]
        # a re-run on the same commit: the PR already exists, report it
        view = subprocess.run(["gh", "pr", "view", branch, "--json", "url", "-q", ".url", *(["--repo", repo] if repo else [])],
                              cwd=git_root, env=env, capture_output=True, text=True)
        if view.returncode == 0 and view.stdout.strip():
            return view.stdout.strip()
        raise CIError(f"gh pr create failed: {out.stderr.strip()[:500]}")
    finally:
        os.unlink(body_file)


# ------------------------------------------------------------ entry point


def run(args: argparse.Namespace) -> int:
    mode = args.mode
    if mode not in MODES:
        raise CIError(f"mode must be one of {', '.join(MODES)}, got {mode!r}")
    workspace = Path(args.workspace or os.environ.get("GITHUB_WORKSPACE") or Path.cwd()).resolve()
    rules = load_rules(args.rules or None)
    scanned = scan_roots(workspace, split_paths(args.paths), rules)
    all_sites = [(s, c) for e in scanned for s, c in e["sites"]]
    counts = {"sites-found": len(all_sites),
              "convertible": sum(convertible(s, c, rules)[0] for s, c in all_sites),
              "migrated": 0}
    runs, notes, pr_url = [], [], ""

    if mode in ("gate", "pr") and counts["convertible"]:
        if not os.environ.get("SIE_API_KEY", "").strip():
            raise CIError(f"mode {mode} needs sie-api-key (pass it from a repository secret); "
                          "mode scan needs no keys")
        workdir = Path(args.workdir or Path(os.environ.get("RUNNER_TEMP") or tempfile.gettempdir()) / "tailorcut")
        workdir.mkdir(parents=True, exist_ok=True)
        samples = int(args.samples) if str(args.samples or "").strip() else None
        runs, stopped = gate_sites(scanned, rules, samples, workdir)
        if stopped:
            notes.append(f"Stopped early: {stopped}")
            print(f"::warning::Tailorcut stopped early: {stopped}")
        counts["migrated"] = sum(r["status"] == "migrated" for r in runs)
        (workdir / "ci-run.json").write_text(json.dumps(runs, indent=1, default=str), encoding="utf-8")
        if mode == "pr" and counts["migrated"]:
            pr_url = open_pull_request(workspace, runs, rules, args.github_token or "", args.base_branch or None)
        elif mode == "pr":
            notes.append("Nothing passed the gate, so no pull request was opened.")
    elif mode != "scan":
        notes.append("Nothing to gate: no call site can move to a specialist model.")

    md = summary_markdown(mode, scanned, runs, rules, counts, pr_url, notes)
    write_summary(md)
    write_outputs({**counts, "pr-url": pr_url})
    print(md)
    return 0


def add_parser(sub) -> None:
    env = os.environ.get
    p = sub.add_parser("ci", help="run inside CI (the GitHub Action): scan, gate or open a PR")
    p.add_argument("--mode", default=env(INPUTS["mode"]) or "scan", help="scan (no keys) | gate | pr")
    p.add_argument("--paths", default=env(INPUTS["paths"]) or ".", help="paths in the workspace, space/comma/newline separated")
    p.add_argument("--samples", default=env(INPUTS["samples"]) or "", help="samples per call site")
    p.add_argument("--github-token", default=env(INPUTS["github-token"]) or env("GH_TOKEN") or "")
    p.add_argument("--base-branch", default=env(INPUTS["base-branch"]) or "")
    p.add_argument("--workspace", help="repository root (default: $GITHUB_WORKSPACE, then the current directory)")
    p.add_argument("--workdir", help="samples and caches (default: $RUNNER_TEMP/tailorcut, outside the repo)")
    p.set_defaults(func=main)


def main(args: argparse.Namespace) -> int:
    if not getattr(args, "rules", None):
        args.rules = os.environ.get(INPUTS["rules"]) or None
    try:
        return run(args)
    except CIError as exc:
        print(f"::error::{exc}")
        return 2
    except subprocess.CalledProcessError as exc:
        cmd = " ".join(str(c) for c in exc.cmd[:3])
        print(f"::error::`{cmd} …` failed: {(exc.stderr or '').strip()[:500]}")
        return 1
