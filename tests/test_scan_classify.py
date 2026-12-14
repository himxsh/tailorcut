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


def test_json_keys_read_through_a_loop_variable():
    site, c = one('''
        import json
        def extract_contact(message):
            resp = client.chat.completions.create(model="m", response_format={"type": "json_object"},
                messages=[{"role": "user", "content": f"Extract the name and email as JSON. {message}"}])
            data = json.loads(resp.choices[0].message.content)
            return {key: data.get(key) for key in ("first_name", "email")}
    ''')
    assert c.kind == "extract"
    assert c.fields == ["first_name", "email"]


def test_sdk_protocol_checks_are_not_labels():
    # Comparing a reply block's .type or a finish_reason is plumbing, not picking a label.
    site, c = one('''
        def ask(prompt):
            resp = client.messages.create(model="m", max_tokens=100,
                messages=[{"role": "user", "content": prompt}])
            for block in resp.content:
                if block.type == "text":
                    return block.text
            if resp.stop_reason == "max_tokens":
                raise RuntimeError("cut off")
    ''')
    assert c.kind == "generate"
    assert site.usage.compared_literals == []


def test_markup_and_prefix_checks_are_not_labels():
    site, c = one('''
        def draw(prompt):
            resp = client.chat.completions.create(model="m", messages=[{"role": "user", "content": prompt}])
            text = resp.choices[0].message.content
            if text.startswith("<!DOCTYPE") or text.startswith("Answer:"):
                return None
            return text
    ''')
    assert c.kind == "generate"


def test_litellm_completion_is_a_call_site():
    site, c = one('''
        import litellm
        def is_spam(message):
            resp = litellm.completion(model="gpt-4o-mini",
                messages=[{"role": "user", "content": f"Is this spam? Answer yes or no. {message}"}])
            return resp.choices[0].message.content.strip().lower().startswith("yes")
    ''')
    assert c.kind == "yes_no"


def test_json_the_model_writes_is_not_extraction():
    _, c = one('''
        import json
        def translate(script):
            resp = client.chat.completions.create(model="m", response_format={"type": "json_object"},
                messages=[{"role": "user", "content": f"Translate this script to French and return JSON with a script key. {script}"}])
            return json.loads(resp.choices[0].message.content)["script"]
    ''')
    assert c.kind == "generate"


def test_guards_against_one_bad_value_are_not_labels():
    _, c = one('''
        def chat(messages):
            resp = client.chat.completions.create(model="m", messages=messages)
            content = resp.choices[0].message.content.strip()
            if content and "[image]" not in content and content != "ext":
                return content
            return None
    ''')
    assert c.kind == "generate"


def test_key_membership_on_parsed_json_is_a_key_read():
    site, c = one('''
        import json
        def shots(prompt):
            resp = client.chat.completions.create(model="m", messages=[{"role": "user", "content": prompt}])
            parsed = json.loads(resp.choices[0].message.content)
            if "segments" in parsed and "timestamp" in parsed:
                return parsed["segments"]
    ''')
    assert c.kind != "label"
    assert "segments" in site.usage.json_keys


def test_fields_the_model_summarises_are_not_extraction():
    _, c = one('''
        import json
        def analyse(text):
            resp = client.chat.completions.create(model="m", response_format={"type": "json_object"},
                messages=[{"role": "user", "content": f"Give categories, a 2 sentence summary and the extracted main content as JSON. {text}"}])
            data = json.loads(resp.choices[0].message.content)
            return data.get("categories"), data.get("summary")
    ''')
    assert c.kind == "generate"


# ---------------------------------------------------------------- reach: LangChain, raw HTTP, wrappers

from tailorcut import rewrite as _rewrite  # noqa: E402
from tailorcut.scan import scan_path as _scan_path  # noqa: E402


def _one(src, **kw):
    sites = scan_source(src, "a.py", RULES["call_patterns"], **kw)
    return sites


def test_scan_finds_a_langchain_grader_chain():
    src = '''
from langchain_core.prompts import PromptTemplate
from langchain_core.output_parsers import StrOutputParser
from langchain_anthropic import ChatAnthropic

def grade(question, documents):
    llm = ChatAnthropic(model="m")
    prompt = PromptTemplate(template="""Is the document relevant to the question?
Reply with JSON {{"score": "yes"}} or {{"score": "no"}}.
Document: {context}
Question: {question}""", input_variables=["context", "question"])
    chain = prompt | llm | StrOutputParser()
    keep = []
    for d in documents:
        response = chain.invoke({"question": question, "context": d.page_content})
        score = json.loads(response)
        if score.get("score") == "yes":
            keep.append(d)
    return keep
'''
    (site,) = _one(src)
    assert site.via == "langchain" and site.shape == "text" and site.sdk_call == "chain.invoke"
    assert "{d.page_content}" in site.prompt and "{question}" in site.prompt
    assert "yes" in site.usage.compared_literals
    cls = classify(site, RULES)
    assert cls.kind in ("yes_no", "label") and cls.migrate


def test_scan_langchain_shapes():
    base = '''
def f(text):
    llm = ChatOpenAI(model="m")
    {body}
'''
    msg = _one(base.replace("{body}", 'r = llm.invoke(f"Sentiment of {text}? positive or negative")\n'
                                      '    return r.content.strip() == "positive"'))[0]
    assert msg.via == "langchain" and msg.shape == "message" and "{text}" in msg.prompt
    js = _one(base.replace("{body}", 'chain = ChatPromptTemplate.from_messages([("system", "Extract"), ("human", "{t}")])'
                                     ' | llm | JsonOutputParser()\n    return chain.invoke({"t": text})["name"]'))[0]
    assert js.shape == "parsed" and js.usage.json_parsed
    assert _one("def f(x):\n    return retriever.invoke(x)\n") == []  # not a chat model
    assert _one("def f(x):\n    chain = a | b\n    return chain.invoke(x)\n") == []


def test_scan_finds_raw_http_chat_calls_but_does_not_rewrite_them():
    src = '''
import requests
def judge(question, answer, token, url="https://api.example.com/v1/chat/completions"):
    prompt = f"Is the answer correct? Reply EQUIVALENT or DIFFERENT.\\nQ: {question}\\nA: {answer}"
    payload = {"model": "m", "messages": [{"role": "user", "content": prompt}]}
    r = requests.request("POST", url, json=payload, headers={"Authorization": token})
    content = r.json()["choices"][0]["message"]["content"]
    return "EQUIVALENT" in content
'''
    (site,) = _one(src)
    assert site.via == "http" and "Reply EQUIVALENT or DIFFERENT" in site.prompt and "{question}" in site.prompt
    assert "choices" not in site.usage.json_keys
    with pytest.raises(ValueError, match="HTTP"):
        _rewrite.reply_shape(site)
    assert _one('def f(u):\n    return requests.post(u, json={"a": 1})\n') == []  # some other POST


def test_scan_follows_a_wrapper_to_its_callers():
    src = '''
client = AsyncOpenAI()
TEMPLATE = "Grade the predicted answer to {q}. Reply A (correct), B (incorrect) or C (not attempted)."

async def ask(model, prompt):
    response = await client.chat.completions.create(model=model, messages=[{"role": "user", "content": prompt}])
    return response.choices[0].message.content.strip()

async def grade(model, r):
    text = await ask(model, TEMPLATE.format(q=r["query"]))
    return {"A": "CORRECT", "B": "INCORRECT", "C": "NOT_ATTEMPTED"}.get(text[:1], "NOT_ATTEMPTED")

async def write_report(model, topic):
    return await ask(model, f"Write a report on {topic}")
'''
    sites = {s.function: s for s in _one(src)}
    assert set(sites) == {"ask", "grade", "write_report"}
    g = sites["grade"]
    assert g.via == "wrapper" and g.shape == "text" and g.wrapper == sites["ask"].id and g.sdk_call == "ask"
    assert set(g.usage.compared_literals) >= {"A", "B", "C"}
    assert g.prompt.startswith("Grade the predicted answer to {r['query']}")
    assert classify(g, RULES).kind == "label"
    # the same caller, with a template the scanner cannot see: held, not migrated
    blind = {s.function: s for s in _one(src.replace('TEMPLATE = "Grade', 'OTHER = "Grade'))}["grade"]
    held = classify(blind, RULES)
    assert held.kind == "generate" and held.needs_check
    assert classify(sites["write_report"], RULES).kind == "generate"
    spec = {"kind": "label", "model": "m", "text": 'r["query"]', "instructions": "?",
            "options": {"A": "", "B": "", "C": ""}, "reply_as": {"A": "A", "B": "B", "C": "C"}, "min_confidence": 0.9}
    new = _rewrite.apply(src, g, spec)
    assert "await sie_client.alabel(" in new and "fallback=lambda: ask(model, TEMPLATE.format(" in new
    assert "shape='text'" in new


def test_scan_follows_an_imported_wrapper(tmp_path):
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "llm.py").write_text(
        "def complete(prompt):\n"
        "    r = client.chat.completions.create(model='m', messages=[{'role': 'user', 'content': prompt}])\n"
        "    return r.choices[0].message.content\n")
    (tmp_path / "app" / "spam.py").write_text(
        "from app.llm import complete\n\n"
        "def is_spam(msg):\n"
        "    return complete(f'Is this spam? yes or no: {msg}').strip().lower() == 'yes'\n")
    sites, errors = _scan_path(tmp_path, RULES["call_patterns"])
    caller = [s for s in sites if s.file == "app/spam.py"]
    assert not errors and len(caller) == 1 and caller[0].via == "wrapper"
    assert "Is this spam? yes or no: {msg}" == caller[0].prompt
    assert classify(caller[0], RULES).kind == "yes_no"


def test_a_function_that_decides_by_itself_is_not_a_wrapper():
    src = '''
def triage(body):
    r = client.chat.completions.create(model="m", messages=[{"role": "user", "content": body}])
    label = r.choices[0].message.content.strip()
    return label if label in ("billing", "bug") else "other"

def handle(t):
    return triage(t)
'''
    assert [s.function for s in _one(src)] == ["triage"]


def test_written_json_fields_are_generation():
    src = (
        "def memo(history):\n"
        "    r = client.chat.completions.create(model='m', messages=[{'role': 'user', 'content': "
        "f'Read the chat log and return JSON with tags and a reply. Log: {history}'}])\n"
        "    data = json.loads(r.choices[0].message.content)\n"
        "    return data['tags'], data['reply']\n")
    (site,) = _one(src)
    assert classify(site, RULES).kind == "generate"


def test_http_envelope_keys_are_not_labels():
    src = (
        "def call(prompt):\n"
        "    r = requests.post('https://openrouter.ai/api/v1/chat/completions', "
        "json={'model': 'm', 'messages': [{'role': 'user', 'content': prompt}]})\n"
        "    data = r.json()\n"
        "    if 'choices' in data:\n"
        "        return data['choices'][0]['message']['content']\n"
        "    if 'context length' in r.text or 'maximum context' in r.text:\n"
        "        raise ValueError('too long')\n")
    (site,) = _one(src)
    assert site.via == "http" and "choices" not in site.usage.compared_literals
    assert classify(site, RULES).kind == "generate"  # the prompt is not visible: an error check is not a label


def test_langchain_message_objects_with_content_keyword():
    src = (
        "def approve(plan):\n"
        "    llm = ChatOpenAI(model='m')\n"
        "    p = f'Approve this treatment plan? Return true/false: {plan}'\n"
        "    r = llm.invoke([SystemMessage(content=p)])\n"
        "    return 'true' in r.content.lower()\n")
    (site,) = _one(src)
    assert site.prompt.startswith("Approve this treatment plan") and classify(site, RULES).kind == "yes_no"
