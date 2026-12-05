"""tailorcut scan <path>: list a codebase's LLM call sites and what each could move to."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from rich.console import Console
from rich.table import Table

from tailorcut.classify import classify
from tailorcut.config import load_rules
from tailorcut.scan import scan_path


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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tailorcut", description=__doc__)
    parser.add_argument("--rules", help="path to rules.yaml (default: ./rules.yaml, then the repo's)")
    sub = parser.add_subparsers(dest="command", required=True)
    scan = sub.add_parser("scan", help="find LLM call sites and classify them")
    scan.add_argument("path", help="a project directory or a single .py file")
    scan.add_argument("--out", help="where to write the JSON report (default: <path>/.tailorcut/scan.json)")
    scan.set_defaults(func=cmd_scan)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
