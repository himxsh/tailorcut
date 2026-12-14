"""Rewrite one call site: swap the LLM call expression for a call to the SIE helper.

Only the call expression changes. The helper returns an object shaped like the SDK's reply, so
the code that reads `resp.choices[0].message.content` (or `.content[0].text`) is untouched and
keeps doing its own parsing, checks and fallbacks. The edit uses the exact source span `ast`
reports for the call, keeps the file's formatting everywhere else, and is re-parsed afterwards.
"""

from __future__ import annotations

import ast
import builtins
import difflib
import shutil
from pathlib import Path

from tailorcut.scan import CallSite

HELPER_PACKAGE = "_tailorcut"
HELPER_IMPORT = f"from {HELPER_PACKAGE} import sie_client"
TEMPLATE = Path(__file__).resolve().parent / "templates" / "sie_client.py"


UNREWRITABLE = {
    "http": "a raw HTTP call to a chat endpoint: found and classified, but Tailorcut does not rewrite HTTP payloads yet",
    "parsed": "the reply goes through a JSON/structured output parser: found and classified, but not rewritten yet",
}


def reply_shape(site: CallSite) -> str:
    """What the code after the call expects back: the SDK's own reply object, plain text (a wrapper that returns
    the reply's text, a LangChain chain ending in StrOutputParser) or a LangChain message with .content."""
    shape = getattr(site, "shape", None)
    if shape in UNREWRITABLE:
        raise ValueError(UNREWRITABLE[shape])
    if shape in ("text", "message"):
        return shape
    call = shape[4:] if shape and shape.startswith("sdk:") else site.sdk_call
    if call.endswith("messages.create"):
        return "anthropic"
    if call.endswith(("responses.create", "responses.parse")):
        return "openai_responses"
    return "openai_chat"


def helper_call(spec: dict, site: CallSite, indent: str, original: str | None = None, is_async: bool = False) -> str:
    """The helper call that replaces the LLM call, formatted to sit at `indent`.

    original: the LLM call's own source. With spec["min_confidence"] set (label and yes/no), it becomes the
    cascade's fallback: `fallback=lambda: <original call>` runs only when the specialist is unsure.
    is_async: the call is awaited, so the async twin of the helper is used."""
    kind = spec["kind"]
    inner = indent + "    "
    args: list[str] = []
    if kind in ("label", "yes_no"):
        fn = "label"
        args.append(spec["text"])
        args.append(f"instructions={spec['instructions']!r}")
        args.append("options=" + _dict(spec["options"], inner))
        if any(spec.get("reply_as", {}).get(k, k) != k for k in spec["options"]):
            args.append("reply_as=" + _dict(spec["reply_as"], inner))
        if spec.get("positive") and spec.get("threshold") is not None:
            args.append(f"positive={spec['positive']!r}")
            args.append(f"threshold={round(float(spec['threshold']), 3)!r}")
        if spec.get("min_confidence") is not None:
            if not original:
                raise ValueError("a cascade needs the original call as its fallback")
            args.append(f"min_confidence={round(float(spec['min_confidence']), 4)!r}")
            args.append(f"fallback=lambda: {original}")
    elif kind == "extract":
        fn = "extract"
        args.append(spec["text"])
        args.append("fields=" + _dict(spec["fields"], inner))
        formats = {k: v for k, v in (spec.get("formats") or {}).items() if v and v != "as_written"}
        if formats:
            args.append("formats=" + _dict(formats, inner))
    elif kind == "rank":
        fn = "rank"
        args.append(spec["query"])
        args.append(spec["candidates"])
        if spec.get("k"):
            args.append(f"k={spec['k']}")
        if spec.get("instruction"):
            args.append(f"instruction={spec['instruction']!r}")
    else:
        raise ValueError(f"no helper for kind {kind!r}")
    args.append(f"model={spec['model']!r}")
    shape = reply_shape(site)
    if shape != "openai_chat":
        args.append(f"shape={shape!r}")
    body = "".join(f"{inner}{a},\n" for a in args)
    return f"sie_client.{'a' if is_async else ''}{fn}(\n{body}{indent})"


def is_awaited(source: str, site: CallSite) -> bool:
    """Is the call at the site the operand of an `await`?"""
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.Await) and isinstance(node.value, ast.Call) \
                and node.value.lineno == site.line and node.value.col_offset == site.col:
            return True
    return False


def _dict(d: dict, indent: str) -> str:
    if not d:
        return "{}"
    inner = indent + "    "
    items = "".join(f"{inner}{k!r}: {v!r},\n" for k, v in d.items())
    return "{\n" + items + indent + "}"


def apply(source: str, site: CallSite, spec: dict) -> str:
    """Return `source` with the call site replaced by the helper call and the helper imported."""
    data = source.encode("utf-8")
    lines = data.splitlines(keepends=True)
    start = sum(len(line) for line in lines[: site.line - 1]) + site.col
    end = sum(len(line) for line in lines[: site.end_line - 1]) + site.end_col
    first_line = lines[site.line - 1].decode("utf-8")
    indent = first_line[: len(first_line) - len(first_line.lstrip())]
    original = data[start:end].decode("utf-8")
    new_call = helper_call(spec, site, indent, original, is_awaited(source, site)).encode("utf-8")
    new = (data[:start] + new_call + data[end:]).decode("utf-8")
    new = add_import(new)
    ast.parse(new)  # never hand back a file that does not parse
    return new


def add_import(source: str) -> str:
    if HELPER_IMPORT in source:
        return source
    tree = ast.parse(source)
    insert_after = 0
    for node in tree.body:
        is_docstring = isinstance(node, ast.Expr) and isinstance(getattr(node, "value", None), ast.Constant) \
            and isinstance(node.value.value, str) and node is tree.body[0]
        if is_docstring or isinstance(node, (ast.Import, ast.ImportFrom)):
            insert_after = node.end_lineno or node.lineno
        else:
            break
    lines = source.splitlines(keepends=True)
    lines.insert(insert_after, HELPER_IMPORT + "\n")
    return "".join(lines)


def import_root(repo: Path, rel_file: str) -> Path:
    """The directory to put on sys.path to import the file: the parent of its top-level package."""
    path = (repo / rel_file).resolve()
    folder = path.parent
    while (folder / "__init__.py").exists() and folder != repo.resolve().parent:
        folder = folder.parent
    return folder


def module_name(repo: Path, rel_file: str) -> str:
    path = (repo / rel_file).resolve()
    rel = path.relative_to(import_root(repo, rel_file)).with_suffix("")
    return ".".join(rel.parts)


def install_helper(root: Path) -> list[Path]:
    """Write _tailorcut/{__init__,sie_client}.py under an import root. Returns the files written."""
    pkg = root / HELPER_PACKAGE
    pkg.mkdir(parents=True, exist_ok=True)
    init = pkg / "__init__.py"
    init.write_text('"""Helpers added by Tailorcut: specialist-model calls on Superlinked SIE."""\n', encoding="utf-8")
    target = pkg / "sie_client.py"
    shutil.copyfile(TEMPLATE, target)
    return [init, target]


def unified_diff(old: str, new: str, path: str) -> str:
    return "".join(difflib.unified_diff(old.splitlines(keepends=True), new.splitlines(keepends=True),
                                        fromfile=f"a/{path}", tofile=f"b/{path}"))


# ------------------------------------------------------------ checking a spec's expressions


def names_in_scope(source: str, site: CallSite) -> set[str]:
    """Names an expression at the call site may use: parameters, earlier locals, module names, builtins."""
    tree = ast.parse(source)
    names = set(dir(builtins)) | set(site.params)
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names |= {(a.asname or a.name).split(".")[0] for a in node.names}
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            names |= {n.id for t in targets for n in ast.walk(t) if isinstance(n, ast.Name)}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.lineno <= site.line <= (node.end_lineno or 0):
            for inner in ast.walk(node):
                if isinstance(inner, ast.Name) and isinstance(inner.ctx, ast.Store) and inner.lineno < site.line:
                    names.add(inner.id)
    return names


def check_expression(expr: str, scope: set[str]) -> str | None:
    """None if `expr` is a valid expression that only uses names in scope, else the problem."""
    if not expr or not expr.strip():
        return "empty expression"
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as exc:
        return f"not a Python expression: {exc.msg}"
    bound = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
    for node in ast.walk(tree):
        if isinstance(node, ast.comprehension):
            bound |= {n.id for n in ast.walk(node.target) if isinstance(n, ast.Name)}
        if isinstance(node, ast.Lambda):
            bound |= {a.arg for a in node.args.args}
    missing = sorted({n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
                     - scope - bound)
    return f"uses names not defined at the call site: {', '.join(missing)}" if missing else None
