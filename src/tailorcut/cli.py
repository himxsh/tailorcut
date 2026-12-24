"""Tailorcut: move a codebase's simple LLM calls to specialist models on SIE, behind a measured gate.

  tailorcut scan <path>      list LLM call sites and what each could move to (offline)
  tailorcut run <path>       scan, convert, gate and package one PR per call site that passes
  tailorcut report <path>    summarise the last run (terminal + static HTML)
  tailorcut serve            web page: scan a public GitHub repo by URL (parse only, nothing is run)
  tailorcut ci               what the GitHub Action runs: --mode scan | gate | pr
  tailorcut mcp              MCP server on stdio, for Claude Code / Cursor
  tailorcut balance          the SIE credit balance, what this key spent, and the budget floor

scan, serve and mcp need no keys. run, balance, and ci in gate/pr mode, need SIE_API_KEY (env or .env).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from rich.console import Console
from rich.table import Table

from tailorcut import config
from tailorcut.classify import classify
from tailorcut.config import load_rules
from tailorcut.scan import scan_path

PACKAGED_RULES = Path(__file__).resolve().parent / "rules.yaml"  # put in the wheel by pyproject.toml


def use_packaged_rules() -> None:
    """Installed from a wheel there is no repo checkout: fall back to the rules.yaml shipped in the package."""
    if not config.REPO_RULES.is_file() and PACKAGED_RULES.is_file():
        config.REPO_RULES = PACKAGED_RULES


def cmd_scan(args: argparse.Namespace) -> int:
    rules = load_rules(args.rules)
    root = Path(args.path)
    if not root.exists():
        print(f"no such path: {root}", file=sys.stderr)
        return 2
    sites, errors = scan_path(root, rules["call_patterns"])
    results = [(site, classify(site, rules)) for site in sites]

    out = Path(args.out) if args.out else root.resolve() / ".tailorcut" / "scan.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(
            {"root": str(root.resolve()), "errors": errors,
             "sites": [{"site": s.to_dict(), "classification": c.to_dict()} for s, c in results]},
            indent=2,
        ),
        encoding="utf-8",
    )

    console = Console()
    table = Table(title=f"LLM call sites in {root}", show_lines=True)
    for col in ("Call site", "Kind", "Conf.", "Move to", "Why"):
        table.add_column(col, overflow="fold")
    for site, c in results:
        detail = ""
        if c.labels:
            detail = f"labels: {', '.join(c.labels)}\n"
        elif c.fields:
            detail = f"fields: {', '.join(c.fields)}\n"
        table.add_row(
            f"{site.file}:{site.line}\n{site.function or '<module>'}()",
            c.kind + (" ?" if c.needs_check else ""),
            f"{c.confidence:.2f}",
            c.target_model or "[dim]leave alone[/dim]",
            detail + "\n".join(f"• {r}" for r in c.reasons[:3]),
        )
    console.print(table)
    movable = sum(c.migrate for _, c in results)
    console.print(f"{len(results)} call sites; {movable} can move to a specialist model on SIE. Saved {out}")
    for err in errors:
        console.print(f"[yellow]skipped {err}[/yellow]")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    import time

    from tailorcut import pipeline, pr, sie
    from tailorcut.memory import Memory

    rules = load_rules(args.rules)
    root = Path(args.path).resolve()
    workdir = Path(args.workdir).resolve() if args.workdir else root / ".tailorcut"
    sites, errors = scan_path(root, rules["call_patterns"])
    if args.site:
        sites = [s for s in sites if args.site in s.id]
    floor = float(rules.get("budget", {}).get("stop_below_usd", 10))
    try:
        start_balance = sie.check_budget(floor)
    except sie.BudgetExceeded as exc:
        print(exc, file=sys.stderr)
        return 3
    memory = Memory(Path(args.memory) if args.memory else None, enabled=not args.no_memory)
    opts = pipeline.Options(n_samples=args.samples or rules["gate"]["samples_per_site"], mode=args.mode,
                            concurrency=args.concurrency)
    console = Console(stderr=True)
    console.print(f"Tailorcut run on {root}: {len(sites)} call sites, mode {args.mode}, {opts.n_samples} samples "
                  f"per site, SIE balance ${start_balance['usd']:.2f}")
    runs, stopped = [], None
    started = time.time()
    for site in sites:
        try:
            run = pipeline.run_site(root, site, classify(site, rules), rules, opts, memory, workdir)
        except sie.BudgetExceeded as exc:
            stopped = str(exc)
            console.print(f"[red]{exc}[/red]")
            break
        d = run.to_dict()
        if run.status == "migrated":
            slug = __import__("tailorcut.samples", fromlist=["slug"]).slug(site)
            d["files"] = pr.write_bundle(root, d, rules, workdir / "prs" / slug)
            if args.apply:
                d["files"]["applied"] = pr.apply_files(root, d, rules)
            if args.open_prs:
                d["files"]["pr_url"] = pr.open_pr(root, d, rules)
                console.print(f"  opened {d['files']['pr_url']}")
        runs.append(d)
    end_balance = sie.balance()
    report = {"root": str(root), "mode": args.mode, "samples_per_site": opts.n_samples, "time": time.time(),
              "seconds": round(time.time() - started, 1), "errors": errors, "sites": runs, "stopped": stopped,
              "ledger": sie.LEDGER.to_dict(), "balance_usd": {"start": start_balance["usd"], "end": end_balance["usd"]}}
    out = Path(args.out) if args.out else workdir / f"run-{args.mode}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")
    (workdir / "run.json").write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")
    from tailorcut.report import print_summary, write_html

    print_summary(report, Console())
    html = write_html(report, workdir / "report")
    Console().print(f"Saved {out} and {html}")
    return 0 if not stopped else 3


def cmd_balance(args: argparse.Namespace) -> int:
    from tailorcut import sie

    def one_line(exc: BaseException) -> str:
        """httpx messages carry a second 'For more information' line; an empty message falls back to the class name."""
        lines = str(exc).strip().splitlines()
        return lines[0] if lines else type(exc).__name__

    rules = load_rules(args.rules)
    floor = float(rules.get("budget", {}).get("stop_below_usd", 10))
    try:
        info = sie.balance()
    except RuntimeError as exc:
        print(one_line(exc), file=sys.stderr)
        return 2
    except Exception as exc:  # httpx status errors and network failures
        print(f"could not read the SIE balance: {one_line(exc)}", file=sys.stderr)
        return 2
    below = info["usd"] < floor
    if args.json:
        print(json.dumps({"credits": info["credits"], "usd": info["usd"],
                          "key_spent_credits": info["key_spent_credits"],
                          "stop_below_usd": floor, "below_floor": below}))
    else:
        spent_usd = info["key_spent_credits"] * sie.CREDIT_USD
        print(f"Balance: ${info['usd']:.2f} ({info['credits']:,.0f} credits)")
        print(f"This key has spent {info['key_spent_credits']:,.0f} credits (${spent_usd:.2f})")
        print(f"Budget floor: ${floor:.2f}; runs {'will stop' if below else 'are allowed'}")
    return 3 if below else 0


def cmd_report(args: argparse.Namespace) -> int:
    from tailorcut.report import print_summary, write_html

    root = Path(args.path).resolve()
    path = Path(args.run) if args.run else root / ".tailorcut" / "run.json"
    if not path.exists():
        print(f"no run found at {path}: run `tailorcut run {args.path}` first", file=sys.stderr)
        return 2
    report = json.loads(path.read_text(encoding="utf-8"))
    print_summary(report, Console())
    html = write_html(report, path.parent / "report")
    Console().print(f"HTML report: {html}")
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    from tailorcut.web import serve

    serve(args.host, args.port)
    return 0


def cmd_mcp(args: argparse.Namespace) -> int:
    from tailorcut import mcp_server

    if args.rules:
        os.environ["TAILORCUT_RULES"] = str(Path(args.rules).resolve())
    mcp_server.main()
    return 0


def main(argv: list[str] | None = None) -> int:
    use_packaged_rules()
    raw = argparse.RawDescriptionHelpFormatter
    parser = argparse.ArgumentParser(prog="tailorcut", description=__doc__, formatter_class=raw)
    parser.add_argument("--rules", help="path to rules.yaml (default: ./rules.yaml, then the bundled one)")
    sub = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    scan = sub.add_parser(
        "scan", help="find LLM call sites and classify them (offline, no keys)", formatter_class=raw,
        description="Parse every .py file under PATH (nothing is imported or run), find LLM calls and classify\n"
                    "each one: label, yes_no, extract, rank, embed or generate. Prints a table with the specialist\n"
                    "model each could move to and writes JSON to <path>/.tailorcut/scan.json.")
    scan.add_argument("path", help="a project directory or a single .py file")
    scan.add_argument("--out", help="where to write the JSON report (default: <path>/.tailorcut/scan.json)")
    scan.set_defaults(func=cmd_scan)

    run = sub.add_parser(
        "run", help="convert, gate and package a PR for every call site that passes (needs SIE_API_KEY)",
        formatter_class=raw,
        description="For every convertible call site: build sample inputs, run the original function on them,\n"
                    "convert the call to a specialist model on SIE, and gate it on held-out samples. Sites that\n"
                    "pass get a PR bundle under <workdir>/prs/. Spends SIE credits; stops below the budget floor.")
    run.add_argument("path", help="the project directory")
    run.add_argument("--samples", type=int, help="samples per call site (default: rules.yaml gate.samples_per_site)")
    run.add_argument("--mode", choices=["full", "naive", "escalation_only"], default="full",
                     help="full (default); naive and escalation_only are evaluation baselines")
    run.add_argument("--site", help="only call sites whose id contains this text")
    run.add_argument("--apply", action="store_true", help="also write the migrated files into the working tree")
    run.add_argument("--open-prs", action="store_true", help="push a branch and open a pull request per site (git + gh)")
    run.add_argument("--no-memory", action="store_true", help="do not read or write conversion memory")
    run.add_argument("--memory", help="memory file (default: ~/.tailorcut/memory.jsonl)")
    run.add_argument("--workdir", help="where samples, caches and PR bundles go (default: <path>/.tailorcut)")
    run.add_argument("--concurrency", type=int, default=8)
    run.add_argument("--out", help="run report path (default: <workdir>/run-<mode>.json)")
    run.set_defaults(func=cmd_run)

    rep = sub.add_parser("report", help="summarise the last run (terminal table + static HTML)",
                         description="Print the last run's results and write an HTML report next to it.")
    rep.add_argument("path", help="the project directory that was run")
    rep.add_argument("--run", help="a run JSON file (default: <path>/.tailorcut/run.json)")
    rep.set_defaults(func=cmd_report)

    bal = sub.add_parser(
        "balance", help="show the SIE credit balance, this key's spend and the budget floor (needs SIE_API_KEY)",
        description="Print the SIE balance in dollars and credits, what this key has spent, and the rules.yaml\n"
                    "budget floor. Exits 3 when the balance is below the floor (runs would stop), 2 on error.")
    bal.add_argument("--json", action="store_true", help="print one JSON object instead of three lines")
    bal.set_defaults(func=cmd_balance)

    srv = sub.add_parser("serve", help="serve the web page that scans a public GitHub repo by URL",
                         description="Serve the web page: paste a public GitHub URL, the repo is cloned and parsed "
                                     "(never run).")
    srv.add_argument("--host", default="127.0.0.1")
    srv.add_argument("--port", type=int, default=8000)
    srv.set_defaults(func=cmd_serve)

    from tailorcut import ci

    ci.add_parser(sub)

    mcp = sub.add_parser(
        "mcp", help="run the MCP server on stdio (for Claude Code / Cursor)", formatter_class=raw,
        description="MCP server on stdio. Tools: scan_repo, explain_site, preview_rewrite (offline, free) and\n"
                    "run_gate (needs SIE_API_KEY in the environment; costs SIE credits).\n\n"
                    "  claude mcp add tailorcut -- uvx --from git+https://github.com/himxsh/tailorcut tailorcut mcp")
    mcp.set_defaults(func=cmd_mcp)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
