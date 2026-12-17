"""Summaries of a run: a terminal table and a static HTML scoreboard."""

from __future__ import annotations

import html
import json
import time
from pathlib import Path

from rich.console import Console
from rich.table import Table

from tailorcut import shadow

CREDIT_USD = 0.00001


def _pct(x) -> str:
    return "–" if x is None else f"{x:.0%}" if x in (0, 1) else f"{x:.1%}"


def rows(report: dict) -> list[dict]:
    out = []
    for r in report["sites"]:
        held = shadow.deciding_gate(r)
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
            "replayed": float(r.get("replayed_credits") or 0.0),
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
        "replayed_credits": sum(r["replayed"] for r in rs),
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
    if t["replayed_credits"]:
        line += (f" Another {t['replayed_credits']:,.0f} credits of repeated specialist requests were replayed "
                 "from the gate cache, not billed.")
    if report.get("stopped"):
        line += f" STOPPED: {report['stopped']}"
    console.print(line)


JOBS = {
    "label": "Sorts into categories",
    "yes_no": "Answers yes or no",
    "extract": "Pulls out details",
    "rank": "Picks the best matches",
    "embed": "Builds search vectors",
    "generate": "Writes free text",
}
VERDICT = {"migrated": ("Switched", "ok"), "rejected": ("Refused", "no"), "skipped": ("Left alone", "off")}
MAX_ACCURACY_DROP = 0.02

CSS = """
*{box-sizing:border-box}
body{font:17px/1.5 -apple-system,system-ui,"Segoe UI",sans-serif;margin:0;background:#F6F4EF;color:#15171A}
main{max-width:860px;margin:0 auto;padding:56px 24px 80px}
.eyebrow{font-size:13px;font-weight:700;letter-spacing:.12em;text-transform:uppercase;color:#C2311A;margin:0}
h1{font-size:40px;line-height:1.1;margin:8px 0 6px;letter-spacing:-.02em}
.sub{color:#6B6F76;margin:0 0 32px}
.summary{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin-bottom:40px}
.stat{border-radius:14px;padding:18px 22px;background:#fff}
.stat .n{font-size:44px;font-weight:800;line-height:1}
.stat .l{color:#4A4E55;margin-top:4px}
.stat.ok .n{color:#0F7A4B}.stat.no .n{color:#C2311A}.stat.off .n{color:#A0A3A8}
.feature{background:#fff;border-radius:14px;padding:20px 24px;margin-bottom:12px;border-left:6px solid #D5D2CA}
.feature.ok{border-left-color:#0F7A4B}.feature.no{border-left-color:#C2311A}
.feature.off{background:transparent;padding:10px 24px}
.top{display:flex;justify-content:space-between;align-items:center;gap:16px}
.job{font-size:20px;font-weight:700;margin:0}
.off .job{font-size:17px;font-weight:600;color:#4A4E55}
.pill{font-size:14px;font-weight:700;padding:5px 14px;border-radius:999px;white-space:nowrap}
.pill.ok{background:#E3F2EA;color:#0F7A4B}.pill.no{background:#FBE4DF;color:#B42E17}.pill.off{background:#ECE9E1;color:#6B6F76}
.why{margin:6px 0 0;color:#4A4E55}
.off .why{font-size:15px;margin:0}
.nums{display:flex;gap:40px;margin-top:14px}
.num b{display:block;font-size:26px;line-height:1.1}
.num span{font-size:14px;color:#6B6F76}
.ok .num b{color:#0F7A4B}.no .num.acc b{color:#C2311A}.no .num.cost b{color:#A0A3A8}
details{margin-top:12px;font-size:14px}summary{cursor:pointer;color:#6B6F76}
table{border-collapse:collapse;width:100%;margin-top:8px}th,td{border-bottom:1px solid #ECE9E1;padding:6px 8px;text-align:left;vertical-align:top}
th{font-size:12px;text-transform:uppercase;letter-spacing:.06em;color:#6B6F76}
td.right{color:#0F7A4B;font-weight:600}td.wrong{color:#B42E17;font-weight:600}
h3{font-size:14px;text-transform:uppercase;letter-spacing:.08em;color:#6B6F76;margin:32px 0 8px}
"""


def _p(x) -> str:
    return "–" if x is None else f"{x:.0%}" if abs(x * 100 - round(x * 100)) < 0.05 else f"{x:.1%}"


def _why(r: dict, raw: dict) -> str:
    """One short plain sentence: the single most important reason."""
    g = shadow.deciding_gate(raw)
    if r["status"] == "skipped":
        if r["kind"] == "embed":
            return "Switching would mean rebuilding all stored search data."
        if r["kind"] == "generate":
            return "Free writing needs a big model."
        return r["reason"][:1].upper() + r["reason"][1:]
    if not g:
        return r["reason"][:1].upper() + r["reason"][1:]
    if r["status"] == "migrated":
        if (raw.get("spec") or {}).get("min_confidence") is not None:
            share = (raw.get("cascade") or {}).get("held_out_share") or 0
            return f"Handles the {share:.0%} of cases it is sure about; the big model still does the rest."
        return "Just as good on examples it had never seen."
    if g.get("errors"):
        return f"The cheaper version crashed on {g['errors']} of {g['n']} examples."
    if r["acc_before"] is not None and r["acc_after"] is not None and r["acc_before"] - r["acc_after"] > MAX_ACCURACY_DROP:
        return "It got fewer answers right than the big model."
    adj = r["adjusted"] if r["adjusted"] is not None else r["agreement"]
    if adj is not None and g.get("threshold") is not None and adj < g["threshold"]:
        return f"It matched the big model only {_p(adj)} of the time; it needs {_p(g['threshold'])}."
    return r["reason"][:1].upper() + r["reason"][1:]


DATASETS = {"ucirvine/sms_spam": "real SMS messages"}


def _app_name(root: str) -> str:
    """helpdesk_app and its copy helpdesk_app_dataset are the same app: show both as "Helpdesk app"."""
    name = Path(root).name
    for suffix in ("_dataset", "-dataset"):
        if name.endswith(suffix):
            name = name[: -len(suffix)]
    name = name.replace("_", " ").replace("-", " ").strip()
    return name[:1].upper() + name[1:]


def _source(report: dict, workdir: Path) -> str:
    """What the features were tested on, in a few words."""
    srcs = {(s.get("samples") or {}).get("source") for s in report["sites"]} - {None}
    if not srcs:
        return ""
    if srcs != {"provided"}:
        return "generated examples"
    for f in sorted((workdir / "samples").glob("*.jsonl")):
        line = f.read_text(encoding="utf-8").split("\n", 1)[0]
        try:
            name = json.loads(line).get("source")
        except ValueError:
            name = None
        if name:
            return DATASETS.get(name, f"real data ({name})")
    return "real labelled data"


def write_html(report: dict, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    t = totals(report)
    e = html.escape
    src = _source(report, out_dir.parent)
    app = _app_name(report["root"])
    title = f"{app} · {src}" if src else app
    sub = ("Each AI feature was tested on examples it never saw while being built. "
           "It is only switched if the cheaper model is just as good.")
    saving = f" · {t['saving_on_migrated']:.0%} cheaper" if t["saving_on_migrated"] is not None else ""
    body = ["<main>",
            "<p class=eyebrow>Tailorcut report</p>",
            f"<h1>{e(title)}</h1>",
            f"<p class=sub>{e(sub)}</p>",
            "<div class=summary>",
            f"<div class='stat ok'><div class=n>{t['migrated']}</div><div class=l>switched{saving}</div></div>",
            f"<div class='stat no'><div class=n>{t['rejected']}</div><div class=l>refused, to protect quality</div></div>",
            f"<div class='stat off'><div class=n>{t['skipped']}</div><div class=l>left alone</div></div>",
            "</div>"]
    order = {"migrated": 0, "rejected": 1, "skipped": 2}
    pairs = sorted(zip(rows(report), report["sites"]), key=lambda p: order.get(p[0]["status"], 3))
    shown_heading = False
    for r, raw in pairs:
        word, cls = VERDICT.get(r["status"], (r["status"], "off"))
        g = shadow.deciding_gate(raw)
        if r["status"] == "skipped" and not shown_heading:
            body.append("<h3>Left alone on purpose</h3>")
            shown_heading = True
        parts = [f"<div class='feature {cls}'><div class=top><p class=job>{e(JOBS.get(r['kind'], r['kind']))}</p>"]
        if r["status"] != "skipped":
            parts.append(f"<span class='pill {cls}'>{word}</span>")
        parts.append(f"</div><p class=why>{e(_why(r, raw))}</p>")
        if g:
            nums = []
            if r["acc_before"] is not None and r["acc_after"] is not None:
                nums.append(f"<div class='num acc'><b>{_p(r['acc_before'])} → {_p(r['acc_after'])}</b>"
                            "<span>right answers, big → cheaper</span></div>")
            if r["saving"] is not None:
                label = "cheaper per call" if r["status"] == "migrated" else "cheaper, if it had passed"
                nums.append(f"<div class='num cost'><b>{r['saving']:.0%}</b><span>{label}</span></div>")
            if nums:
                parts.append(f"<div class=nums>{''.join(nums)}</div>")
            fails = g.get("failures") or []
            if fails:
                rows_html = "".join(
                    "<tr><td>{}</td><td>{}</td><td class={}>{}</td><td>{}</td></tr>".format(
                        e(" / ".join(map(str, f["args"].values()))[:120]),
                        e(json.dumps(f["before"])[:50]),
                        "right" if f.get("after") == f.get("gold") else "wrong",
                        e(json.dumps(f["after"])[:50]) if not f.get("error") else "crashed",
                        e(json.dumps(f["gold"])[:50]))
                    for f in fails[:8])
                parts.append(f"<details><summary>Details</summary><p>{e(r['function'])}() in "
                             f"<code>{e(r['site'])}</code> · {e(r['reason'])}</p>"
                             "<table><tr><th>Example</th><th>Big model</th><th>Cheaper</th><th>Right answer</th></tr>"
                             f"{rows_html}</table></details>")
        parts.append("</div>")
        body.append("".join(parts))
    when = time.strftime("%d %b %Y, %H:%M", time.localtime(report.get("time") or time.time()))
    body.append(f"<p class=sub style='margin-top:32px;font-size:14px'>Run on {when} · cost "
                f"${t['run_credits'] * CREDIT_USD:.2f}</p></main>")
    page = (f"<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'>"
            f"<title>Tailorcut report: {e(title)}</title><style>{CSS}</style>{''.join(body)}")
    path = out_dir / "index.html"
    path.write_text(page, encoding="utf-8")
    return path
