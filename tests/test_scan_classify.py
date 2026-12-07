"""Scanner and classifier tests: the demo app against eval/expected.yaml, plus edge cases."""

from pathlib import Path
from textwrap import dedent

import pytest
import yaml

from tailorcut.classify import classify, prompt_labels
from tailorcut.config import load_rules
from tailorcut.scan import scan_path, scan_source

ROOT = Path(__file__).resolve().parents[1]
RULES = load_rules(ROOT / "rules.yaml")
PATTERNS = RULES["call_patterns"]


def one(source: str):
    sites = scan_source(dedent(source), "app.py", PATTERNS)
    assert len(sites) == 1, sites
    return sites[0], classify(sites[0], RULES)


# ---------------------------------------------------------------- demo app vs expectations

ALL_EXPECTED = yaml.safe_load((ROOT / "eval" / "expected.yaml").read_text())
CASES = sorted((app, key) for app, sites in ALL_EXPECTED.items() for key in sites)


@pytest.fixture(scope="module")
def demo_results():
    results = {}
    for app in ALL_EXPECTED:
        sites, errors = scan_path(ROOT / "demo_apps" / app, PATTERNS)
        assert errors == []
        results[app] = {f"{s.file}::{s.function}": classify(s, RULES) for s in sites}
    return results


@pytest.mark.parametrize("app", sorted(ALL_EXPECTED))
def test_demo_finds_every_call_site_and_nothing_else(demo_results, app):
    assert set(demo_results[app]) == set(ALL_EXPECTED[app])


@pytest.mark.parametrize("app,key", CASES)
def test_demo_kind_matches_expectation(demo_results, app, key):
    got, want = demo_results[app][key], ALL_EXPECTED[app][key]
    assert got.kind == want["kind"], got.reasons
    if "labels" in want:
        assert set(got.labels) == set(want["labels"])
    if "fields" in want:
        assert set(got.fields) == set(want["fields"])
    assert got.migrate == (want["kind"] != "generate")


# ---------------------------------------------------------------- edge cases


def test_inline_label_set_with_elif_chain():
    _, c = one(
        """
        def route(client, text):
            out = client.chat.completions.create(model="m", messages=[{"role": "user", "content": f"Sentiment of: {text}"}])
            s = out.choices[0].message.content.strip()
            if s == "positive":
                return 1
            elif s == "negative":
                return -1
            elif s == "neutral":
                return 0
        """
    )
    assert c.kind == "label" and set(c.labels) == {"positive", "negative", "neutral"}


def test_messages_built_in_a_variable():
    site, c = one(
        """
        VALID = ("urgent", "normal")
        def priority(client, t):
            msgs = [{"role": "user", "content": f"Is this urgent or normal? {t}"}]
            r = client.chat.completions.create(model="m", messages=msgs)
            p = r.choices[0].message.content.lower()
            return p if p in VALID else "normal"
        """
    )
    assert "Is this urgent or normal?" in site.prompt
    assert c.kind == "label" and set(c.labels) == {"urgent", "normal"}


def test_json_schema_response_format_gives_fields():
    _, c = one(
        """
        def parse(client, doc):
            r = client.chat.completions.create(
                model="m",
                messages=[{"role": "user", "content": doc}],
                response_format={"type": "json_schema", "json_schema": {"name": "x", "schema": {
                    "type": "object", "properties": {"name": {"type": "string"}, "email": {"type": "string"}}}}},
            )
            return r.choices[0].message.content
        """
    )
    assert c.kind == "extract" and set(c.fields) == {"name", "email"}


def test_prompt_hint_alone_is_not_enough_to_migrate():
    _, c = one(
        """
        def tag(client, text):
            r = client.chat.completions.create(model="m", messages=[{"role": "user", "content": f"Classify this text: {text}"}])
            return r.choices[0].message.content
        """
    )
    assert c.kind == "generate" and c.needs_check and not c.migrate


def test_list_output_without_ranking_words_is_left_alone():
    _, c = one(
        """
        import json
        def ideas(client, topic):
            r = client.chat.completions.create(model="m", messages=[{"role": "user", "content": f"Give 5 blog ideas about {topic} as a JSON list"}])
            return [i for i in json.loads(r.choices[0].message.content)]
        """
    )
    assert not c.migrate


def test_anthropic_system_kwarg_and_yes_no_equality():
    site, c = one(
        """
        def toxic(client, msg):
            r = client.messages.create(model="claude", max_tokens=3, system="You are a moderator.",
                                       messages=[{"role": "user", "content": f"Toxic? Answer yes or no. {msg}"}])
            return r.content[0].text.strip().lower() == "yes"
        """
    )
    assert site.system == "You are a moderator."
    assert c.kind == "yes_no"


def test_non_llm_calls_are_ignored():
    assert scan_source("def f(db):\n    return db.messages.count()\n", "a.py", PATTERNS) == []


def test_syntax_errors_are_reported_not_raised(tmp_path):
    (tmp_path / "bad.py").write_text("def broken(:\n")
    (tmp_path / "ok.py").write_text("x = 1\n")
    sites, errors = scan_path(tmp_path, PATTERNS)
    assert sites == [] and len(errors) == 1 and errors[0].startswith("bad.py")


def test_prompt_labels_parser():
    assert prompt_labels("Classify as one of: billing, bug or account. Reply") == ["billing", "bug", "account"]
