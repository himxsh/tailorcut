"""Tailorcut as an MCP server (stdio), for Claude Code, Cursor and other MCP clients.

  tailorcut mcp

Tools:
- scan_repo(path)                   list LLM call sites: kind, confidence, target model, convertible + why
- explain_site(path, site_id)       one site in detail, with its code
- preview_rewrite(path, site_id)    before/after diff of the call; no file is written
- run_gate(path, site_id, samples)  shadow-test and gate one site on SIE (needs SIE_API_KEY; costs credits)

scan_repo, explain_site and preview_rewrite only parse files: nothing in the scanned project is imported
or run. run_gate uses the same pipeline as `tailorcut run`, which does call the project's function.
"""

from __future__ import annotations

import contextlib
import os
import sys
from pathlib import Path

from tailorcut import ci, rewrite
from tailorcut.classify import Classification, classify
from tailorcut.config import load_rules
from tailorcut.scan import CallSite, scan_path

try:  # mcp >= 2: FastMCP was renamed MCPServer
    from mcp.server.mcpserver import MCPServer as _Server
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as _Server

mcp = _Server(
    "tailorcut",
    instructions="Find LLM calls in Python code that could move to small specialist models on SIE. "
                 "Start with scan_repo; site ids from it feed explain_site, preview_rewrite and run_gate. "
                 "Only run_gate spends SIE credits.",
)

SNIPPET_LINES = 60


class ToolError(ValueError):
    pass


def _rules() -> dict:
    from tailorcut.cli import use_packaged_rules

    use_packaged_rules()
    return load_rules(os.environ.get("TAILORCUT_RULES") or None)


def _scan(path: str) -> tuple[Path, list[tuple[CallSite, Classification]], list[str], dict]:
    root = Path(path).expanduser().resolve()
    if not root.exists():
        raise ToolError(f"no such path: {path}")
    rules = _rules()
    sites, errors = scan_path(root, rules["call_patterns"])
    return root, [(s, classify(s, rules)) for s in sites], errors, rules


def _base(root: Path) -> Path:
    """The directory site.file is relative to."""
    return root.parent if root.is_file() else root


def _find(path: str, site_id: str):
    root, results, _, rules = _scan(path)
    for site, cls in results:
        if site.id == site_id:
            return root, site, cls, rules
    matches = [(s, c) for s, c in results if site_id in s.id]
    if len(matches) == 1:
        return root, matches[0][0], matches[0][1], rules
    ids = [s.id for s, _ in (matches or results)]
    raise ToolError(f"{'ambiguous' if matches else 'unknown'} site_id {site_id!r}; "
                    f"{'matches' if matches else 'known ids'}: {', '.join(ids) or 'none'}")


def _summary(site: CallSite, cls: Classification, rules: dict) -> dict:
    ok, why = ci.convertible(site, cls, rules)
    return {"id": site.id, "file": site.file, "line": site.line, "function": site.function, "kind": cls.kind,
            "confidence": round(cls.confidence, 2), "needs_check": cls.needs_check,
            "target_model": cls.target_model, "convertible": ok, "reason": why}


def _error(exc: Exception) -> dict:
    return {"error": str(exc)}


@mcp.tool()
def scan_repo(path: str) -> dict:
    """List the LLM call sites in a local Python project (a directory or one .py file) and what each could
    move to. Offline and free: files are parsed, never imported or run. Each site has an id for the other
    tools, its kind (label, yes_no, extract, rank, embed, generate), the classifier's confidence, the SIE
    specialist model it would move to, and whether Tailorcut would try it (with the reason)."""
    try:
        root, results, errors, rules = _scan(path)
    except (ToolError, FileNotFoundError) as exc:
        return _error(exc)
    sites = [_summary(s, c, rules) for s, c in results]
    return {"root": str(root), "count": len(sites), "convertible": sum(s["convertible"] for s in sites),
            "sites": sites, "skipped_files": errors}


@mcp.tool()
def explain_site(path: str, site_id: str) -> dict:
    """Explain one call site from scan_repo: the code around it, the prompt, the labels or fields the
    classifier found, and why it was classified that way. Offline and free; nothing is run."""
    try:
        root, site, cls, rules = _find(path, site_id)
    except (ToolError, FileNotFoundError) as exc:
        return _error(exc)
    lines = (_base(root) / site.file).read_text(encoding="utf-8").splitlines()
    first = (site.func_line or site.line) - 1
    last = min(site.func_end_line or site.end_line, first + SNIPPET_LINES)
    snippet = "\n".join(f"{n + 1:>4} {'>' if site.line <= n + 1 <= site.end_line else ' '} {lines[n]}"
                        for n in range(first, last))
    return {**_summary(site, cls, rules), "end_line": site.end_line, "via": site.via, "sdk_call": site.sdk_call,
            "model": site.model, "prompt": site.prompt[:1500], "system": (site.system or "")[:800] or None,
            "labels": cls.labels, "fields": cls.fields, "why": cls.reasons, "snippet": snippet,
            "snippet_truncated": (site.func_end_line or site.end_line) > last}


def _spec_for(root: Path, site: CallSite, cls: Classification, rules: dict, source: str) -> tuple[dict, str]:
    """The spec from the last `tailorcut run` that migrated this site, else the naive offline spec."""
    import json

    from tailorcut import convert

    run_file = _base(root) / ".tailorcut" / "run.json"
    if run_file.is_file():
        try:
            for r in json.loads(run_file.read_text(encoding="utf-8")).get("sites", []):
                if r.get("site", {}).get("id") == site.id and r.get("status") == "migrated" and r.get("spec"):
                    return r["spec"], f"the spec that passed the gate in {run_file}"
        except (OSError, ValueError):
            pass
    return convert.naive_spec(source, site, cls, rules), ("a first draft copied from the code (no model call, "
                                                          "not gated); run_gate tunes and checks it")


@mcp.tool()
def preview_rewrite(path: str, site_id: str) -> dict:
    """Show the before/after diff Tailorcut would make at one call site: only the LLM call expression is
    swapped for a call to the SIE helper (sie_client), the code reading the reply stays. Uses the spec from
    the last passing `tailorcut run` if there is one, else an untested draft. Offline and free; no file is
    written and nothing is run."""
    try:
        root, site, cls, rules = _find(path, site_id)
        ok, why = ci.convertible(site, cls, rules)
        if not ok:
            return {"id": site.id, "convertible": False, "reason": why}
        source = (_base(root) / site.file).read_text(encoding="utf-8")
        spec, spec_source = _spec_for(root, site, cls, rules, source)
        new = rewrite.apply(source, site, spec)
    except (ToolError, FileNotFoundError, ValueError, KeyError, SyntaxError) as exc:
        return _error(exc)
    return {"id": site.id, "file": site.file, "target_model": cls.target_model, "spec_source": spec_source,
            "diff": rewrite.unified_diff(source, new, site.file),
            "note": f"the rewrite also needs the helper package `{rewrite.HELPER_PACKAGE}/` next to the code "
                    "(`tailorcut run --apply` or the PR adds it)"}


@mcp.tool()
async def run_gate(path: str, site_id: str, samples: int = 0) -> dict:
    """COSTS SIE CREDITS. Shadow-test one call site for real: build sample inputs, run the original
    function on them, convert the call to the specialist model, and gate it on held-out samples (the same
    pipeline as `tailorcut run --site`). This imports and runs the project's function. Needs SIE_API_KEY
    in the server's environment and stops below the budget floor in rules.yaml. Returns the decision
    (migrated / rejected / skipped), held-out agreement, credit saving and the diff if it passed.
    samples 0 (the default) means rules.yaml gate.samples_per_site; fewer samples cost less but the gate's confidence
    bound rarely passes on small held-out halves."""
    if not os.environ.get("SIE_API_KEY", "").strip():
        return {"error": "SIE_API_KEY is not set in the MCP server's environment. run_gate spends SIE credits "
                         "and needs a key: e.g. `claude mcp add tailorcut -e SIE_API_KEY=... -- uvx --from "
                         "git+https://github.com/himxsh/tailorcut tailorcut mcp`. scan_repo, explain_site and "
                         "preview_rewrite work without one."}
    try:
        root, site, cls, rules = _find(path, site_id)
    except (ToolError, FileNotFoundError) as exc:
        return _error(exc)
    import anyio

    return await anyio.to_thread.run_sync(_gate, root, site, cls, rules, samples)


def _gate(root: Path, site: CallSite, cls: Classification, rules: dict, samples: int) -> dict:
    from tailorcut import pipeline, shadow, sie
    from tailorcut.memory import Memory

    base = _base(root)
    floor = float(rules.get("budget", {}).get("stop_below_usd", 10))
    # stdout is the MCP channel: anything the pipeline prints goes to stderr
    with contextlib.redirect_stdout(sys.stderr):
        try:
            sie.check_budget(floor)
            run = pipeline.run_site(base, site, cls, rules, pipeline.Options(
                n_samples=max(8, int(samples or rules["gate"]["samples_per_site"]))),
                                    Memory(None), base / ".tailorcut")
        except (sie.BudgetExceeded, RuntimeError, OSError) as exc:
            return _error(exc)
    d = run.to_dict()
    held = shadow.deciding_gate(d) if d.get("held_out_gate") else {}
    out = {"id": site.id, "status": d["status"], "reason": d["reason"], "samples": d.get("samples"),
           "held_out_agreement": held.get("agreement"), "credit_saving": (held.get("cost") or {}).get("saving"),
           "credits_spent": d.get("credits"), "seconds": d.get("seconds"), "spec": d.get("spec")}
    if d["status"] == "migrated" and d.get("spec"):
        source = (base / site.file).read_text(encoding="utf-8")
        out["diff"] = rewrite.unified_diff(source, rewrite.apply(source, site, d["spec"]), site.file)
    return out


def main() -> None:
    mcp.run("stdio")


if __name__ == "__main__":
    main()
