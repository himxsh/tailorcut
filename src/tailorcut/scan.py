"""Find LLM call sites in a Python codebase and record how their output is used.

How the output is used says more than the prompt does. Code that checks the reply against
{"billing", "bug", ...} is picking a label, whatever the prompt says, and code that indexes
json.loads(reply)["order_date"] is extracting fields. The scanner follows the reply through the
enclosing function and records that evidence; classify.py turns it into a kind.

Pure Python and offline: it parses files with `ast` and never imports or runs them.
"""

from __future__ import annotations

import ast
from dataclasses import asdict, dataclass, field
from pathlib import Path

SKIP_DIRS = {".venv", "venv", "node_modules", ".git", "__pycache__", "site-packages", ".tox", "build", "dist",
             ".tailorcut", "_tailorcut"}
TEXT_OPS = {"strip", "lower", "upper", "casefold", "lstrip", "rstrip", "title"}
PREFIX_OPS = {"startswith", "endswith"}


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

    seen_literals: list[str] = []
    for n in sorted(
        (x for x in ast.walk(func) if hasattr(x, "lineno")),
        key=lambda x: (x.lineno, x.col_offset),
    ):
        if isinstance(n, ast.Compare):
            sides = [n.left, *n.comparators]
            if not any(touches(s) for s in sides):
                continue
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
                    seen_literals.extend(literal)
                    if not isinstance(side, ast.Name):
                        usage.evidence.append(f"reply is compared with {sorted(set(literal))}")

        elif isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and touches(n.func.value):
            attr = n.func.attr
            if attr in TEXT_OPS and attr not in usage.text_ops:
                usage.text_ops.append(attr)
            elif attr in PREFIX_OPS:
                strs = [a.value for a in n.args if isinstance(a, ast.Constant) and isinstance(a.value, str)]
                if strs:
                    seen_literals.extend(strs)
                    usage.evidence.append(f"reply is checked with .{attr}({', '.join(map(repr, strs))})")
            elif attr == "get" and _names_in(n.func.value) & json_names and n.args:
                key = n.args[0]
                if isinstance(key, ast.Constant) and isinstance(key.value, str) and key.value not in usage.json_keys:
                    usage.json_keys.append(key.value)

        elif isinstance(n, ast.Subscript) and _names_in(n.value) & json_names:
            key = n.slice
            if isinstance(key, ast.Constant) and isinstance(key.value, str):
                if key.value not in usage.json_keys:
                    usage.json_keys.append(key.value)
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


def scan_source(source: str, rel_path: str, patterns: dict[str, list[str]]) -> list[CallSite]:
    tree = ast.parse(source)
    parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
    consts = module_constants(tree)
    sites: list[CallSite] = []

    for call in (n for n in ast.walk(tree) if isinstance(n, ast.Call)):
        sdk_call = ast.unparse(call.func)
        api = _match_api(sdk_call, patterns)
        if api is None:
            continue
        func: ast.AST | None = call
        while func in parents and not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
            func = parents[func]
        func = func if isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)) else None
        func_name = func.name if func else None

        messages = _messages(_resolve_local(func, _kwarg(call, "messages")))
        system_node = _kwarg(call, "system") or _kwarg(call, "instructions")
        system = render(system_node, consts) if system_node is not None else None
        prompt_parts = []
        for role, content in messages:
            if role == "system" and system is None:
                system = render(content, consts)
            else:
                prompt_parts.append(render(content, consts))
        if not prompt_parts and (inp := _kwarg(call, "input")) is not None:
            prompt_parts.append(render(_resolve_local(func, inp), consts))
        model_node = _kwarg(call, "model")
        rf_kind, rf_fields = _response_format(call)

        usage = analyse_usage(func, call, parents, consts) if func else Usage()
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
            )
        )
    return sorted(sites, key=lambda s: s.line)


def scan_path(root: Path, patterns: dict[str, list[str]]) -> tuple[list[CallSite], list[str]]:
    """Scan every .py file under root. Returns the call sites and any files that failed to parse."""
    root = root.resolve()
    files = [root] if root.is_file() else sorted(p for p in root.rglob("*.py") if not (set(p.relative_to(root).parts) & SKIP_DIRS))
    sites: list[CallSite] = []
    errors: list[str] = []
    for path in files:
        rel = path.name if root.is_file() else str(path.relative_to(root))
        try:
            sites += scan_source(path.read_text(encoding="utf-8"), rel, patterns)
        except (SyntaxError, UnicodeDecodeError) as exc:
            errors.append(f"{rel}: {exc.__class__.__name__}: {exc}")
    return sites, errors
