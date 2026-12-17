"""Turn a call site into a conversion spec: what to send the specialist model and how to reply.

A spec is plain data (kind, model, the Python expression holding the input text, options with
descriptions, fields with formats, ...). rewrite.py turns it into code; the gate runs that code.
The first model on SIE writes the spec from the call site's source; Python checks it (valid
expressions, names in scope, replies the downstream code understands) before anything runs.

`naive_spec` is the no-thinking baseline: option names copied from the code, no descriptions.
"""

from __future__ import annotations

import json
import re

from tailorcut import rewrite, sie
from tailorcut.classify import Classification
from tailorcut.scan import CallSite

FORMATS = ["as_written", "date", "number", "lower"]
OPPOSITE = {"yes": "no", "no": "yes", "true": "false", "false": "true", "y": "n", "n": "y"}

LLM_SCHEMA = {
    "type": "object",
    "properties": {
        "text_expr": {"type": "string"},
        "query_expr": {"type": "string"},
        "candidates_expr": {"type": "string"},
        "k_expr": {"type": "string"},
        "instructions": {"type": "string"},
        "options": {"type": "array", "items": {
            "type": "object",
            "properties": {"name": {"type": "string"}, "description": {"type": "string"}, "reply": {"type": "string"}},
            "required": ["name", "description", "reply"], "additionalProperties": False}},
        "positive_option": {"type": "string"},
        "fields": {"type": "array", "items": {
            "type": "object",
            "properties": {"name": {"type": "string"}, "description": {"type": "string"},
                           "format": {"type": "string", "enum": FORMATS}},
            "required": ["name", "description", "format"], "additionalProperties": False}},
        "notes": {"type": "string"},
    },
    "required": ["text_expr", "query_expr", "candidates_expr", "k_expr", "instructions", "options",
                 "positive_option", "fields", "notes"],
    "additionalProperties": False,
}

GUIDE = """You convert one LLM call in a Python codebase into a call to a small specialist model on SIE.
Only the call expression is replaced. The code after it is unchanged and still reads the reply as text
(resp.choices[0].message.content, or the SDK's equivalent), so the helper must reply with exactly the text
the original model would have replied.

Kinds and what to fill in (leave the others as "" or []):
- label / yes_no -> GLiNER2.5-Decide picks one option.
  text_expr: a Python expression, using only names available at the call site, that evaluates to the text
    being judged. Usually just the variable holding the user's content, not the whole prompt. If several
    inputs matter, combine them in an f-string with short headers, e.g. f"Invoice:\\n{invoice}\\n\\nHistory:\\n{history}".
  instructions: the question, in one or two sentences, as the prompt asks it.
  options: one per possible answer. name: short snake_case, descriptive (spam, not_spam). NEVER name an option
    yes, no, true or false: the model does badly with those names. description: concrete criteria for when this
    option applies, including tricky cases. reply: the exact text the original model would reply for this
    option, so the downstream code reaches the same result (for a label, the label itself; for yes/no, the
    word the code checks for, e.g. "yes"/"no" or "true"/"false").
  positive_option (yes_no only): the option that means "yes".
  Budget: GLiNER2.5-Decide reads at most 256 tokens of instructions + option names + descriptions together
    (about 1,000 characters in all), so keep each description to one short line of concrete criteria.
- extract -> gliner2 pulls fields out of a text and the helper replies with them as a JSON object.
  text_expr: as above. fields: one per key the downstream code reads; description says what the value is
    (e.g. "the date the order was placed"); format: as_written unless the prompt asks the model to reformat
    (date = YYYY-MM-DD, number = digits only, lower = lowercase).
- rank -> Qwen3-Reranker scores candidates against a query; the helper replies with a JSON list of ids, best first.
  query_expr: expression for the query text. candidates_expr: expression for the candidates, either a dict
    id -> text or an iterable of (id, text) pairs, built from the function's parameters. k_expr: expression for
    how many ids to return ("" for all). instructions: what makes a candidate relevant, one sentence.
notes: one or two sentences on the choices you made."""


DECIDE_BUDGET = 235  # GLiNER2.5-Decide: questions + labels must fit 256 tokens of its 512-token window


def decide_tokens(spec: dict) -> int:
    """Rough token count of what Decide reads besides the text (measured ~4.5 chars/token; we use 4.2)."""
    text = spec.get("instructions", "") + " " + " ".join(f"{k} {v}" for k, v in spec.get("options", {}).items())
    return int(len(text) / 4.2) + 4 * len(spec.get("options", {}))


def context(source: str, site: CallSite, cls: Classification) -> dict:
    lines = source.splitlines()
    return {
        "file": site.file,
        "function_source": "\n".join(lines[site.func_line - 1: site.func_end_line]),
        "call_line": site.line,
        "kind": cls.kind,
        "labels_seen_in_code": cls.labels,
        "fields_read_by_code": cls.fields,
        "parameters": site.params,
        "how_the_reply_is_used": site.usage.evidence,
    }


def llm_spec(model: str, source: str, site: CallSite, cls: Classification, rules: dict, *, purpose: str,
             hints: dict | None = None, feedback: list[dict] | None = None) -> tuple[dict, list[str], str]:
    """Ask a chat model on SIE for a spec. Returns (spec, problems, notes)."""
    parts = [f"Call site:\n{json.dumps(context(source, site, cls), indent=1)}"]
    if hints and (hints.get("examples") or hints.get("lessons")):
        parts.append("Conversions of the same kind that passed the gate before:\n"
                     + json.dumps(hints.get("examples", []), indent=1))
        if hints.get("lessons"):
            parts.append("Lessons from earlier failures:\n- " + "\n- ".join(hints["lessons"]))
    if feedback:
        parts.append("Your previous attempt and where it disagreed with the original model on test inputs "
                     "(gold = the known right answer). Fix the cause:\n" + json.dumps(feedback, indent=1)[:6000])
    messages = [{"role": "system", "content": GUIDE}, {"role": "user", "content": "\n\n".join(parts)}]
    raw, _ = sie.chat_json(model, messages, LLM_SCHEMA, purpose=purpose, name="conversion", temperature=0.2)
    spec, problems = normalize(raw, source, site, cls, rules)
    return spec, problems, raw.get("notes", "")


def normalize(raw: dict, source: str, site: CallSite, cls: Classification, rules: dict,
              model: str | None = None) -> tuple[dict, list[str]]:
    """Model output -> spec, plus every problem Python can see before running it."""
    kind = cls.kind
    kind_rules = rules["kinds"][kind]
    scope = rewrite.names_in_scope(source, site)
    problems: list[str] = []
    spec: dict = {"kind": kind, "model": model or raw.get("model") or kind_rules["target_model"]}

    def expr(key: str, value: str, required: bool = True) -> str:
        value = (value or "").strip()
        if not value and not required:
            return ""
        err = rewrite.check_expression(value, scope)
        if err:
            problems.append(f"{key}: {err}")
        return value

    if kind in ("label", "yes_no"):
        spec["text"] = expr("text_expr", raw.get("text_expr"))
        spec["instructions"] = (raw.get("instructions") or "").strip() or "Pick the option that fits the text."
        options = [o for o in raw.get("options") or [] if o.get("name")]
        names = [re.sub(r"\W+", "_", o["name"].strip()).strip("_") or "option" for o in options]
        spec["options"] = {n: (o.get("description") or n).strip() for n, o in zip(names, options)}
        spec["reply_as"] = {n: str(o.get("reply", n)) for n, o in zip(names, options)}
        if len(spec["options"]) < 2:
            problems.append("needs at least two options")
        limit = max_options(rules, spec.get("model"))
        if limit is not None and len(spec["options"]) > limit:
            problems.append(f"{len(spec['options'])} options, but {spec.get('model')} accepts at most {limit} "
                            "(rules.yaml model_limits)")
        if kind == "yes_no":
            if len(spec["options"]) != 2:
                problems.append("a yes/no call needs exactly two options")
            banned = set(kind_rules.get("never_name_options", []))
            bad = [n for n in spec["options"] if n.lower() in banned]
            if bad:
                problems.append(f"option names {bad} are banned (rules.yaml never_name_options): use descriptive names")
            pos = (raw.get("positive_option") or "").strip()
            spec["positive"] = pos if pos in spec["options"] else next(iter(spec["options"]), None)
        else:
            spec["positive"] = None
        spec["threshold"] = None
        if "Decide" in spec["model"]:
            est = decide_tokens(spec)
            if est > DECIDE_BUDGET:
                problems.append(f"instructions + option names + descriptions are about {est} tokens; GLiNER2.5-Decide "
                                f"takes at most 256, so keep them under {DECIDE_BUDGET} (shorten the descriptions)")
        if cls.labels and kind == "label":
            wanted = {l.lower() for l in cls.labels}
            stray = [r for r in spec["reply_as"].values() if r.strip().lower() not in wanted]
            if stray:
                problems.append(f"replies {stray} are not labels the code accepts ({sorted(wanted)})")
    elif kind == "extract":
        spec["text"] = expr("text_expr", raw.get("text_expr"))
        fields = {f["name"]: f.get("description") or f["name"] for f in raw.get("fields") or [] if f.get("name")}
        formats = {f["name"]: f.get("format", "as_written") for f in raw.get("fields") or [] if f.get("name")}
        for name in cls.fields:
            if name not in fields:
                fields[name] = name.replace("_", " ")
                problems.append(f"field {name} is read by the code but was missing (added)")
        spec["fields"], spec["formats"] = fields, formats
        if not fields:
            problems.append("no fields")
    elif kind == "rank":
        spec["query"] = expr("query_expr", raw.get("query_expr"))
        spec["candidates"] = expr("candidates_expr", raw.get("candidates_expr"))
        spec["k"] = expr("k_expr", raw.get("k_expr"), required=False) or None
        spec["instruction"] = (raw.get("instructions") or "").strip() or None
    else:
        problems.append(f"kind {kind} cannot be converted")
    # Problems that were fixed in place ("added") do not block the attempt.
    blocking = [p for p in problems if not p.endswith("(added)")]
    return spec, blocking


def naive_spec(source: str, site: CallSite, cls: Classification, rules: dict) -> dict:
    """The baseline: copy names from the code, no descriptions, no thought about the reply."""
    placeholders = re.findall(r"\{([^{}]+)\}", site.prompt)
    # only the inputs: `{', '.join(LABELS)}` in a prompt is part of the instructions, not the text to judge
    placeholders = [p for p in placeholders if p.strip() in site.params] or placeholders
    text = placeholders[0] if len(placeholders) == 1 else (
        'f"' + "\\n".join(f"{p}: {{{p}}}" for p in placeholders) + '"' if placeholders else (site.params or ["''"])[0])
    raw: dict = {"text_expr": text, "instructions": site.prompt.split("\n")[0][:200], "options": [], "fields": [],
                 "query_expr": "", "candidates_expr": "", "k_expr": "", "positive_option": ""}
    if cls.kind == "label":
        raw["options"] = [{"name": l, "description": l, "reply": l} for l in cls.labels]
    elif cls.kind == "yes_no":
        pos = (cls.labels or ["yes"])[0].lower()
        raw["options"] = [{"name": "yes", "description": "yes", "reply": pos},
                          {"name": "no", "description": "no", "reply": OPPOSITE.get(pos, "no")}]
        raw["positive_option"] = "yes"
    elif cls.kind == "extract":
        raw["fields"] = [{"name": f, "description": f.replace("_", " "), "format": "as_written"} for f in cls.fields]
    elif cls.kind == "rank":
        params = [p for p in site.params if p not in ("self", "cls", "k", "n", "top_k", "limit")]
        query = next((p for p in params if p in placeholders), params[0] if params else "''")
        others = [p for p in params if p != query]
        raw["query_expr"] = query
        raw["candidates_expr"] = others[0] if others else "[]"
        raw["k_expr"] = next((p for p in ("k", "top_k", "n", "limit") if p in site.params), "")
    spec, _ = normalize(raw, source, site, cls, {**rules, "kinds": {**rules["kinds"], "yes_no": {
        **rules["kinds"]["yes_no"], "never_name_options": []}}})
    return spec


def max_options(rules: dict, model: str | None) -> int | None:
    """The most options `model` accepts in one request (rules.yaml model_limits), or None for no limit."""
    limit = ((rules.get("model_limits") or {}).get(model or "") or {}).get("max_options")
    return int(limit) if limit is not None else None
