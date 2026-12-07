"""The escalation agent: when the first model's conversions fail the gate, a stronger model on SIE
gets tools and the failures, and tries to fix the conversion.

The agent decides what to try; the gate (Python, tune half only) decides whether it worked. The
held-out half is never shown to it. It has a fixed budget of gate runs from rules.yaml.
"""

from __future__ import annotations

import json
from typing import Callable

from tailorcut import catalog, sie
from tailorcut.convert import GUIDE, LLM_SCHEMA

SYSTEM = GUIDE + """

You are fixing a conversion that failed the shadow-eval gate. Work like this: read the call site, look at the
disagreements (inputs where the specialist's answer differed from the original model's, with the known right
answer as gold), form a hypothesis (vague option descriptions? wrong text expression? a field the model reads
differently? the wrong model?), then call run_gate with an improved conversion. Each run_gate uses up one of
a small number of attempts, so change something meaningful each time. You may search the model catalog and
try a fallback model. When the gate passes, or you run out of attempts, or you judge the call cannot be
converted safely, call finish with a one-sentence lesson for future conversions of this kind."""


def _tools() -> list[dict]:
    spec_props = {**LLM_SCHEMA["properties"], "model": {"type": "string", "description": "SIE model id; omit for the default"}}
    return [
        {"type": "function", "function": {"name": "read_call_site", "description": "The call site's source, kind, "
         "labels/fields the code uses, the best conversion so far and its gate result.",
         "parameters": {"type": "object", "properties": {}}}},
        {"type": "function", "function": {"name": "run_gate", "description": "Run a conversion on the tune half of "
         "the samples and return agreement, accuracy and the inputs that disagreed. Uses one attempt.",
         "parameters": {"type": "object", "properties": spec_props, "required": ["text_expr", "instructions", "options"]}}},
        {"type": "function", "function": {"name": "search_catalog", "description": "Models on SIE that can do a kind "
         "of job (label, yes_no, extract, rank), with whether they are available.",
         "parameters": {"type": "object", "properties": {"kind": {"type": "string"}}, "required": ["kind"]}}},
        {"type": "function", "function": {"name": "try_fallback_model", "description": "Re-run the best conversion so "
         "far with another model from the catalog. Uses one attempt.",
         "parameters": {"type": "object", "properties": {"model": {"type": "string"}}, "required": ["model"]}}},
        {"type": "function", "function": {"name": "finish", "description": "Stop. Give a one-sentence lesson for "
         "future conversions of this kind.",
         "parameters": {"type": "object", "properties": {"lesson": {"type": "string"}}, "required": ["lesson"]}}},
    ]


def spec_to_raw(spec: dict) -> dict:
    """A spec in the shape the model writes (the inverse of convert.normalize)."""
    raw = {"model": spec.get("model"), "text_expr": spec.get("text", ""), "query_expr": spec.get("query", ""),
           "candidates_expr": spec.get("candidates", ""), "k_expr": spec.get("k") or "",
           "instructions": spec.get("instructions") or spec.get("instruction") or "",
           "options": [{"name": n, "description": d, "reply": (spec.get("reply_as") or {}).get(n, n)}
                       for n, d in (spec.get("options") or {}).items()],
           "positive_option": spec.get("positive") or "",
           "fields": [{"name": n, "description": d, "format": (spec.get("formats") or {}).get(n, "as_written")}
                      for n, d in (spec.get("fields") or {}).items()]}
    return raw


def escalate(model: str, attempts: int, call_site: dict, best: dict,
             evaluate: Callable[[dict], dict], workdir=None, max_turns: int = 14) -> dict:
    """Run the tool loop. `evaluate(raw_spec)` gates a conversion on the tune half and returns
    {"spec", "problems", "gate"}; `best` is {"spec", "gate"} from the first model. Returns the best
    attempt, the lesson and a transcript of tool calls."""
    state = {"best": best, "attempts": 0, "lesson": "", "log": []}
    messages = [{"role": "system", "content": SYSTEM},
                {"role": "user", "content": "This conversion failed the gate. Fix it. Start with read_call_site."}]

    def summary(result: dict) -> dict:
        gate = result.get("gate") or {}
        return {"passed": gate.get("passed"), "agreement": gate.get("agreement"),
                "agreement_forgiving_correct": gate.get("adjusted_agreement"), "threshold": gate.get("threshold"),
                "accuracy_before": gate.get("before_accuracy"), "accuracy_after": gate.get("after_accuracy"),
                "reasons": gate.get("reasons"), "problems": result.get("problems"),
                "disagreements": (gate.get("failures") or [])[:8]}

    def attempt(raw: dict) -> dict:
        state["attempts"] += 1
        result = evaluate(raw)
        gate = result.get("gate")
        if gate and (not state["best"].get("gate") or gate["score"] > state["best"]["gate"]["score"]):
            state["best"] = {"spec": result["spec"], "gate": gate, "by": "escalation"}
        out = summary(result)
        out["attempts_left"] = attempts - state["attempts"]
        return out

    for _ in range(max_turns):
        reply = sie.chat(model, messages, purpose="escalate", tools=_tools(), temperature=0.2)
        messages.append(reply.message)
        if not reply.tool_calls:
            if state["attempts"] >= attempts or (state["best"].get("gate") or {}).get("passed"):
                break
            messages.append({"role": "user", "content": "Use the tools: call run_gate with a fix, or finish."})
            continue
        done = False
        for call in reply.tool_calls:
            try:
                args = json.loads(call["arguments"] or "{}")
            except json.JSONDecodeError:
                args = {}
            name = call["name"]
            if name == "read_call_site":
                result = {**call_site, "best_so_far": spec_to_raw(state["best"]["spec"]),
                          "best_result": summary(state["best"]), "attempts_left": attempts - state["attempts"]}
            elif name == "run_gate":
                if state["attempts"] >= attempts:
                    result = {"error": "no attempts left: call finish"}
                else:
                    raw = {**spec_to_raw(state["best"]["spec"]), **args}
                    result = attempt(raw)
            elif name == "search_catalog":
                result = catalog.candidates(args.get("kind") or call_site.get("kind", ""), workdir)
            elif name == "try_fallback_model":
                if state["attempts"] >= attempts:
                    result = {"error": "no attempts left: call finish"}
                else:
                    raw = {**spec_to_raw(state["best"]["spec"]), "model": args.get("model")}
                    result = attempt(raw)
            elif name == "finish":
                state["lesson"] = (args.get("lesson") or "").strip()
                result, done = {"ok": True}, True
            else:
                result = {"error": f"unknown tool {name}"}
            state["log"].append({"tool": name, "args": args if name != "run_gate" else "(conversion)",
                                 "result": {k: result.get(k) for k in ("passed", "agreement", "problems", "error")}
                                 if isinstance(result, dict) else "(list)"})
            messages.append({"role": "tool", "tool_call_id": call["id"],
                             "content": json.dumps(result, default=str)[:12000]})
        if done:
            break
        if state["attempts"] >= attempts and not done:
            messages.append({"role": "user", "content": "No attempts left. Call finish with your lesson."})
    return {"best": state["best"], "lesson": state["lesson"], "attempts": state["attempts"], "log": state["log"]}
