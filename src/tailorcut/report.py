"""Summaries of a run: a terminal table and a static HTML scoreboard."""

from __future__ import annotations

import html
import json
from pathlib import Path

from rich.console import Console
from rich.table import Table

CREDIT_USD = 0.00001


def _pct(x) -> str:
    return "–" if x is None else f"{x:.0%}" if x in (0, 1) else f"{x:.1%}"


def rows(report: dict) -> list[dict]:
    out = []
    for r in report["sites"]:
        held = r.get("held_out_gate") or {}
        cost = held.get("cost") or {}
        out.append({
            "site": f"{r['site']['file']}:{r['site']['line']}",
            "function": r["site"]["function"] or "<module>",
            "kind": r["classification"]["kind"],
            "model": (r.get("spec") or {}).get("model") or r["classification"].get("target_model") or "",
            "status": r["status"],
            "reason": r["reason"],
            "n": held.get("n"),
            "agreement": held.get("agreement"),
            "adjusted": held.get("adjusted_agreement"),
            "acc_before": held.get("before_accuracy"),
            "acc_after": held.get("after_accuracy"),
            "credits_before": cost.get("before_credits_per_call"),
            "credits_after": cost.get("after_credits_per_call"),
            "saving": cost.get("saving"),
            "ms_before": cost.get("before_ms"),
            "ms_after": cost.get("after_ms"),
            "attempts": len(r.get("attempts") or []),
            "spent": sum((r.get("credits") or {}).values()),
            "bundle": (r.get("files") or {}).get("bundle"),
        })
    return out


def totals(report: dict) -> dict:
    rs = rows(report)
    migrated = [r for r in rs if r["status"] == "migrated"]
    before = sum(r["credits_before"] or 0 for r in migrated)
    after = sum(r["credits_after"] or 0 for r in migrated)
    gated = [r for r in rs if r["n"]]
    return {
        "sites": len(rs), "migrated": len(migrated),
        "rejected": sum(r["status"] == "rejected" for r in rs), "skipped": sum(r["status"] == "skipped" for r in rs),
        "saving_on_migrated": (1 - after / before) if before else None,
        "attempts_per_gated_site": (sum(r["attempts"] for r in gated) / len(gated)) if gated else None,
        "run_credits": sum(r["spent"] for r in rs),
    }


def print_summary(report: dict, console: Console) -> None:
    table = Table(title=f"Tailorcut run on {report['root']} ({report.get('mode', 'full')})", show_lines=True)
    for col in ("Call site", "Kind → model", "Result", "Held-out agreement", "Accuracy before → after",
                "Credits/call before → after"):
        table.add_column(col, overflow="fold")
    colours = {"migrated": "green", "rejected": "yellow", "skipped": "dim"}
    for r in rows(report):
        agree = "–" if r["agreement"] is None else _pct(r["agreement"]) + (
            f" ({_pct(r['adjusted'])} forgiving)" if r["adjusted"] is not None else "") + f"\nn={r['n']}"
        acc = "–" if r["acc_before"] is None else f"{_pct(r['acc_before'])} → {_pct(r['acc_after'])}"
        cred = "–" if r["credits_before"] is None else (
            f"{r['credits_before']:.1f} → {r['credits_after']:.1f}" + (f"\n{r['saving']:.0%} less" if r["saving"] is not None else ""))
        c = colours[r["status"]]
        table.add_row(f"{r['site']}\n{r['function']}()", f"{r['kind']}\n{r['model'].split('/')[-1]}",
                      f"[{c}]{r['status']}[/{c}]\n{r['reason'][:160]}", agree, acc, cred)
    console.print(table)
    t = totals(report)
    line = f"{t['migrated']} migrated, {t['rejected']} rejected by the gate, {t['skipped']} left alone."
    if t["saving_on_migrated"] is not None:
        line += f" Migrated calls use {t['saving_on_migrated']:.0%} fewer credits."
    line += f" This run spent {t['run_credits']:,.0f} credits (${t['run_credits'] * CREDIT_USD:.2f})."
    if report.get("stopped"):
        line += f" STOPPED: {report['stopped']}"
    console.print(line)


CSS = """
body{font:15px/1.5 -apple-system,system-ui,sans-serif;margin:2rem auto;max-width:1100px;padding:0 1rem;color:#1d1d1f}
h1{font-size:1.6rem;margin-bottom:.2rem}.sub{color:#666;margin-top:0}
.cards{display:grid;grid-template-columns:repeat(4,1fr);gap:.8rem;margin:1.2rem 0}
.card{border:1px solid #e3e3e3;border-radius:10px;padding:.8rem 1rem}.card b{font-size:1.6rem;display:block}
table{border-collapse:collapse;width:100%;font-size:14px}th,td{border-bottom:1px solid #eee;padding:.5rem;text-align:left;vertical-align:top}
th{background:#fafafa}.migrated{color:#0a7d32;font-weight:600}.rejected{color:#a15c00;font-weight:600}.skipped{color:#888}
code{font-size:13px}details{margin:.4rem 0}pre{background:#f7f7f7;padding:.8rem;overflow:auto;font-size:12px}
"""


def write_html(report: dict, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    t = totals(report)
    e = html.escape
    body = [f"<h1>Tailorcut: {e(Path(report['root']).name)}</h1>",
            f"<p class=sub>mode {e(report.get('mode', 'full'))} · {report.get('samples_per_site')} samples per site · "
            f"run cost {t['run_credits']:,.0f} credits (${t['run_credits'] * CREDIT_USD:.2f})</p>",
            "<div class=cards>",
            f"<div class=card><b>{t['sites']}</b>LLM call sites</div>",
            f"<div class=card><b>{t['migrated']}</b>migrated to SIE specialists</div>",
            f"<div class=card><b>{t['rejected']}</b>rejected by the gate</div>",
            f"<div class=card><b>{_pct(t['saving_on_migrated'])}</b>fewer credits on migrated calls</div>",
            "</div>",
            "<table><tr><th>Call site</th><th>Kind → model</th><th>Result</th><th>Held-out agreement</th>"
            "<th>Accuracy before → after</th><th>Credits/call</th><th>Latency (median)</th></tr>"]
    for r, raw in zip(rows(report), report["sites"]):
        agree = "–" if r["agreement"] is None else f"{_pct(r['agreement'])}" + (
            f"<br><small>{_pct(r['adjusted'])} counting known-right</small>" if r["adjusted"] is not None else "") + \
            f"<br><small>n={r['n']}</small>"
        acc = "–" if r["acc_before"] is None else f"{_pct(r['acc_before'])} → {_pct(r['acc_after'])}"
        cred = "–" if r["credits_before"] is None else f"{r['credits_before']:.1f} → {r['credits_after']:.1f}" + (
            f"<br><small>{r['saving']:.0%} less</small>" if r["saving"] is not None else "")
        lat = "–" if r["ms_before"] is None else f"{r['ms_before']:.0f} → {r['ms_after']:.0f} ms"
        detail = ""
        if raw.get("spec"):
            detail = f"<details><summary>conversion</summary><pre>{e(json.dumps(raw['spec'], indent=1))}</pre></details>"
        fails = (raw.get("held_out_gate") or {}).get("failures") or []
        if fails:
            items = "".join(f"<li>{e(' / '.join(map(str, f['args'].values()))[:160])} → before <code>{e(json.dumps(f['before']))[:80]}</code>, "
                            f"after <code>{e(json.dumps(f['after']))[:80]}</code>, known <code>{e(json.dumps(f['gold']))[:80]}</code></li>"
                            for f in fails[:6])
            detail += f"<details><summary>disagreements</summary><ul>{items}</ul></details>"
        body.append(f"<tr><td><code>{e(r['site'])}</code><br>{e(r['function'])}()</td>"
                    f"<td>{e(r['kind'])}<br><small>{e(r['model'])}</small></td>"
                    f"<td><span class={r['status']}>{r['status']}</span><br><small>{e(r['reason'])}</small>{detail}</td>"
                    f"<td>{agree}</td><td>{acc}</td><td>{cred}</td><td>{lat}</td></tr>")
    body.append("</table>")
    page = f"<!doctype html><meta charset=utf-8><title>Tailorcut report</title><style>{CSS}</style>{''.join(body)}"
    path = out_dir / "index.html"
    path.write_text(page, encoding="utf-8")
    return path
