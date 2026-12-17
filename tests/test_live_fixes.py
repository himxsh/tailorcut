"""Fixes from the Dec 16 live run (eval/LIVE_RESULTS_BENCH.md, eval/LIVE_RESULTS_CODE.md). No SIE calls."""

from __future__ import annotations

import importlib.util
import os
import shutil
from pathlib import Path

import pytest
from rich.console import Console

from tailorcut import convert, mcp_server, pipeline, report, rewrite, shadow, sie
from tailorcut.classify import Classification, classify
from tailorcut.config import load_rules
from tailorcut.memory import Memory
from tailorcut.scan import scan_path

ROOT = Path(__file__).resolve().parents[1]
HELPDESK = ROOT / "demo_apps" / "helpdesk_app"
RULES = load_rules()
OLD_GATE = {**RULES, "gate": {**RULES["gate"], "confidence_tolerance": 0.03, "max_accuracy_drop_vs_before": 0.02}}


@pytest.fixture(scope="module")
def sites():
    found, _ = scan_path(HELPDESK, RULES["call_patterns"])
    return {s.function: s for s in found}


def _res(out, credits=1.0, raw=None):
    return {"output": out, "error": None, "credits": credits, "calls": 1, "ms": 10.0, "raw": raw}


# ---------------------------------------------------------------- 1. the gate


def test_bound_bites_at_73_rows():
    """Live run: passes on ~70 held-out rows got through because the 3-point tolerance cancelled the Wilson bound."""
    samples = [{"id": str(i), "args": {}} for i in range(73)]
    before = {str(i): _res("a") for i in range(73)}
    after = {str(i): _res("b" if i < 2 else "a") for i in range(73)}  # 71/73 = 97.3%, Wilson low end ~93.5%
    assert shadow.gate("label", samples, before, after, OLD_GATE).passed
    g = shadow.gate("label", samples, before, after, RULES)
    assert not g.passed and any("too few to be sure" in r for r in g.reasons)
    # the same rate on 1,000 rows is a pass: the bound only bites when the rows are few
    big = [{"id": str(i), "args": {}} for i in range(1000)]
    b2 = {str(i): _res("a") for i in range(1000)}
    a2 = {str(i): _res("b" if i < 30 else "a") for i in range(1000)}  # 97.0%
    assert shadow.gate("label", big, b2, a2, RULES).passed


def test_accuracy_drop_of_one_and_a_half_points_now_fails():
    """review_positive / sms_spam: agreement cleared the bar but accuracy fell 2.4-3.7 points on fresh data."""
    n = 200
    samples = [{"id": str(i), "args": {}, "gold": "a"} for i in range(n)]
    before = {str(i): _res("a") for i in range(n)}
    after = {str(i): _res("b" if i < 3 else "a") for i in range(n)}  # 98.5% agreement, accuracy 100 -> 98.5
    assert shadow.gate("label", samples, before, after, OLD_GATE).passed
    g = shadow.gate("label", samples, before, after, RULES)
    assert not g.passed and any("accuracy on real answers fell" in r for r in g.reasons)


def test_paired_accuracy_bound():
    assert shadow.accuracy_change_lower([], 1.0) == 0.0
    assert shadow.accuracy_change_lower([0.0, -1.0, 1.0, 0.0], 0) == 0.0
    diffs = [0.0] * 90 + [-1.0] * 6 + [1.0] * 4  # mean -2%: a 2-point drop measured on 100 rows
    low = shadow.accuracy_change_lower(diffs, 1.0)
    assert low < -0.02 - 0.02  # the interval reaches well past the measured drop
    samples = [{"id": str(i), "args": {}, "gold": "a"} for i in range(100)]
    before = {str(i): _res("c" if i < 4 else "a") for i in range(100)}  # the LLM is wrong on rows 0-3
    after = {str(i): _res("c" if 4 <= i < 9 else "a") for i in range(100)}  # fixes those, breaks rows 4-8
    # agreement 95% once the 4 fixes are forgiven; accuracy 96% -> 95%, a 1-point drop on 9 changed rows
    on = {**RULES, "gate": {**RULES["gate"], "confidence_z": 0, "max_accuracy_drop_vs_before": 0.02,
                            "accuracy_confidence_z": 1.0}}
    off = {**on, "gate": {**on["gate"], "accuracy_confidence_z": 0}}
    assert shadow.gate("label", samples, before, after, off).passed
    g = shadow.gate("label", samples, before, after, on)
    assert not g.passed and any("could be as bad as" in r for r in g.reasons)


def test_pick_cutoff_ignores_the_accuracy_bound():
    """The tune half picks the cutoff without bounds; the held-out half applies them."""
    rules = {**RULES, "gate": {**RULES["gate"], "accuracy_confidence_z": 5.0}}
    spec = {"kind": "label", "options": {"a": "", "b": ""}}
    samples = [{"id": str(i), "args": {}, "gold": "a"} for i in range(40)]
    before = {str(i): _res("a") for i in range(40)}
    after = {str(i): _res("a" if i % 4 else "b", raw={"choice": "a" if i % 4 else "b",
                                                     "probabilities": {"a": 0.9 if i % 4 else 0.4}})
             for i in range(40)}
    assert shadow.pick_cutoff("label", spec, samples, before, after, rules)["cutoff"] == 0.9


# ---------------------------------------------------------------- 2. default sample count


def test_default_samples_is_1000_and_configurable(tmp_path, monkeypatch):
    assert RULES["gate"]["samples_per_site"] == 1000
    assert pipeline.Options().n_samples == 1000
    dst = tmp_path / "helpdesk_app"
    shutil.copytree(HELPDESK, dst, ignore=shutil.ignore_patterns(".tailorcut", "__pycache__"))
    seen = []

    def fake_run_site(base, site, cls, rules, opts, memory, workdir):
        seen.append(opts.n_samples)
        return pipeline.SiteRun(site=site.to_dict(), classification=cls.to_dict(), status="skipped", reason="x")

    monkeypatch.setattr(sie, "check_budget", lambda floor=None: {"usd": 100.0})
    monkeypatch.setattr(pipeline, "run_site", fake_run_site)
    root, site, cls, rules = mcp_server._find(str(dst), "is_spam")
    mcp_server._gate(root, site, cls, rules, 0)
    mcp_server._gate(root, site, cls, rules, 40)
    assert seen == [1000, 40]


# ---------------------------------------------------------------- 3. more options than the model accepts


def test_label_site_with_too_many_options_is_held_before_spending(sites, tmp_path, monkeypatch):
    assert convert.max_options(RULES, "fastino/GLiNER2.5-Decide") == 64
    assert convert.max_options(RULES, "Qwen/Qwen3-Reranker-4B") is None

    def no_spending(*a, **k):
        raise AssertionError("checked the budget: it should have stopped before spending anything")

    monkeypatch.setattr(sie, "check_budget", no_spending)
    site = sites["triage_ticket"]
    cls = Classification(site.id, "label", 0.9, "fastino/GLiNER2.5-Decide", labels=[f"intent_{i}" for i in range(77)])
    run = pipeline.run_site(HELPDESK, site, cls, RULES, pipeline.Options(verbose=False), Memory(None, enabled=False),
                            tmp_path)
    assert run.status == "skipped" and "77 labels" in run.reason and "at most 64" in run.reason


def test_spec_with_too_many_options_is_a_problem(sites):
    site = sites["triage_ticket"]
    cls = classify(site, RULES)
    raw = {"text_expr": "body", "instructions": "?",
           "options": [{"name": f"o{i}", "description": "d"} for i in range(65)]}
    _, problems = convert.normalize(raw, (HELPDESK / site.file).read_text(), site, cls, RULES)
    assert any("at most 64" in p for p in problems)


# ---------------------------------------------------------------- 4. retries on 429 / 503


RETRY_APP = (
    "import httpx\n"
    "from openai import OpenAI\n"
    "from pathlib import Path\n"
    "HITS = Path(__file__).with_name('hits.txt')\n\n"
    "def _reply(request):\n"
    "    n = int(HITS.read_text()) if HITS.exists() else 0\n"
    "    HITS.write_text(str(n + 1))\n"
    "    mode = request.headers.get('x-mode')\n"
    "    if mode == 'bad':\n"
    "        return httpx.Response(400, json={'error': {'message': 'bad request'}})\n"
    "    if mode == 'always' or n < 2:\n"
    "        status = 429 if n % 2 == 0 else 503\n"
    "        return httpx.Response(status, headers={'retry-after': '0'}, json={'error': {'message': 'slow down'}})\n"
    "    return httpx.Response(200, json={'id': 'x', 'object': 'chat.completion', 'created': 0, 'model': 'm',\n"
    "        'choices': [{'index': 0, 'finish_reason': 'stop', 'message': {'role': 'assistant', 'content': 'ok'}}],\n"
    "        'usage': {'prompt_tokens': 1, 'completion_tokens': 1, 'total_tokens': 2, 'credits_charged': 5}})\n\n"
    "def ask(mode='flaky'):\n"
    "    client = OpenAI(api_key='x', base_url='http://sie.test/v1', max_retries=0,\n"
    "                    http_client=httpx.Client(transport=httpx.MockTransport(_reply)))\n"
    "    r = client.chat.completions.create(model='gpt-4o-mini', messages=[{'role': 'user', 'content': 'hi'}],\n"
    "                                       extra_headers={'x-mode': mode})\n"
    "    return r.choices[0].message.content\n")


def _hits(path: Path) -> int:
    n = int(path.read_text()) if path.exists() else 0
    path.unlink(missing_ok=True)
    return n


def test_runner_retries_429_and_503_on_the_before_model(tmp_path):
    os.environ.setdefault("SIE_API_KEY", "test")
    (tmp_path / "retry_app.py").write_text(RETRY_APP)
    hits = tmp_path / "hits.txt"
    out = shadow.run_function(tmp_path, "retry_app", "ask", [{"id": "1", "args": {}}], before_model="org/m",
                              concurrency=1)
    assert out[0]["error"] is None and out[0]["output"] == "ok", out[0]
    assert out[0]["credits"] == 5 and _hits(hits) == 3  # 429, 503, then the answer: the sample is not dropped
    out = shadow.run_function(tmp_path, "retry_app", "ask", [{"id": "1", "args": {"mode": "bad"}}],
                              before_model="org/m", concurrency=1)
    assert "400" in out[0]["error"] and _hits(hits) == 1  # an invalid request is never retried
    out = shadow.run_function(tmp_path, "retry_app", "ask", [{"id": "1", "args": {"mode": "always"}}],
                              before_model="org/m", concurrency=1)
    from tailorcut import _runner
    assert out[0]["error"] and _hits(hits) == _runner.RETRY_ATTEMPTS  # capped


def test_runner_retry_after_and_budget(monkeypatch):
    from tailorcut import _runner

    class Resp:
        def __init__(self, status, headers):
            self.status_code, self.headers = status, headers

    class Err(Exception):
        def __init__(self, status, headers=None):
            self.response = Resp(status, headers or {})

    assert _runner._delay(Err(429, {"retry-after": "7"}), 0) == 7.0
    assert _runner._delay(Err(429, {"retry-after": "999"}), 0) == _runner.MAX_DELAY_S
    assert 0 < _runner._delay(Err(503), 3) <= 30.0
    monkeypatch.setitem(_runner._retry_budget, "left", 2)
    assert _runner._should_retry(Err(429), 0) and _runner._should_retry(Err(503), 0)
    assert not _runner._should_retry(Err(429), 0)  # the job's retry budget is spent
    monkeypatch.setitem(_runner._retry_budget, "left", 10)
    assert not _runner._should_retry(Err(400), 0) and not _runner._should_retry(Err(429), _runner.RETRY_ATTEMPTS - 1)


def _helper_module():
    spec = importlib.util.spec_from_file_location("tc_helper_under_test", rewrite.TEMPLATE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_helper_retries_rate_limits_with_retry_after(monkeypatch):
    h = _helper_module()
    slept = []
    monkeypatch.setattr(h, "_sleep", slept.append)

    class RateLimitError(Exception):
        status_code, retry_after = 429, 1.5

    class RequestError(Exception):
        status_code = 400

    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            raise RateLimitError("429")
        return "value", 2.0

    assert h._retry(flaky) == ("value", 2.0) and slept == [1.5, 1.5]

    def invalid():
        calls["n"] += 1
        raise RequestError("too many options")

    calls["n"] = 0
    with pytest.raises(RequestError):
        h._retry(invalid)
    assert calls["n"] == 1  # never retried: banking_intent's 77 options burned 5 tries per row before

    def always():
        calls["n"] += 1
        raise RateLimitError("429")

    calls["n"], slept[:] = 0, []
    with pytest.raises(RateLimitError):
        h._retry(always, attempts=4)
    assert calls["n"] == 4 and len(slept) == 3
    calls["n"] = 0
    with pytest.raises(RateLimitError):
        h._retry(always, attempts=10, max_wait_s=3.0)  # the wait cap stops it first
    assert calls["n"] == 3


# ---------------------------------------------------------------- 5. cache replays are not "spent"


FAKE_SIE = (
    "class SIEClient:\n"
    "    def __init__(self, **kw): pass\n"
    "    def extract(self, model, items, output_schema=None, **kw):\n"
    "        c = 'billing' if 'charge' in items[0].text.lower() else 'bug'\n"
    "        return [{'data': {'answer': {'choice': c, 'probabilities': {c: 0.9}}}, 'request': {'credits_debited': 2}}]\n")


def test_cache_replays_are_reported_apart_from_spend(tmp_path, sites):
    os.environ.setdefault("SIE_API_KEY", "test")
    site = sites["triage_ticket"]
    ws = shadow.Workspace(HELPDESK, site, tmp_path / "sie_cache.sqlite")
    spec = {"kind": "label", "model": "fastino/GLiNER2.5-Decide", "text": "body", "instructions": "?",
            "options": {"billing": "money", "bug": "broken"}, "reply_as": {"billing": "billing", "bug": "bug"}}
    samples = [{"id": "1", "args": {"body": "double charge"}}, {"id": "2", "args": {"body": "app crashes"}}]
    billed0, replayed0 = sie.LEDGER.credits["after"], sie.LEDGER.replayed["after"]
    try:
        fake = ws.root / "sie_sdk"
        fake.mkdir()
        (fake / "__init__.py").write_text(FAKE_SIE)
        (fake / "types.py").write_text("class Item:\n    def __init__(self, text=None, id=None): self.text, self.id = text, id\n")
        first = ws.run(spec, samples, concurrency=1)
        second = ws.run(spec, samples, concurrency=1)  # the gate re-scoring the same spec: all cache hits
    finally:
        ws.close()
    assert all(r["credits"] == 2 and r["cached_credits"] == 0 for r in first.values())
    assert all(r["credits"] == 2 and r["cached_credits"] == 2 for r in second.values())  # list cost kept per row
    assert sie.LEDGER.credits["after"] - billed0 == 4  # only the first run was billed
    assert sie.LEDGER.replayed["after"] - replayed0 == 4
    assert shadow.cost_summary(samples, first, second)["after_credits_per_call"] == 2  # per-call costs unchanged


def test_report_says_replays_were_not_billed():
    run = {"site": {"file": "a.py", "line": 1, "function": "f"}, "classification": {"kind": "label"},
           "status": "rejected", "reason": "r", "credits": {"before": 100.0, "after": 50.0}, "replayed_credits": 30.0}
    rep = {"root": "x", "sites": [run]}
    t = report.totals(rep)
    assert t["run_credits"] == 150 and t["replayed_credits"] == 30
    console = Console(record=True, width=300)
    report.print_summary(rep, console)
    text = console.export_text()
    assert "spent 150 credits" in text and "30 credits of repeated specialist requests were replayed" in text
    led = sie.Ledger()
    led.add("after", 10.0, 2, replayed=4.0)
    assert led.to_dict()["total_credits"] == 6.0 and led.to_dict()["total_replayed_credits"] == 4.0
