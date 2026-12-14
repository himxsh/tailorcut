"""Find LLM call sites in a Python codebase and record how their output is used.

How the output is used says more than the prompt does. Code that checks the reply against
{"billing", "bug", ...} is picking a label, whatever the prompt says, and code that indexes
json.loads(reply)["order_date"] is extracting fields. The scanner follows the reply through the
enclosing function and records that evidence; classify.py turns it into a kind.

Pure Python and offline: it parses files with `ast` and never imports or runs them.
"""

from __future__ import annotations

import ast
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

SKIP_DIRS = {".venv", "venv", "node_modules", ".git", "__pycache__", "site-packages", ".tox", "build", "dist",
             ".tailorcut", "_tailorcut"}
TEXT_OPS = {"strip", "lower", "upper", "casefold", "lstrip", "rstrip", "title"}
PREFIX_OPS = {"startswith", "endswith"}
YES_NO_HINT = {"yes", "no", "true", "false", "y", "n"}

# Fields of an SDK reply that describe the protocol, not the model's answer: comparing
# `block.type == "text"` or `finish_reason == "length"` is plumbing, not picking a label.
PROTOCOL_ATTRS = {"type", "finish_reason", "stop_reason", "role", "object", "status", "id", "name", "event",
                  "model", "index", "mime_type", "media_type"}
PROTOCOL_LITERALS = {
    "text", "tool_use", "tool_result", "tool_calls", "function_call", "refusal", "length", "stop", "end_turn",
    "max_tokens", "stop_sequence", "content_filter", "message_start", "message_delta", "message_stop",
    "content_block_start", "content_block_delta", "content_block_stop", "text_delta", "input_json_delta",
    "thinking", "thinking_delta", "redacted_thinking", "signature_delta", "system", "user", "assistant", "tool",
    "image", "image_url", "model_context_window_exceeded", "[done]", "error", "completed", "in_progress",
}


def _label_like(text: str) -> bool:
    """Could this string be one answer out of a fixed set (a label), rather than markup or a prefix?"""
    t = text.strip()
    if not t or t.lower() in PROTOCOL_LITERALS or t.endswith((":", "：")):
        return False
    if any(mark in t for mark in ("<", ">", "{", "}", "://", "data:", "\\")):
        return False
    return any(ch.isalnum() for ch in t)


def _protocol_side(node: ast.AST) -> bool:
    """`x.type`, `x.finish_reason`, `x["type"]`, `getattr(x, "type")`: a protocol field of the reply."""
    if isinstance(node, ast.Attribute):
        return node.attr in PROTOCOL_ATTRS
    if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant):
        return node.slice.value in PROTOCOL_ATTRS
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "getattr" and len(node.args) >= 2:
        key = node.args[1]
        return isinstance(key, ast.Constant) and key.value in PROTOCOL_ATTRS
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get" and node.args:
        key = node.args[0]
        return isinstance(key, ast.Constant) and key.value in PROTOCOL_ATTRS
    return False


@dataclass
class Usage:
    """What the code around a call does with the reply."""

    text_ops: list[str] = field(default_factory=list)  # .strip(), .lower(), ...
    compared_literals: list[str] = field(default_factory=list)  # strings the reply is compared to
    json_parsed: bool = False  # json.loads(reply)
    json_keys: list[str] = field(default_factory=list)  # data["k"] / data.get("k")
    json_iterated: bool = False  # for x in data / [.. for x in data] / data[:k]
    embedding_access: bool = False  # .embedding on the reply's items
    returned: bool = False  # the reply (or text derived from it) is returned
    evidence: list[str] = field(default_factory=list)  # human-readable notes, in source order


@dataclass
class CallSite:
    id: str
    file: str
    line: int
    end_line: int
    function: str | None
    api: str  # chat | embed
    sdk_call: str  # the call's source, e.g. llm.openai_client().chat.completions.create
    model: str | None
    prompt: str  # every message's content, rendered with {expr} placeholders
    system: str | None
    response_format: str | None  # json_object | json_schema | None
    schema_fields: list[str]
    usage: Usage
    col: int = 0  # UTF-8 byte offsets of the call expression on its first and last line (from ast)
    end_col: int = 0
    params: list[str] = field(default_factory=list)  # the enclosing function's parameter names
    func_line: int = 0  # the enclosing function's first and last line, decorators included
    func_end_line: int = 0
    via: str = "sdk"  # sdk | langchain | http | wrapper: how the model is reached
    shape: str | None = None  # the reply's shape when it is not the SDK's own: text | message | parsed | http
    wrapper: str | None = None  # for via == "wrapper": the id of the call site inside the wrapper function

    def to_dict(self) -> dict:
        return asdict(self)


# ---------------------------------------------------------------- rendering prompts


def render(node: ast.AST | None, consts: dict[str, list[str] | str] | None = None) -> str:
    """Render a prompt expression as text, with {expr} where values are filled in at runtime."""
    if node is None:
        return ""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        parts = []
        for value in node.values:
            if isinstance(value, ast.Constant):
                parts.append(str(value.value))
            elif isinstance(value, ast.FormattedValue):
                parts.append("{" + ast.unparse(value.value) + "}")
        return "".join(parts)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return render(node.left, consts) + render(node.right, consts)
    if isinstance(node, ast.Name) and consts and isinstance(consts.get(node.id), str):
        return consts[node.id]  # type: ignore[return-value]
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "format"
            and isinstance(node.func.value, ast.Name) and consts and isinstance(consts.get(node.func.value.id), str)):
        # TEMPLATE.format(q=...): the template, with each slot showing what fills it
        values = {k.arg: ast.unparse(k.value) for k in node.keywords if k.arg}
        return re.sub(r"(?<!\{)\{(\w+)\}(?!\})", lambda m: "{" + values.get(m.group(1), m.group(1)) + "}",
                      consts[node.func.value.id])  # type: ignore[arg-type]
    return "{" + ast.unparse(node) + "}"


def _messages(node: ast.AST | None) -> list[tuple[str, ast.AST]]:
    """(role, content node) for a literal messages=[{...}, ...] list."""
    out = []
    if isinstance(node, (ast.List, ast.Tuple)):
        for item in node.elts:
            if not isinstance(item, ast.Dict):
                continue
            entry = {
                k.value: v
                for k, v in zip(item.keys, item.values)
                if isinstance(k, ast.Constant) and isinstance(k.value, str)
            }
            role = entry.get("role")
            role_name = role.value if isinstance(role, ast.Constant) else "user"
            if "content" in entry:
                out.append((str(role_name), entry["content"]))
    return out


# ---------------------------------------------------------------- module constants


def module_constants(tree: ast.Module) -> dict[str, list[str] | str]:
    """Module-level NAME = {"a", "b"} / ["a", "b"] / frozenset({...}) / "text"."""
    consts: dict[str, list[str] | str] = {}
    for stmt in tree.body:
        if not isinstance(stmt, (ast.Assign, ast.AnnAssign)):
            continue
        targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
        value = stmt.value
        if value is None:
            continue
        strings = _string_collection(value)
        for target in targets:
            if isinstance(target, ast.Name):
                if strings is not None:
                    consts[target.id] = strings
                    if isinstance(value, ast.Dict):
                        consts["__dict__:" + target.id] = strings
                elif isinstance(value, ast.Constant) and isinstance(value.value, str):
                    consts[target.id] = value.value
    return consts


def _string_collection(node: ast.AST) -> list[str] | None:
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in {"frozenset", "set", "tuple", "list"}:
        return _string_collection(node.args[0]) if node.args else None
    if isinstance(node, (ast.Set, ast.List, ast.Tuple)):
        values = [e.value for e in node.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)]
        return values if values and len(values) == len(node.elts) else None
    if isinstance(node, ast.Dict):
        keys = [k.value for k in node.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)]
        return keys if keys and len(keys) == len(node.keys) else None
    return None


def _mapping_keys(node: ast.AST, consts: dict) -> list[str]:
    """Label-like keys of a literal dict, or of a module-level dict constant."""
    keys: list[str] | None = None
    if isinstance(node, ast.Dict):
        keys = _string_collection(node)
    elif isinstance(node, ast.Name) and isinstance(consts.get("__dict__:" + node.id), list):
        keys = consts["__dict__:" + node.id]
    return [k for k in keys or [] if _label_like(k)]


# ---------------------------------------------------------------- following the reply


def _names_in(node: ast.AST) -> set[str]:
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}


def _is_json_loads(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, (ast.Attribute, ast.Name))
        and ast.unparse(node.func) in {"json.loads", "loads", "orjson.loads", "ujson.loads"}
    )


def _target_names(target: ast.AST) -> list[str]:
    return [n.id for n in ast.walk(target) if isinstance(n, ast.Name)]


def _taint(func: ast.AST, call: ast.Call, parents: dict[ast.AST, ast.AST]) -> tuple[set[str], set[str], bool]:
    """Names in `func` holding the reply (or values derived from it), names holding parsed JSON,
    and whether the reply itself is returned directly from the call's statement."""
    tainted: set[str] = set()
    json_names: set[str] = set()
    returned_direct = False

    # The statement that contains the call seeds the taint.
    node: ast.AST = call
    while node in parents and not isinstance(node, ast.stmt):
        node = parents[node]
    stmt = node
    if isinstance(stmt, (ast.Assign, ast.AnnAssign)):
        targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
        names = [n for t in targets for n in _target_names(t)]
        tainted.update(names)
        if any(_is_json_loads(n) for n in ast.walk(stmt.value) if n is not None):
            json_names.update(names)
    elif isinstance(stmt, ast.Return):
        returned_direct = True

    # Spread to everything assigned from a tainted value, until nothing changes.
    changed = True
    while changed:
        changed = False
        for n in ast.walk(func):
            sources: list[tuple[list[str], ast.AST]] = []
            if isinstance(n, ast.Assign):
                sources.append(([x for t in n.targets for x in _target_names(t)], n.value))
            elif isinstance(n, (ast.AnnAssign, ast.AugAssign)) and n.value is not None:
                sources.append((_target_names(n.target), n.value))
            elif isinstance(n, (ast.For, ast.comprehension)):
                sources.append((_target_names(n.target), n.iter))
            elif isinstance(n, ast.NamedExpr):
                sources.append((_target_names(n.target), n.value))
            for targets, value in sources:
                if not (_names_in(value) & tainted):
                    continue
                parsed = _is_json_loads(value) or bool(_names_in(value) & json_names and not isinstance(n, (ast.For, ast.comprehension)))
                for t in targets:
                    if t not in tainted:
                        tainted.add(t)
                        changed = True
                    if parsed and t not in json_names:
                        json_names.add(t)
                        changed = True
    return tainted, json_names, returned_direct


def analyse_usage(func: ast.AST, call: ast.Call, parents: dict[ast.AST, ast.AST], consts: dict) -> Usage:
    usage = Usage()
    tainted, json_names, returned_direct = _taint(func, call, parents)
    usage.json_parsed = bool(json_names)
    if usage.json_parsed:
        usage.evidence.append("reply is parsed with json.loads")
    if returned_direct:
        usage.returned = True
        usage.evidence.append("reply is returned straight from the call")

    def touches(node: ast.AST) -> bool:
        return bool(_names_in(node) & tainted) or any(n is call for n in ast.walk(node))

    # Loop variables that range over literal strings: `for key in ("a", "b")` or a comprehension over
    # them, so `data.get(key)` / `data[key]` reads those keys.
    loop_keys: dict[str, list[str]] = {}
    for n in ast.walk(func):
        if isinstance(n, (ast.For, ast.comprehension)) and isinstance(n.target, ast.Name):
            found = _string_collection(n.iter)
            if found is None and isinstance(n.iter, ast.Name) and isinstance(consts.get(n.iter.id), list):
                found = consts[n.iter.id]
            if found:
                loop_keys[n.target.id] = found

    def keys_of(node: ast.AST) -> list[str]:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return [node.value]
        if isinstance(node, ast.Name):
            return loop_keys.get(node.id, [])
        return []

    seen_literals: list[str] = []
    for n in sorted(
        (x for x in ast.walk(func) if hasattr(x, "lineno")),
        key=lambda x: (x.lineno, x.col_offset),
    ):
        if isinstance(n, ast.Compare):
            sides = [n.left, *n.comparators]
            if not any(touches(s) for s in sides):
                continue
            if any(touches(s) and _protocol_side(s) for s in sides):
                continue  # block.type == "text", finish_reason == "length": plumbing, not an answer
            if all(isinstance(op, (ast.NotEq, ast.IsNot)) for op in n.ops):
                continue  # reply != "x": a guard against one bad value, not a choice among labels
            if (len(n.ops) == 1 and isinstance(n.ops[0], (ast.In, ast.NotIn)) and isinstance(n.left, ast.Constant)
                    and isinstance(n.left.value, str)):
                right = n.comparators[0]
                if isinstance(right, ast.Name) and right.id in json_names:
                    if n.left.value not in usage.json_keys:
                        usage.json_keys.append(n.left.value)  # "segments" in parsed: a key test
                    continue
                if isinstance(n.ops[0], ast.NotIn) and n.left.value.strip().lower() not in YES_NO_HINT:
                    continue  # "[image]" not in reply: a guard, not a label
            for side in sides:
                if touches(side):
                    continue
                literal: list[str] | None = None
                if isinstance(side, ast.Constant) and isinstance(side.value, str):
                    literal = [side.value]
                elif (found := _string_collection(side)) is not None:
                    literal = found
                elif isinstance(side, ast.Name) and isinstance(consts.get(side.id), list):
                    literal = consts[side.id]
                    usage.evidence.append(f"reply is checked against {side.id} = {sorted(literal)}")
                if literal:
                    literal = [x for x in literal if _label_like(x)]
                if literal:
                    seen_literals.extend(literal)
                    if not isinstance(side, ast.Name):
                        usage.evidence.append(f"reply is compared with {sorted(set(literal))}")

        elif isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "get" and n.args \
                and not touches(n.func.value) and touches(n.args[0]) and (keys := _mapping_keys(n.func.value, consts)):
            seen_literals.extend(keys)
            usage.evidence.append(f"reply is looked up in a mapping with keys {sorted(keys)}")

        elif isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and touches(n.func.value):
            attr = n.func.attr
            if attr in TEXT_OPS and attr not in usage.text_ops:
                usage.text_ops.append(attr)
            elif attr in PREFIX_OPS:
                strs = [a.value for a in n.args if isinstance(a, ast.Constant) and isinstance(a.value, str)
                        and _label_like(a.value)]
                if strs and not _protocol_side(n.func.value):
                    seen_literals.extend(strs)
                    usage.evidence.append(f"reply is checked with .{attr}({', '.join(map(repr, strs))})")
            elif attr == "get" and _names_in(n.func.value) & json_names and n.args:
                for key in keys_of(n.args[0]):
                    if key not in usage.json_keys:
                        usage.json_keys.append(key)

        elif isinstance(n, ast.Subscript) and not touches(n.value) and touches(n.slice) \
                and (keys := _mapping_keys(n.value, consts)):
            seen_literals.extend(keys)
            usage.evidence.append(f"reply is looked up in a mapping with keys {sorted(keys)}")

        elif isinstance(n, ast.Subscript) and _names_in(n.value) & json_names:
            key = n.slice
            if keys_of(key):
                for k in keys_of(key):
                    if k not in usage.json_keys:
                        usage.json_keys.append(k)
            elif isinstance(key, ast.Slice) or (isinstance(key, ast.Constant) and isinstance(key.value, int)):
                usage.json_iterated = True

        elif isinstance(n, (ast.For, ast.comprehension)) and _names_in(n.iter) & json_names:
            usage.json_iterated = True

        elif isinstance(n, ast.Attribute) and n.attr == "embedding" and touches(n.value):
            usage.embedding_access = True

        elif isinstance(n, ast.Return) and n.value is not None and touches(n.value):
            # Returning text derived from the reply (not a label it was checked against).
            if not usage.returned:
                usage.evidence.append(f"reply text is returned (line {n.lineno})")
            usage.returned = True

    usage.compared_literals = list(dict.fromkeys(seen_literals))
    if usage.json_keys:
        usage.evidence.append(f"parsed reply is read by key: {usage.json_keys}")
    if usage.json_iterated:
        usage.evidence.append("parsed reply is used as a list (iterated or sliced)")
    if usage.text_ops:
        usage.evidence.append(f"reply text is normalised with {', '.join('.' + op + '()' for op in usage.text_ops)}")
    if usage.embedding_access:
        usage.evidence.append("reply's .embedding vectors are read")
    return usage


# ---------------------------------------------------------------- finding calls


def _match_api(sdk_call: str, patterns: dict[str, list[str]]) -> str | None:
    for api, suffixes in patterns.items():
        if any(sdk_call.endswith(s) for s in suffixes):
            return api
    return None


def _kwarg(call: ast.Call, name: str) -> ast.AST | None:
    for kw in call.keywords:
        if kw.arg == name:
            return kw.value
    return None


def _resolve_local(func: ast.AST | None, node: ast.AST | None) -> ast.AST | None:
    """messages=msgs → the literal assigned to msgs in the same function, if there is one."""
    if func is None or not isinstance(node, ast.Name):
        return node
    for n in ast.walk(func):
        if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == node.id for t in n.targets):
            return n.value
    return node


def _response_format(call: ast.Call) -> tuple[str | None, list[str]]:
    node = _kwarg(call, "response_format")
    if not isinstance(node, ast.Dict):
        return None, []
    entry = {k.value: v for k, v in zip(node.keys, node.values) if isinstance(k, ast.Constant)}
    kind = entry.get("type")
    kind_name = kind.value if isinstance(kind, ast.Constant) else None
    fields: list[str] = []
    for n in ast.walk(node):  # properties of any json_schema, at any depth
        if isinstance(n, ast.Dict):
            for k, v in zip(n.keys, n.values):
                if isinstance(k, ast.Constant) and k.value == "properties" and isinstance(v, ast.Dict):
                    fields += [pk.value for pk in v.keys if isinstance(pk, ast.Constant) and isinstance(pk.value, str)]
    return kind_name, fields


def _params(func: ast.AST | None) -> list[str]:
    if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return []
    a = func.args
    names = [p.arg for p in [*a.posonlyargs, *a.args, *a.kwonlyargs]]
    names += [p.arg for p in (a.vararg, a.kwarg) if p is not None]
    return names


# ---------------------------------------------------------------- LangChain, raw HTTP and wrappers

LC_MODEL = re.compile(r"(^|\.)(Chat[A-Z]\w*|AzureChatOpenAI|init_chat_model|OpenAI|Ollama|Anthropic)$")
LC_PROMPT = re.compile(r"(^|\.)(PromptTemplate|ChatPromptTemplate)(\.from_template|\.from_messages)?$")
LC_TEXT_PARSERS = {"StrOutputParser"}
LC_JSON_PARSERS = {"JsonOutputParser", "SimpleJsonOutputParser", "StructuredOutputParser", "PydanticOutputParser",
                   "JsonOutputKeyToolsParser", "PydanticToolsParser", "CommaSeparatedListOutputParser"}
HTTP_POST = re.compile(r"(^|\.)(post|request)$")
HTTP_CHAT_URL = re.compile(r"chat/completions|/v1/messages|/api/chat\b|/api/generate\b|:generateContent")
HTTP_REPLY_KEYS = {"choices", "message", "content", "text", "output", "candidates", "parts", "response", "data"}


def _resolve(func: ast.AST | None, tree: ast.Module, node: ast.AST | None) -> ast.AST | None:
    """A name → the value assigned to it in the function, else at module level, else a parameter's default."""
    if not isinstance(node, ast.Name):
        return node
    got = _resolve_local(func, node)
    if got is not node:
        return got
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign) and any(isinstance(t, ast.Name) and t.id == node.id for t in stmt.targets):
            return stmt.value
    if isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
        a = func.args
        pos = [*a.posonlyargs, *a.args]
        for arg, default in zip(pos[len(pos) - len(a.defaults):], a.defaults):
            if arg.arg == node.id:
                return default
        for arg, default in zip(a.kwonlyargs, a.kw_defaults):
            if arg.arg == node.id and default is not None:
                return default
    return node


def _flatten_pipe(node: ast.AST) -> list[ast.AST]:
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        return _flatten_pipe(node.left) + _flatten_pipe(node.right)
    return [node]


def _callee(node: ast.AST | None) -> str:
    return ast.unparse(node.func) if isinstance(node, ast.Call) else ""


def _is_lc_model(node: ast.AST, func, tree) -> bool:
    """A chat model in a LangChain chain: ChatOpenAI(...) or a name/attribute that holds one (self.llm)."""
    got = _resolve(func, tree, node)
    if isinstance(got, ast.Call) and LC_MODEL.search(_callee(got)):
        return True
    if isinstance(got, ast.Call) and isinstance(got.func, ast.Attribute) and got.func.attr in {
            "with_structured_output", "bind", "bind_tools", "with_config", "with_retry"}:
        return _is_lc_model(got.func.value, func, tree)
    text = ast.unparse(node).lower()
    return isinstance(node, (ast.Name, ast.Attribute)) and any(w in text.rsplit(".", 1)[-1] for w in ("llm", "model", "chat"))


def _lc_prompt(node: ast.AST, func, tree, consts) -> str | None:
    got = _resolve(func, tree, node)
    if not (isinstance(got, ast.Call) and LC_PROMPT.search(_callee(got))):
        return None
    template = _kwarg(got, "template") or (got.args[0] if got.args else None) or _kwarg(got, "messages")
    template = _resolve(func, tree, template)
    if isinstance(template, (ast.List, ast.Tuple)):  # from_messages([("system", "..."), ("human", "...")])
        parts = []
        for m in template.elts:
            if isinstance(m, ast.Tuple) and len(m.elts) == 2:
                parts.append(render(_resolve(func, tree, m.elts[1]), consts))
            elif isinstance(m, ast.Call) and (m.args or _kwarg(m, "content")):  # SystemMessage("...") / (content=...)
                parts.append(render(_resolve(func, tree, m.args[0] if m.args else _kwarg(m, "content")), consts))
        return "\n---\n".join(p for p in parts if p)
    return render(template, consts) if template is not None else None


def _fill(template: str, values: dict[str, str]) -> str:
    """Prompt-template slots {key} → {the expression passed for key}, as f-string placeholders read."""
    return re.sub(r"(?<!\{)\{(\w+)\}(?!\})", lambda m: "{" + values.get(m.group(1), m.group(1)) + "}", template)


def _langchain(call: ast.Call, func, tree, consts) -> tuple[str, str, str | None] | None:
    """(prompt, reply shape, system) for chain.invoke(...) / llm.invoke(...), or None if this is not one."""
    if not (isinstance(call.func, ast.Attribute) and call.func.attr in {"invoke", "ainvoke"}):
        return None
    target = _resolve(func, tree, call.func.value)
    arg = call.args[0] if call.args else _kwarg(call, "input")
    if isinstance(target, ast.BinOp) and isinstance(target.op, ast.BitOr):
        parts = _flatten_pipe(target)
        if not any(_is_lc_model(x, func, tree) for x in parts[1:]):
            return None
        prompt = _lc_prompt(parts[0], func, tree, consts)
        if prompt is None:
            return None
        last = _callee(_resolve(func, tree, parts[-1])).split(".")[0]
        shape = "text" if last in LC_TEXT_PARSERS else "parsed" if last in LC_JSON_PARSERS else "message"
        values = {}
        resolved_arg = _resolve(func, tree, arg)
        if isinstance(resolved_arg, ast.Dict):
            values = {k.value: ast.unparse(v) for k, v in zip(resolved_arg.keys, resolved_arg.values)
                      if isinstance(k, ast.Constant) and isinstance(k.value, str)}
        return _fill(prompt, values), shape, None
    if isinstance(target, ast.Call) and LC_MODEL.search(_callee(target)) and arg is not None:
        resolved_arg = _resolve(func, tree, arg)
        if isinstance(resolved_arg, (ast.List, ast.Tuple)):
            def body(m):  # SystemMessage("..."), HumanMessage(content=...), ("human", "...") or a plain string
                if isinstance(m, ast.Call):
                    return m.args[0] if m.args else _kwarg(m, "content")
                return m.elts[1] if isinstance(m, ast.Tuple) and len(m.elts) == 2 else m
            texts = [render(_resolve(func, tree, body(m)), consts) for m in resolved_arg.elts]
            return "\n---\n".join(texts), "message", None
        return render(resolved_arg, consts), "message", None
    return None


def _http(call: ast.Call, func, tree, consts) -> tuple[str, str | None] | None:
    """(prompt, system) for requests.post(url, json={...messages...}) and the like, or None."""
    name = _callee(call)
    if not HTTP_POST.search(name):
        return None
    args = list(call.args)
    if name.endswith("request") and args:
        args = args[1:]  # requests.request("POST", url, ...)
    url = _resolve(func, tree, _kwarg(call, "url") or (args[0] if args else None))
    url_text = render(url, consts) if url is not None else ""
    payload = _resolve(func, tree, _kwarg(call, "json") or _kwarg(call, "data"))
    payload_keys: dict[str, ast.AST] = {}
    if isinstance(payload, ast.Dict):
        payload_keys = {k.value: v for k, v in zip(payload.keys, payload.values)
                        if isinstance(k, ast.Constant) and isinstance(k.value, str)}
    if not (HTTP_CHAT_URL.search(url_text) or ("messages" in payload_keys and "model" in payload_keys)):
        return None
    system, parts = None, []
    for role, content in _messages(_resolve(func, tree, payload_keys.get("messages"))):
        text = render(_resolve(func, tree, content), consts)
        if role == "system" and system is None:
            system = text
        else:
            parts.append(text)
    if not parts and "prompt" in payload_keys:
        parts.append(render(_resolve(func, tree, payload_keys["prompt"]), consts))
    return "\n---\n".join(parts), system


def _enclosing(node: ast.AST, parents: dict) -> ast.AST | None:
    func: ast.AST | None = node
    while func in parents and not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
        func = parents[func]
    return func if isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)) else None


def _returns_call_itself(func: ast.AST, line: int) -> bool:
    for n in ast.walk(func):
        if isinstance(n, ast.Return) and n.value is not None:
            inner = n.value.value if isinstance(n.value, ast.Await) else n.value
            if isinstance(inner, ast.Call) and inner.lineno == line:
                return True
    return False


def is_wrapper(site: CallSite) -> bool:
    """A small function that sends its own argument as the prompt and hands back the reply."""
    if not site.function or not site.usage.returned or site.api != "chat" or site.via == "wrapper":
        return False
    if site.usage.compared_literals or site.usage.json_keys:
        return False  # it already decides something itself: the callers see a decision, not a reply
    text = (site.prompt or "") + (site.system or "")
    return any(re.search(r"\{" + re.escape(p) + r"\}", text) for p in site.params if p not in ("self", "cls"))


def _wrapper_shape(site: CallSite, func: ast.AST) -> str:
    if site.usage.json_parsed:
        return "parsed"
    if site.shape in ("parsed", "http"):
        return site.shape
    if _returns_call_itself(func, site.line):
        return site.shape or "sdk:" + site.sdk_call
    return "text"


def wrapper_callers(tree: ast.Module, rel_path: str, wrappers: list[tuple[CallSite, str]], consts: dict,
                    parents: dict | None = None) -> list[CallSite]:
    """Call sites of wrapper functions: `ask(model, prompt)` where ask() wraps chat.completions.create.

    wrappers: (the call site inside the wrapper, the reply shape the wrapper returns). Each caller becomes a
    call site of its own, with the wrapper's prompt filled in from the caller's arguments and the caller's use
    of the reply analysed, so a wrapper used for labels in one place and for prose in another is told apart."""
    parents = parents or {c: p for p in ast.walk(tree) for c in ast.iter_child_nodes(p)}
    by_name = {w.function: (w, shape) for w, shape in wrappers}
    out: list[CallSite] = []
    for call in (n for n in ast.walk(tree) if isinstance(n, ast.Call)):
        f = call.func
        name = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) and \
            isinstance(f.value, ast.Name) and f.value.id in ("self", "cls") else None
        if name not in by_name:
            continue
        wrapped, shape = by_name[name]
        func = _enclosing(call, parents)
        if func is None or (func.name == name and wrapped.file == rel_path):
            continue  # recursion, or the wrapper's own body
        params = [p for p in wrapped.params if p not in ("self", "cls")]
        values = {p: ast.unparse(a) for p, a in zip(params, call.args) if not isinstance(a, ast.Starred)}
        values.update({k.arg: ast.unparse(k.value) for k in call.keywords if k.arg})
        resolved = {p: render(_resolve(func, tree, ast.parse(v, mode="eval").body), consts) for p, v in values.items()}
        prompt = re.sub(r"\{(\w+)\}", lambda m: resolved.get(m.group(1), m.group(0)), wrapped.prompt or "")
        system = re.sub(r"\{(\w+)\}", lambda m: resolved.get(m.group(1), m.group(0)), wrapped.system) \
            if wrapped.system else None
        out.append(CallSite(
            id=f"{rel_path}::{func.name}:{call.lineno}", file=rel_path, line=call.lineno,
            end_line=call.end_lineno or call.lineno, function=func.name, api="chat", sdk_call=ast.unparse(call.func),
            model=wrapped.model, prompt=prompt, system=system, response_format=wrapped.response_format,
            schema_fields=wrapped.schema_fields, usage=analyse_usage(func, call, parents, consts),
            col=call.col_offset, end_col=call.end_col_offset or 0, params=_params(func),
            func_line=min([func.lineno, *(d.lineno for d in func.decorator_list)]),
            func_end_line=func.end_lineno or func.lineno, via="wrapper", shape=shape, wrapper=wrapped.id))
    return out


def scan_source(source: str, rel_path: str, patterns: dict[str, list[str]],
                imported_wrappers: list[tuple[CallSite, str]] | None = None) -> list[CallSite]:
    """Every LLM call site in one file: SDK calls, LangChain chains, raw HTTP calls to chat endpoints, and the
    callers of wrapper functions defined here (or, given imported_wrappers, imported from elsewhere)."""
    tree = ast.parse(source)
    parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
    consts = module_constants(tree)
    sites = _direct_sites(tree, parents, consts, rel_path, patterns)
    funcs = {n.name: n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    local = [(w, _wrapper_shape(w, funcs[w.function])) for w in sites if is_wrapper(w) and w.function in funcs]
    sites += wrapper_callers(tree, rel_path, local + list(imported_wrappers or []), consts, parents)
    return sorted(sites, key=lambda s: (s.line, s.col))


def _direct_sites(tree, parents, consts, rel_path, patterns) -> list[CallSite]:
    sites: list[CallSite] = []

    for call in (n for n in ast.walk(tree) if isinstance(n, ast.Call)):
        sdk_call = ast.unparse(call.func)
        api = _match_api(sdk_call, patterns)
        func = _enclosing(call, parents)
        func_name = func.name if func else None
        via, shape = "sdk", None
        prompt_parts: list[str] = []
        system = None
        if api is not None:
            messages = _messages(_resolve_local(func, _kwarg(call, "messages")))
            system_node = _kwarg(call, "system") or _kwarg(call, "instructions")
            system = render(system_node, consts) if system_node is not None else None
            for role, content in messages:
                if role == "system" and system is None:
                    system = render(content, consts)
                else:
                    prompt_parts.append(render(content, consts))
            if not prompt_parts and (inp := _kwarg(call, "input")) is not None:
                prompt_parts.append(render(_resolve_local(func, inp), consts))
        elif (lc := _langchain(call, func, tree, consts)) is not None:
            api, via, shape = "chat", "langchain", lc[1]
            prompt_parts, system = [lc[0]], lc[2]
        elif (hp := _http(call, func, tree, consts)) is not None:
            api, via, shape = "chat", "http", "http"
            prompt_parts, system = [hp[0]], hp[1]
        else:
            continue
        model_node = _kwarg(call, "model")
        rf_kind, rf_fields = _response_format(call)

        usage = analyse_usage(func, call, parents, consts) if func else Usage()
        if via == "http":  # the JSON envelope (choices/message/content) is plumbing, not fields the app reads
            usage.json_keys = [k for k in usage.json_keys if k not in HTTP_REPLY_KEYS]
            usage.compared_literals = [x for x in usage.compared_literals if x.lower() not in HTTP_REPLY_KEYS]
        if shape == "parsed" and not usage.json_parsed:
            usage.json_parsed = True
            usage.evidence.append("reply goes through a LangChain JSON/structured output parser")
        sites.append(
            CallSite(
                id=f"{rel_path}::{func_name or '<module>'}:{call.lineno}",
                file=rel_path,
                line=call.lineno,
                end_line=call.end_lineno or call.lineno,
                function=func_name,
                api=api,
                sdk_call=sdk_call,
                model=ast.unparse(model_node) if model_node is not None else None,
                prompt="\n---\n".join(prompt_parts),
                system=system,
                response_format=rf_kind,
                schema_fields=rf_fields,
                usage=usage,
                col=call.col_offset,
                end_col=call.end_col_offset or 0,
                params=_params(func),
                func_line=min([func.lineno, *(d.lineno for d in func.decorator_list)]) if func else 0,
                func_end_line=(func.end_lineno or func.lineno) if func else 0,
                via=via,
                shape=shape,
            )
        )
    return sites


def scan_path(root: Path, patterns: dict[str, list[str]]) -> tuple[list[CallSite], list[str]]:
    """Scan every .py file under root. Returns the call sites and any files that failed to parse."""
    root = root.resolve()
    files = [root] if root.is_file() else sorted(p for p in root.rglob("*.py") if not (set(p.relative_to(root).parts) & SKIP_DIRS))
    sites: list[CallSite] = []
    errors: list[str] = []
    sources: dict[str, str] = {}
    for path in files:
        rel = path.name if root.is_file() else str(path.relative_to(root))
        try:
            sources[rel] = path.read_text(encoding="utf-8")
            sites += scan_source(sources[rel], rel, patterns)
        except (SyntaxError, UnicodeDecodeError) as exc:
            errors.append(f"{rel}: {exc.__class__.__name__}: {exc}")
            sources.pop(rel, None)
    sites += _imported_wrapper_callers(sources, sites)
    return sites, errors


def _imported_wrapper_callers(sources: dict[str, str], sites: list[CallSite]) -> list[CallSite]:
    """Callers in other files of module-level wrapper functions: `from app.llm import ask` ... `ask(...)`."""
    wrappers: dict[str, list[tuple[CallSite, str, str]]] = {}  # function name → (site, shape, module path)
    for w in sites:
        if not is_wrapper(w) or w.file not in sources:
            continue
        tree = ast.parse(sources[w.file])
        top = {n.name: n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        if w.function in top:
            module = w.file[:-3].replace("/", ".").removesuffix(".__init__")
            wrappers.setdefault(w.function, []).append((w, _wrapper_shape(w, top[w.function]), module))
    out: list[CallSite] = []
    for rel, src in sources.items():
        if not any(name in src for name in wrappers):
            continue
        tree = ast.parse(src)
        found: list[tuple[CallSite, str]] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                for alias in node.names:
                    for w, shape, module in wrappers.get(alias.name, []):
                        if w.file != rel and alias.asname is None and (
                                module == node.module or module.endswith("." + node.module)
                                or module.endswith("." + node.module.split(".")[-1])
                                or node.module.endswith(module.split(".")[-1])):
                            found.append((w, shape))
        if found:
            consts = module_constants(tree)
            out += wrapper_callers(tree, rel, found, consts)
    return out
