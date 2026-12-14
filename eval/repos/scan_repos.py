"""Scan real repositories with Tailorcut and with an independent, broader grep, and compare.

  uv run python eval/repos/scan_repos.py <targets dir> [...] --out eval/repos/out/scan.json

The grep is deliberately wider than the scanner: any line that looks like an LLM call in any of
the common styles (OpenAI / Anthropic SDKs, LiteLLM, LangChain, Gemini, Ollama, raw HTTP). Every
grep hit and every scanner site is recorded with its file and line, so the two can be matched and
a sample hand-labelled (labels.yaml). Repositories are only read and parsed, never run or installed.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from tailorcut.classify import classify  # noqa: E402
from tailorcut.config import load_rules  # noqa: E402
from tailorcut.scan import scan_path  # noqa: E402

SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "site-packages", "__pycache__", "build", "dist", ".tox"}

STYLES = {
    "openai_chat": re.compile(r"\.chat\.completions\.(create|parse)\s*\("),
    "openai_responses": re.compile(r"\.responses\.(create|parse)\s*\("),
    "anthropic": re.compile(r"\.messages\.(create|stream)\s*\("),
    "embeddings": re.compile(r"\.embeddings\.create\s*\("),
    "litellm": re.compile(r"\blitellm\.a?completion\s*\(|(?<![\w.])a?completion\s*\(\s*(model\s*=|messages\s*=|\*\*)"),
    "langchain": re.compile(r"\b(llm|chat|model|chat_model|chain)\w*\s*\.\s*a?invoke\s*\(|\.with_structured_output\s*\("),
    "gemini": re.compile(r"\.generate_content(_async)?\s*\("),
    "ollama": re.compile(r"\bollama\.(chat|generate|AsyncClient\(\)\.chat)\s*\("),
    "raw_http": re.compile(r"""["'][^"']*/(chat/completions|v1/messages|api/chat|api/generate)["']"""),
}


def py_files(root: Path):
    for path in root.rglob("*.py"):
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        yield path


def grep(root: Path) -> list[dict]:
    hits = []
    for path in py_files(root):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if len(text) > 2_000_000:
            continue
        langchain_file = bool(re.search(r"langchain|ChatOpenAI|ChatAnthropic|init_chat_model", text))
        litellm_file = "litellm" in text
        for i, line in enumerate(text.splitlines(), 1):
            stripped = line.strip()
            if stripped.startswith("#"):
                continue
            for style, rx in STYLES.items():
                if style == "langchain" and not langchain_file:
                    continue
                if style == "litellm" and not litellm_file:
                    continue
                if rx.search(line):
                    hits.append({"file": str(path.relative_to(root)), "line": i, "style": style,
                                 "text": stripped[:200], "test": _is_test(path)})
                    break
    return hits


def _is_test(path: Path) -> bool:
    return any(p in ("tests", "test", "testing") for p in path.parts) or path.name.startswith("test_")


def scan_repo(root: Path, rules: dict) -> dict:
    start = time.time()
    try:
        sites, errors = scan_path(root, rules["call_patterns"])
    except Exception as exc:  # a scanner crash is a finding too
        return {"error": f"{type(exc).__name__}: {exc}", "sites": [], "grep": grep(root)}
    out = []
    for s in sites:
        c = classify(s, rules)
        out.append({"file": s.file, "line": s.line, "function": s.function, "api": s.api, "kind": c.kind,
                    "via": s.via, "shape": s.shape, "func_line": s.func_line, "func_end_line": s.func_end_line,
                    "confidence": c.confidence, "labels": c.labels, "fields": c.fields,
                    "evidence": s.usage.evidence[:4], "prompt": (s.prompt or "")[:300],
                    "test": _is_test(Path(s.file))})
    return {"sites": out, "parse_errors": len(errors), "grep": grep(root), "seconds": round(time.time() - start, 1),
            "py_files": sum(1 for _ in py_files(root))}


def match(result: dict, window: int = 4) -> None:
    """Pair grep hits with scanner sites (same file, call within a few lines)."""
    for h in result["grep"]:
        h["scanner"] = None
        for i, s in enumerate(result["sites"]):
            if s["file"] == h["file"] and abs(s["line"] - h["line"]) <= window:
                h["scanner"] = i
                break
        if h["scanner"] is None:  # a raw HTTP call whose chat URL sits elsewhere in the function (a default arg)
            for i, s in enumerate(result["sites"]):
                if s["file"] == h["file"] and s.get("via") == "http" and \
                        s.get("func_line", 0) <= h["line"] <= s.get("func_end_line", 0):
                    h["scanner"] = i
                    break


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("dirs", nargs="+", help="directories whose subdirectories are repositories")
    ap.add_argument("--out", default=str(ROOT / "eval" / "repos" / "out" / "scan.json"))
    ap.add_argument("--meta", nargs="*", default=[], help="files of '<group/style> <owner/repo> <sha>' lines")
    args = ap.parse_args()
    rules = load_rules(ROOT / "rules.yaml")
    meta = {}
    for f in args.meta:
        for line in Path(f).read_text().splitlines():
            parts = line.split()
            if len(parts) == 3:
                meta[parts[1].replace("/", "_")] = {"group": parts[0], "repo": parts[1], "sha": parts[2]}
            elif len(parts) == 2:
                meta[parts[0].replace("/", "_")] = {"group": "popular", "repo": parts[0], "sha": parts[1]}
    results = {}
    for d in args.dirs:
        for repo in sorted(Path(d).iterdir()):
            if not repo.is_dir() or repo.name.startswith("."):
                continue
            r = scan_repo(repo, rules)
            match(r)
            r.update(meta.get(repo.name, {"group": Path(d).name, "repo": repo.name, "sha": None}))
            results[repo.name] = r
            print(f"{repo.name}: {len(r['sites'])} scanner sites, {len(r['grep'])} grep hits", file=sys.stderr)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(results, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
