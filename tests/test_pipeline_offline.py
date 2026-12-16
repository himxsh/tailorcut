"""Offline tests for the rewrite, gate, conversion checks, PR files and memory. No SIE calls."""

import ast
import json
import subprocess
import sys
from pathlib import Path

import pytest

from tailorcut import convert, pr, rewrite, shadow
from tailorcut.classify import classify
from tailorcut.config import load_rules
from tailorcut.memory import Memory
from tailorcut.scan import scan_path

ROOT = Path(__file__).resolve().parents[1]
HELPDESK = ROOT / "demo_apps" / "helpdesk_app"
RULES = load_rules()


@pytest.fixture(scope="module")
def sites():
    found, _ = scan_path(HELPDESK, RULES["call_patterns"])
    return {s.function: s for s in found}


def source(site):
    return (HELPDESK / site.file).read_text()


# ---------------------------------------------------------------- rewrite


def test_rewrite_replaces_only_the_call_and_imports_the_helper(sites):
    site = sites["triage_ticket"]
    spec = {"kind": "label", "model": "fastino/GLiNER2.5-Decide", "text": "body", "instructions": "Which team?",
            "options": {"billing": "money", "bug": "broken"}, "reply_as": {"billing": "billing", "bug": "bug"}}
    old = source(site)
    new = rewrite.apply(old, site, spec)
    ast.parse(new)
    assert "from _tailorcut import sie_client" in new
    assert "chat.completions.create" not in new
    # everything after the call is untouched
    assert old[old.index("    label = resp"):] == new[new.index("    label = resp"):]


def test_rewrite_yes_no_keeps_reply_mapping_and_threshold(sites):
    site = sites["is_spam"]
    spec = {"kind": "yes_no", "model": "fastino/GLiNER2.5-Decide", "text": "message", "instructions": "Spam?",
            "options": {"spam": "ads", "not_spam": "real"}, "reply_as": {"spam": "yes", "not_spam": "no"},
            "positive": "spam", "threshold": 0.35}
    new = rewrite.apply(source(site), site, spec)
    assert "reply_as=" in new and "threshold=0.35" in new and "positive='spam'" in new


def test_rewrite_rank_and_extract(sites):
    rank = rewrite.apply(source(sites["rank_faqs"]), sites["rank_faqs"],
                         {"kind": "rank", "model": "Qwen/Qwen3-Reranker-4B", "query": "question",
                          "candidates": "faqs", "k": "k"})
    assert "sie_client.rank(" in rank and "k=k" in rank
    ext = rewrite.apply(source(sites["extract_order_details"]), sites["extract_order_details"],
                        {"kind": "extract", "model": "fastino/gliner2-large-v1", "text": "body",
                         "fields": {"order_id": "id"}, "formats": {"order_id": "as_written"}})
    assert "sie_client.extract(" in ext and "formats=" not in ext


def test_expression_checks(sites):
    site = sites["rank_faqs"]
    scope = rewrite.names_in_scope(source(site), site)
    assert rewrite.check_expression("question", scope) is None
    assert rewrite.check_expression("faqs.items()", scope) is None
    assert rewrite.check_expression("listing", scope) is None  # a local assigned before the call
    assert "nope" in rewrite.check_expression("nope + question", scope)
    assert rewrite.check_expression("question +", scope).startswith("not a Python")


def test_module_name_and_import_root():
    assert rewrite.module_name(HELPDESK, "helpdesk/triage.py") == "helpdesk.triage"
    assert rewrite.import_root(HELPDESK, "helpdesk/triage.py") == HELPDESK.resolve()


# ---------------------------------------------------------------- conversion checks


def test_normalize_rejects_yes_no_option_names_and_out_of_scope_names(sites):
    site = sites["is_spam"]
    cls = classify(site, RULES)
    raw = {"text_expr": "msg", "instructions": "Spam?", "positive_option": "yes",
           "options": [{"name": "yes", "description": "spam", "reply": "yes"},
                       {"name": "no", "description": "fine", "reply": "no"}]}
    _, problems = convert.normalize(raw, source(site), site, cls, RULES)
    assert any("banned" in p for p in problems)
    assert any("msg" in p for p in problems)


def test_normalize_flags_decide_token_budget(sites):
    site = sites["triage_ticket"]
    cls = classify(site, RULES)
    raw = {"text_expr": "body", "instructions": "x " * 200,
           "options": [{"name": l, "description": "word " * 60, "reply": l} for l in cls.labels]}
    _, problems = convert.normalize(raw, source(site), site, cls, RULES)
    assert any("256" in p for p in problems)


def test_naive_spec_for_each_kind(sites):
    for name, kind in [("triage_ticket", "label"), ("is_spam", "yes_no"), ("extract_order_details", "extract"),
                       ("rank_faqs", "rank")]:
        site = sites[name]
        spec = convert.naive_spec(source(site), site, classify(site, RULES), RULES)
        assert spec["kind"] == kind
        ast.parse(rewrite.apply(source(site), site, spec))
    assert convert.naive_spec(source(sites["rank_faqs"]), sites["rank_faqs"],
                              classify(sites["rank_faqs"], RULES), RULES)["candidates"] == "faqs"


# ---------------------------------------------------------------- gate


def _res(out, credits=1.0, raw=None):
    return {"output": out, "error": None, "credits": credits, "calls": 1, "ms": 10.0, "raw": raw}


def test_gate_label_forgives_specialist_when_it_is_right():
    samples = [{"id": str(i), "args": {"t": str(i)}, "gold": "a"} for i in range(10)]
    before = {str(i): _res("b" if i == 0 else "a", 10) for i in range(10)}  # the before model is wrong once
    after = {str(i): _res("a", 2) for i in range(10)}
    no_bound = {**RULES, "gate": {**RULES["gate"], "confidence_z": 0}}  # 10 rows: too few for the bound
    g = shadow.gate("label", samples, before, after, no_bound)
    assert g.agreement == 0.9 and g.adjusted_agreement == 1.0 and g.passed
    assert g.before_accuracy == 0.9 and g.after_accuracy == 1.0
    assert g.cost["saving"] == pytest.approx(0.8)


def test_gate_needs_enough_rows_to_be_sure():
    # 100% on 10 rows could be a ~86% system: rejected. 98% on 200 rows is safely over the bar: passed.
    def run(n, wrong):
        samples = [{"id": str(i), "args": {}, "gold": None} for i in range(n)]
        before = {str(i): _res("a") for i in range(n)}
        after = {str(i): _res("b" if i < wrong else "a") for i in range(n)}
        return shadow.gate("label", samples, before, after, RULES)
    small, big = run(10, 0), run(200, 4)
    assert not small.passed and "too few to be sure" in " ".join(small.reasons)
    assert big.passed
    assert shadow.wilson_lower(0.96, 80, 0) == 0.96
    assert 0.90 < shadow.wilson_lower(0.96, 80, 1.28) < 0.94


def _cascade_rows():
    """40 rows: the specialist is sure (0.95) and right on 30, unsure (0.55) and wrong on 10."""
    samples, before, after = [], {}, {}
    for i in range(40):
        sure = i < 30
        samples.append({"id": str(i), "args": {}, "gold": "a"})
        before[str(i)] = _res("a", 10)
        after[str(i)] = _res("a" if sure else "b", 2, raw={"choice": "a" if sure else "b",
                                                           "probabilities": {"a": 0.95, "b": 0.05} if sure
                                                           else {"a": 0.45, "b": 0.55}})
    return samples, before, after


def test_cascade_cutoff_sends_unsure_rows_to_the_llm():
    samples, before, after = _cascade_rows()
    spec = {"kind": "label", "options": {"a": "", "b": ""}}
    assert shadow.gate("label", samples, before, after, RULES).passed is False  # the full swap fails
    pick = shadow.pick_cutoff("label", spec, samples, before, after, RULES)
    assert pick == {"cutoff": 0.95, "share": 0.75, "score": pick["score"]}
    mixed, share = shadow.with_cascade(spec, samples, before, after, pick["cutoff"])
    assert share == 0.75 and mixed["35"]["output"] == "a" and mixed["35"]["fallback"]
    assert mixed["35"]["credits"] == 12  # the specialist call was paid, then the LLM call
    assert shadow.gate("label", samples, before, mixed, {**RULES, "gate": {**RULES["gate"], "confidence_z": 0}}).passed


def test_cascade_confidence_follows_the_tuned_threshold():
    spec = {"positive": "spam", "threshold": 0.3}
    assert shadow.confidence_of({"probabilities": {"spam": 0.35, "ham": 0.65}}, spec) == 0.35  # spam chosen, barely
    assert shadow.confidence_of({"probabilities": {"spam": 0.10, "ham": 0.90}}, spec) == 0.90
    assert shadow.confidence_of({"probabilities": {"x": 0.7, "y": 0.3}}, {}) == 0.7
    assert shadow.confidence_of(["c1", "c2"], {}) is None  # a ranking has no probabilities


def test_cascade_needs_a_worthwhile_share():
    samples, before, after = _cascade_rows()
    spec = {"kind": "label", "options": {"a": "", "b": ""}}
    rules = {**RULES, "cascade": {**RULES["cascade"], "min_share": 0.8}}
    assert shadow.pick_cutoff("label", spec, samples, before, after, rules) is None
    assert shadow.pick_cutoff("extract", spec, samples, before, after, RULES) is None


def test_gate_fails_on_errors_and_accuracy_drop():
    samples = [{"id": str(i), "args": {}, "gold": True} for i in range(10)]
    before = {str(i): _res(True) for i in range(10)}
    after = {str(i): _res(i > 2) for i in range(10)}
    after["9"] = {**after["9"], "error": "boom", "output": None}
    g = shadow.gate("yes_no", samples, before, after, RULES)
    assert not g.passed
    assert any("raised" in r for r in g.reasons) and any("accuracy" in r for r in g.reasons)


def test_gate_extract_normalises_dates_and_money():
    samples = [{"id": "1", "args": {}, "gold": None}]
    before = {"1": _res({"d": "30 Nov 2026", "a": "$1,200.00", "p": "Desk Lamp"})}
    after = {"1": _res({"d": "2026-11-30", "a": "1200", "p": "desk lamp"})}
    assert shadow.gate("extract", samples, before, after, RULES).agreement == 1.0


def test_tune_threshold_moves_the_cut():
    # p(spam) is high only for true spam above 0.7; at 0.5 two hams would be called spam.
    probs = {"1": 0.9, "2": 0.8, "3": 0.6, "4": 0.55, "5": 0.1, "6": 0.2}
    truth = {"1": True, "2": True, "3": False, "4": False, "5": False, "6": False}
    samples = [{"id": k, "args": {}, "gold": v} for k, v in truth.items()]
    before = {k: _res(v) for k, v in truth.items()}
    after = {k: _res(p >= 0.5, raw={"choice": "spam" if p >= 0.5 else "ham", "probabilities": {"spam": p, "ham": 1 - p}})
             for k, p in probs.items()}
    spec = {"kind": "yes_no", "options": {"spam": "", "ham": ""}, "positive": "spam"}
    t, score = shadow.tune_threshold(spec, samples, before, after, RULES)
    assert 0.6 < t <= 0.8 and score == 1.0


def test_split_is_deterministic_and_disjoint():
    samples = [{"id": str(i)} for i in range(100)]
    a = shadow.split(samples, 7)
    assert a == shadow.split(samples, 7)
    assert not {s["id"] for s in a[0]} & {s["id"] for s in a[1]} and 30 < len(a[0]) < 70


# ---------------------------------------------------------------- runner + helper in a subprocess


def test_runner_runs_rewritten_function_with_fake_sie(tmp_path, sites):
    """The rewritten triage function, run by the real runner, with sie_sdk replaced by a fake."""
    site = sites["triage_ticket"]
    ws = shadow.Workspace(HELPDESK, site, tmp_path / "cache.sqlite")
    try:
        fake = ws.root / "sie_sdk"
        fake.mkdir()
        (fake / "__init__.py").write_text(
            "class SIEClient:\n"
            "    def __init__(self, **kw): pass\n"
            "    def extract(self, model, items, output_schema=None, **kw):\n"
            "        t = items[0].text.lower()\n"
            "        c = 'billing' if 'charge' in t else 'bug'\n"
            "        return [{'data': {'answer': {'choice': c, 'probabilities': {c: 0.9}}}, 'request': {'credits_debited': 2}}]\n")
        (fake / "types.py").write_text("class Item:\n    def __init__(self, text=None, id=None): self.text, self.id = text, id\n")
        spec = {"kind": "label", "model": "fastino/GLiNER2.5-Decide", "text": "body", "instructions": "?",
                "options": {"billing": "money", "bug": "broken"}, "reply_as": {"billing": "billing", "bug": "bug"}}
        samples = [{"id": "1", "args": {"body": "double charge"}}, {"id": "2", "args": {"body": "app crashes"}}]
        import os
        os.environ.setdefault("SIE_API_KEY", "test")
        out = ws.run(spec, samples, concurrency=2)
    finally:
        ws.close()
    assert out["1"]["output"] == "billing" and out["2"]["output"] == "bug"
    assert out["1"]["credits"] == 2 and out["1"]["raw"]["choice"] == "billing"


def test_rewrite_cascade_keeps_the_original_call_as_fallback(sites):
    site = sites["triage_ticket"]
    spec = {"kind": "label", "model": "fastino/GLiNER2.5-Decide", "text": "body", "instructions": "Which team?",
            "options": {"billing": "money", "bug": "broken"}, "reply_as": {"billing": "billing", "bug": "bug"},
            "min_confidence": 0.8}
    new = rewrite.apply(source(site), site, spec)
    ast.parse(new)
    assert "min_confidence=0.8" in new and "fallback=lambda: llm.openai_client().chat.completions.create(" in new
    assert new.count("chat.completions.create(") == 1  # only inside the fallback


def test_rewrite_awaited_call_uses_the_async_helper(tmp_path):
    from tailorcut.scan import scan_source
    src = ("async def route(client, text):\n"
           "    resp = await client.chat.completions.create(model='m', messages=[{'role': 'user', 'content': text}])\n"
           "    return resp.choices[0].message.content.strip().lower() in ('billing', 'bug')\n")
    site = scan_source(src, "a.py", RULES["call_patterns"])[0]
    spec = {"kind": "label", "model": "m", "text": "text", "instructions": "?", "options": {"billing": "", "bug": ""},
            "reply_as": {"billing": "billing", "bug": "bug"}, "min_confidence": 0.7}
    new = rewrite.apply(src, site, spec)
    assert "await sie_client.alabel(" in new and "fallback=lambda: client.chat.completions.create(" in new


FAKE_SIE = (
    "class SIEClient:\n"
    "    def __init__(self, **kw): pass\n"
    "    def extract(self, model, items, output_schema=None, **kw):\n"
    "        t = items[0].text.lower()\n"
    "        c = 'billing' if 'charge' in t else 'bug'\n"
    "        p = 0.6 if 'maybe' in t else 0.95\n"
    "        return [{'data': {'answer': {'choice': c, 'probabilities': {c: p, 'other': 1 - p}}},"
    " 'request': {'credits_debited': 2}}]\n")
FAKE_LLM = (
    "from types import SimpleNamespace as N\n"
    "MODEL = 'fake'\n"
    "class _C:\n"
    "    def create(self, **kw):\n"
    "        msg = N(content='account')\n"
    "        return N(choices=[N(message=msg)], usage=None)\n"
    "def openai_client():\n"
    "    return N(chat=N(completions=_C()))\n")


def _fake_workspace(ws):
    fake = ws.root / "sie_sdk"
    fake.mkdir()
    (fake / "__init__.py").write_text(FAKE_SIE)
    (fake / "types.py").write_text("class Item:\n    def __init__(self, text=None, id=None): self.text, self.id = text, id\n")
    (ws.copy / "helpdesk" / "llm.py").write_text(FAKE_LLM)


def test_runner_runs_the_cascade_end_to_end(tmp_path, sites):
    """Rewritten triage function with a cascade, run by the real runner: sure -> specialist, unsure -> the LLM."""
    import os
    os.environ.setdefault("SIE_API_KEY", "test")
    site = sites["triage_ticket"]
    ws = shadow.Workspace(HELPDESK, site, tmp_path / "cache.sqlite")
    try:
        _fake_workspace(ws)
        spec = {"kind": "label", "model": "fastino/GLiNER2.5-Decide", "text": "body", "instructions": "?",
                "options": {"billing": "money", "bug": "broken"}, "reply_as": {"billing": "billing", "bug": "bug"},
                "min_confidence": 0.8}
        samples = [{"id": "1", "args": {"body": "double charge"}},
                   {"id": "2", "args": {"body": "maybe a bug, maybe my account"}}]
        out = ws.run(spec, samples, concurrency=2)
    finally:
        ws.close()
    assert out["1"]["output"] == "billing" and not out["1"]["raw"].get("fallback")
    assert out["2"]["output"] == "account" and out["2"]["raw"]["fallback"] is True  # the original call answered


# ---------------------------------------------------------------- PR files and memory


def _fake_run(site, spec):
    held = {"passed": True, "kind": spec["kind"], "n": 2, "agreement": 1.0, "adjusted_agreement": 1.0,
            "threshold": 0.95, "before_accuracy": 1.0, "after_accuracy": 1.0, "errors": 0, "reasons": [],
            "failures": [], "score": 1.0,
            "cost": {"before_credits_per_call": 10.0, "after_credits_per_call": 2.0, "before_ms": 900, "after_ms": 120,
                     "saving": 0.8},
            "records": [{"id": "1", "args": {"body": "double charge"}, "gold": "billing", "before": "billing",
                         "after": "billing"}]}
    return {"site": site.to_dict(), "classification": classify(site, RULES).to_dict(), "status": "migrated",
            "reason": "ok", "samples": {"n": 4, "source": "synthetic", "tune": 2, "held_out": 2, "writer": "m"},
            "attempts": [{"by": "first", "model": "m", "gate": held, "problems": []}], "escalation": None,
            "spec": spec, "tune_gate": held, "held_out_gate": held, "credits": {"after": 4.0}}


def test_pr_bundle_has_rewrite_helper_evidence_and_test(tmp_path, sites):
    site = sites["triage_ticket"]
    spec = {"kind": "label", "model": "fastino/GLiNER2.5-Decide", "text": "body", "instructions": "?",
            "options": {"billing": "money", "bug": "broken"}, "reply_as": {"billing": "billing", "bug": "bug"}}
    run = _fake_run(site, spec)
    files = pr.build(HELPDESK, run, RULES)
    slug = "helpdesk_triage__triage_ticket"
    assert set(files) == {"helpdesk/triage.py", "_tailorcut/__init__.py", "_tailorcut/sie_client.py",
                          f"tailorcut/evidence/{slug}.md", f"tests/tailorcut/{slug}.samples.json",
                          f"tests/tailorcut/test_{slug}_shadow.py"}
    ast.parse(files[f"tests/tailorcut/test_{slug}_shadow.py"])
    assert "80% less" in files[f"tailorcut/evidence/{slug}.md"]
    bundle = pr.write_bundle(HELPDESK, run, RULES, tmp_path / "pr")
    assert "+from _tailorcut import sie_client" in Path(bundle["patch"]).read_text()
    assert (tmp_path / "pr" / "body.md").read_text().startswith("Tailorcut found")


def test_generated_regression_test_runs(tmp_path, sites):
    """Write the PR files into a copy of the app and run the generated test against a fake SIE."""
    import shutil
    site = sites["triage_ticket"]
    spec = {"kind": "label", "model": "fastino/GLiNER2.5-Decide", "text": "body", "instructions": "?",
            "options": {"billing": "money", "bug": "broken"}, "reply_as": {"billing": "billing", "bug": "bug"}}
    app = tmp_path / "app"
    shutil.copytree(HELPDESK, app, ignore=shutil.ignore_patterns(".tailorcut", "__pycache__", "tests"))
    for rel, content in pr.build(app, _fake_run(site, spec), RULES).items():
        (app / rel).parent.mkdir(parents=True, exist_ok=True)
        (app / rel).write_text(content)
    (app / "sie_sdk").mkdir()
    (app / "sie_sdk" / "__init__.py").write_text(
        "class SIEClient:\n    def __init__(self, **kw): pass\n"
        "    def extract(self, *a, **kw): return [{'data': {'answer': {'choice': 'billing', 'probabilities': {}}}, 'request': {}}]\n")
    (app / "sie_sdk" / "types.py").write_text("class Item:\n    def __init__(self, text=None, id=None): self.text = text\n")
    proc = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests/tailorcut"],
                          cwd=app, capture_output=True, text=True, env={"SIE_API_KEY": "x", "PATH": "/usr/bin:/bin",
                                                                       "PYTHONPATH": str(app)})
    assert "1 passed" in proc.stdout, proc.stdout + proc.stderr


def test_memory_recall_prefers_similar_accepted_conversions(tmp_path):
    mem = Memory(tmp_path / "m.jsonl")
    mem.add({"site_key": "a", "kind": "label", "prompt": "classify this support ticket", "spec": {"x": 1}, "passed": True})
    mem.add({"site_key": "b", "kind": "label", "prompt": "categorise invoice line item", "spec": {"x": 2}, "passed": True})
    mem.add({"site_key": "c", "kind": "label", "prompt": "classify ticket", "spec": {"x": 3}, "passed": False,
             "lesson": "keep descriptions short"})
    got = mem.recall("label", "classify this ticket for support", exclude_site="zzz")
    assert got["examples"][0]["spec"] == {"x": 1} and "keep descriptions short" in got["lessons"]
    assert Memory(tmp_path / "m.jsonl", enabled=False).recall("label", "x") == {"examples": [], "lessons": []}
    assert json.loads((tmp_path / "m.jsonl").read_text().splitlines()[0])["site_key"] == "a"


def test_runner_runs_an_async_cascade(tmp_path):
    """An awaited LLM call: rewritten to `await sie_client.alabel(...)`, run by the runner, metered."""
    import os
    os.environ.setdefault("SIE_API_KEY", "test")
    repo = tmp_path / "app"
    repo.mkdir()
    (repo / "router.py").write_text(
        "from types import SimpleNamespace as N\n\n"
        "class _C:\n"
        "    async def create(self, **kw):\n"
        "        return N(choices=[N(message=N(content='account'))], usage=None)\n\n"
        "client = N(chat=N(completions=_C()))\n\n\n"
        "async def route(body):\n"
        "    resp = await client.chat.completions.create(model='fake', messages=[{'role': 'user', 'content': body}])\n"
        "    return resp.choices[0].message.content.strip().lower()\n")
    site = scan_path(repo, RULES["call_patterns"])[0][0]
    ws = shadow.Workspace(repo, site, tmp_path / "cache.sqlite")
    try:
        fake = ws.root / "sie_sdk"
        fake.mkdir()
        (fake / "__init__.py").write_text(FAKE_SIE)
        (fake / "types.py").write_text("class Item:\n    def __init__(self, text=None, id=None): self.text, self.id = text, id\n")
        spec = {"kind": "label", "model": "fastino/GLiNER2.5-Decide", "text": "body", "instructions": "?",
                "options": {"billing": "money", "bug": "broken"}, "reply_as": {"billing": "billing", "bug": "bug"},
                "min_confidence": 0.8}
        out = ws.run(spec, [{"id": "1", "args": {"body": "double charge"}},
                            {"id": "2", "args": {"body": "maybe broken"}}], concurrency=2)
    finally:
        ws.close()
    assert out["1"]["output"] == "billing" and out["1"]["credits"] == 2, out["1"]
    assert out["2"]["output"] == "account" and out["2"]["raw"]["fallback"] is True, out["2"]


# ---------------------------------------------------------------- the cascade inside run_site


class _FakeWorkspace:
    """Stands in for shadow.Workspace: the specialist is sure and right on most inputs, unsure and wrong on
    inputs containing 'hard'. With min_confidence set it behaves like the real cascade code."""

    def __init__(self, repo, site, cache_path, hard_conf=0.55):
        self.hard_conf = hard_conf
        self.runs = []

    def run(self, spec, samples, concurrency=8, before_model=None):
        self.runs.append((dict(spec), len(samples), before_model))
        out = {}
        for s in samples:
            hard = "hard" in s["args"]["body"]
            conf = self.hard_conf if hard else 0.97
            choice = "bug" if hard else "billing"
            raw = {"choice": choice, "probabilities": {choice: conf, "other": 1 - conf}}
            output = choice
            if spec.get("min_confidence") is not None and conf < spec["min_confidence"]:
                output, raw = "billing", {**raw, "fallback": True}  # the original LLM's answer
            out[s["id"]] = {"id": s["id"], "output": output, "error": None, "credits": 2 + (10 if raw.get("fallback") else 0),
                            "calls": 1, "ms": 5.0, "raw": raw}
        return out

    def close(self):
        pass


def _run_site_offline(monkeypatch, tmp_path, sites, hard_every, hard_conf=0.55):
    from tailorcut import escalate, pipeline, sie
    site = sites["triage_ticket"]
    rows = [{"id": f"r{i}", "args": {"body": "hard case" if i % hard_every == 0 else "double charge"},
             "gold": "billing"} for i in range(200)]
    before = {r["id"]: {"id": r["id"], "output": "billing", "error": None, "credits": 10, "calls": 1, "ms": 50.0,
                        "raw": None} for r in rows}
    spec = {"kind": "label", "model": "fastino/GLiNER2.5-Decide", "text": "body", "instructions": "?",
            "options": {"billing": "money", "bug": "broken"}, "reply_as": {"billing": "billing", "bug": "bug"}}
    fake = {}

    def make_ws(*a, **k):
        fake["ws"] = _FakeWorkspace(*a, hard_conf=hard_conf, **k)
        return fake["ws"]

    monkeypatch.setattr(sie, "check_budget", lambda floor: {"usd": 99.0})
    monkeypatch.setattr(shadow, "run_before", lambda *a, **k: before)
    monkeypatch.setattr(shadow, "Workspace", make_ws)
    monkeypatch.setattr(convert, "llm_spec", lambda *a, **k: (dict(spec), [], "fake"))
    monkeypatch.setattr(escalate, "escalate", lambda model, attempts, ctx, best, evaluate, workdir:
                        {"best": best, "lesson": "", "attempts": 0, "log": []})
    rules = {**RULES, "rewrite": {**RULES["rewrite"], "first_attempts": 1}}
    opts = pipeline.Options(samples=rows, verbose=False)
    run = pipeline.run_site(HELPDESK, site, classify(site, rules), rules, opts, Memory(None, enabled=False), tmp_path)
    return run, fake["ws"]


def test_run_site_migrates_as_a_cascade_when_the_full_swap_fails(monkeypatch, tmp_path, sites):
    run, ws = _run_site_offline(monkeypatch, tmp_path, sites, hard_every=5)  # 20% hard: the swap is ~80%
    assert run.status == "migrated", run.reason
    assert run.reason.startswith("cascade:")
    assert run.spec["min_confidence"] == pytest.approx(0.97)
    assert run.cascade["held_out_share"] == pytest.approx(0.8, abs=0.08)
    assert run.held_out_gate["passed"] is False  # the full swap was rejected first
    assert shadow.deciding_gate(run.to_dict())["passed"] is True
    assert ws.runs[-1][2] == RULES["before_model"]  # fallback calls go to the before model
    assert "Confidence cascade" in pr.evidence_md(run.to_dict(), RULES)
    ast.parse(rewrite.apply(source(sites["triage_ticket"]), sites["triage_ticket"], run.spec))


def test_run_site_rejects_when_no_cutoff_separates_good_from_bad(monkeypatch, tmp_path, sites):
    # the specialist is as sure on the inputs it gets wrong as on the rest: confidence tells nothing
    run, _ = _run_site_offline(monkeypatch, tmp_path, sites, hard_every=5, hard_conf=0.97)
    assert run.status == "rejected"
    assert run.cascade["cutoff"] is None and "no confidence cutoff" in run.cascade["reason"]


LOOP_BOUND_APP = (
    "import asyncio\n"
    "from types import SimpleNamespace as N\n\n"
    "class _C:\n"
    "    loop = None\n"
    "    async def create(self, **kw):\n"
    "        # like httpx's pooled connections: bound to the first event loop that used it\n"
    "        loop = asyncio.get_running_loop()\n"
    "        if _C.loop is None:\n"
    "            _C.loop = loop\n"
    "        if loop is not _C.loop:\n"
    "            raise RuntimeError('Event loop is closed')\n"
    "        await asyncio.sleep(0.01)\n"
    "        return N(choices=[N(message=N(content='account'))], usage=None)\n\n"
    "_client = None\n\n"
    "def client():\n"
    "    global _client\n"
    "    if _client is None:\n"
    "        _client = N(chat=N(completions=_C()))\n"
    "    return _client\n\n\n"
    "async def route(body):\n"
    "    resp = await client().chat.completions.create(model='fake', messages=[{'role': 'user', 'content': body}])\n"
    "    return resp.choices[0].message.content.strip().lower()\n")


def test_runner_keeps_one_event_loop_for_a_module_level_async_client(tmp_path):
    """A lazily created async client (AsyncOpenAI) breaks if every sample gets its own asyncio.run loop.
    The runner runs all samples of an async function on one loop, and each task keeps its own meter."""
    import os
    os.environ.setdefault("SIE_API_KEY", "test")
    repo = tmp_path / "app"
    repo.mkdir()
    (repo / "router.py").write_text(LOOP_BOUND_APP)
    rows = [{"id": str(i), "args": {"body": ("maybe " if i % 3 == 0 else "") + f"charge {i}"}} for i in range(9)]
    before = shadow.run_function(repo, "router", "route", rows, before_model=None, concurrency=4)
    assert [r["error"] for r in before] == [None] * 9 and {r["output"] for r in before} == {"account"}

    site = scan_path(repo, RULES["call_patterns"])[0][0]
    ws = shadow.Workspace(repo, site, None)
    try:
        fake = ws.root / "sie_sdk"
        fake.mkdir()
        (fake / "__init__.py").write_text(FAKE_SIE)
        (fake / "types.py").write_text("class Item:\n    def __init__(self, text=None, id=None): self.text, self.id = text, id\n")
        spec = {"kind": "label", "model": "fastino/GLiNER2.5-Decide", "text": "body", "instructions": "?",
                "options": {"billing": "money", "bug": "broken"}, "reply_as": {"billing": "billing", "bug": "bug"},
                "min_confidence": 0.8}
        assert "await sie_client.alabel(" in rewrite.apply(ws.original, site, spec)
        out = ws.run(spec, rows, concurrency=4)
    finally:
        ws.close()
    for r in rows:
        got = out[r["id"]]
        assert got["error"] is None and got["calls"] == 1 and got["credits"] == 2, got  # no meter leaks between tasks
        unsure = r["args"]["body"].startswith("maybe")
        assert got["output"] == ("account" if unsure else "billing"), got
        assert bool(got["raw"].get("fallback")) is unsure, got


CHATOPENAI_APP = (
    "import json\n"
    "import httpx\n"
    "from langchain_core.output_parsers import StrOutputParser\n"
    "from langchain_core.prompts import PromptTemplate\n"
    "from langchain_openai import ChatOpenAI\n\n"
    "def _reply(request):\n"
    "    model = json.loads(request.content)['model']\n"
    "    return httpx.Response(200, json={'id': 'x', 'object': 'chat.completion', 'created': 0, 'model': model,\n"
    "        'choices': [{'index': 0, 'finish_reason': 'stop', 'message': {'role': 'assistant', 'content': model}}],\n"
    "        'usage': {'prompt_tokens': 3, 'completion_tokens': 1, 'total_tokens': 4, 'credits_charged': 7}})\n\n"
    "def grade(question):\n"
    "    llm = ChatOpenAI(model='gpt-4o-mini', api_key='x', base_url='http://sie.test/v1',\n"
    "                     http_client=httpx.Client(transport=httpx.MockTransport(_reply)))\n"
    "    chain = PromptTemplate.from_template('Relevant? yes or no: {q}') | llm | StrOutputParser()\n"
    "    return chain.invoke({'q': question})\n")


def test_runner_meters_and_redirects_langchain_chatopenai(tmp_path):
    """ChatOpenAI calls `create` through with_raw_response: the runner must still read the credits and send a
    hosted model name to the before model."""
    pytest.importorskip("langchain_openai")
    import os
    os.environ.setdefault("SIE_API_KEY", "test")
    (tmp_path / "lc_app.py").write_text(CHATOPENAI_APP)
    out = shadow.run_function(tmp_path, "lc_app", "grade", [{"id": "1", "args": {"question": "q"}}],
                              before_model="org/before-model", concurrency=1)
    assert out[0]["error"] is None and out[0]["output"] == "org/before-model", out[0]
    assert out[0]["calls"] == 1 and out[0]["credits"] == 7, out[0]
