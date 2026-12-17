"""Scan a public GitHub repository by URL, from a small web page.

  uv run tailorcut serve --port 8000        (or: uv run python -m tailorcut.web --port 8000)

Serves web/ at / and POST /api/scan {"repo": "https://github.com/owner/name"}. The repository is
shallow-cloned into a fresh temp dir, its .py files are parsed with the scanner (never executed,
imported, installed or built), and the temp dir is always deleted. Standard library only.

GET /api/site?repo=owner/name&sha=<commit>&id=<site id> returns one call site's detail (code around
the call, the classifier's reasoning, and a before/after preview of the rewrite) from the scan cache.
Everything in it is captured while the checkout still exists; nothing is read from disk afterwards.

CORS: a frontend on another origin (the Next.js site in frontend/) may call /api/*. Allowed origins come from
TAILORCUT_CORS_ORIGINS (comma-separated, "*" for any); the default allows http://localhost:3000.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from tailorcut import rewrite
from tailorcut.ci import convertible
from tailorcut.classify import Classification, classify
from tailorcut.config import load_rules
from tailorcut.convert import naive_spec
from tailorcut.scan import SKIP_DIRS, CallSite, scan_path

WEB_DIR = Path(__file__).resolve().parents[2] / "web"
CLONE_TIMEOUT = 60
MAX_BYTES = 200 * 1024 * 1024
MAX_PY_FILES = 5000
MAX_BODY = 4096
MAX_CONCURRENT = 2
SNIPPET_CONTEXT = 6       # lines of code shown above and below a call
MAX_SNIPPET_LINES = 40
MAX_LINE_CHARS = 240
MAX_PREVIEW_LINES = 60
MAX_TEXT = 1500           # prompt / system text in a detail
CUTOFF_SENTINEL = 0.4242  # stands in for the cascade cutoff the gate picks; shown as CUTOFF
DEFAULT_CORS_ORIGINS = "http://localhost:3000"

_REPO_URL = re.compile(
    r"^https://github\.com/(?P<owner>[A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))/(?P<name>[A-Za-z0-9._-]{1,100}?)(?:\.git)?/?"
)


class ScanError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def normalize_repo(value: object) -> str:
    """Return the canonical https://github.com/owner/name for an accepted input, else raise ScanError(400)."""
    if not isinstance(value, str):
        raise ScanError("repo must be a string like https://github.com/owner/name")
    text = value.strip()
    if text.startswith("github.com/"):
        text = "https://" + text
    m = _REPO_URL.fullmatch(text)
    if not m or m.group("name") in {".", ".."} or m.group("name").endswith(".git"):
        raise ScanError("only public GitHub repositories are supported: https://github.com/<owner>/<repo>")
    return f"https://github.com/{m.group('owner')}/{m.group('name')}"


def _git_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_ASKPASS="/bin/false", GIT_CONFIG_NOSYSTEM="1", GIT_LFS_SKIP_SMUDGE="1")
    return env


# Hooks off, symlinks checked out as plain files (so nothing points outside the clone), no file:// or ext transports.
_GIT_SAFE = ["-c", "core.hooksPath=/dev/null", "-c", "core.symlinks=false", "-c", "protocol.file.allow=never",
             "-c", "protocol.ext.allow=never", "-c", "credential.helper="]


def _git(args: list[str], timeout: int = CLONE_TIMEOUT) -> str:
    try:
        proc = subprocess.run(["git", *_GIT_SAFE, *args], capture_output=True, text=True, timeout=timeout,
                              env=_git_env(), stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        raise ScanError("timed out talking to GitHub", HTTPStatus.GATEWAY_TIMEOUT)
    if proc.returncode != 0:
        raise ScanError("could not clone the repository (is it public and does it exist?)", HTTPStatus.BAD_GATEWAY)
    return proc.stdout


def remote_head(url: str) -> str | None:
    """The default branch's commit sha, without cloning (used to hit the cache)."""
    out = _git(["ls-remote", url, "HEAD"], timeout=20)
    sha = out.split()[0] if out.split() else None
    return sha if sha and re.fullmatch(r"[0-9a-f]{40}", sha) else None


def clone(url: str, dest: Path) -> str:
    """Shallow clone into dest (which must not exist yet). Returns the checked-out commit sha."""
    _git(["clone", "--depth", "1", "--single-branch", "--no-tags", "--no-recurse-submodules", "--quiet",
          "--", url, str(dest)])
    return _git(["-C", str(dest), "rev-parse", "HEAD"], timeout=10).strip()


def check_size(root: Path) -> int:
    """Count the .py files the scanner will read; raise if the checkout is too big. Never follows symlinks."""
    total, py = 0, 0
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = [d for d in dirnames if d != ".git"]
        rel_parts = set(Path(dirpath).relative_to(root).parts)
        for name in filenames:
            p = Path(dirpath, name)
            try:
                total += p.lstat().st_size
            except OSError:
                continue
            if name.endswith(".py") and not (rel_parts & SKIP_DIRS) and not p.is_symlink():
                py += 1
        if total > MAX_BYTES:
            raise ScanError(f"repository is larger than {MAX_BYTES // (1024 * 1024)} MB", HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
        if py > MAX_PY_FILES:
            raise ScanError(f"repository has more than {MAX_PY_FILES} Python files", HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
    return py


def _is_test(path: str) -> bool:
    parts = Path(path).parts
    return any(p in ("tests", "test", "testing") for p in parts) or Path(path).name.startswith("test_")


def _clip(text: str | None, limit: int = MAX_TEXT) -> str | None:
    if text is None:
        return None
    return text if len(text) <= limit else text[: limit - 1] + "\u2026"


def _line(text: str) -> str:
    text = text.rstrip("\r\n")
    return text if len(text) <= MAX_LINE_CHARS else text[: MAX_LINE_CHARS - 1] + "\u2026"


def snippet(source: str, site: CallSite) -> dict:
    """The call plus SNIPPET_CONTEXT lines either side (a long call is cut to MAX_SNIPPET_LINES)."""
    lines = source.splitlines()
    start = max(1, site.line - SNIPPET_CONTEXT)
    end = min(len(lines), max(site.end_line, site.line) + SNIPPET_CONTEXT)
    end = min(end, start + MAX_SNIPPET_LINES - 1)
    return {"start": start, "lines": [_line(t) for t in lines[start - 1:end]],
            "call": [site.line, min(site.end_line, end)], "truncated": end < max(site.end_line, site.line)}


def movable_if(site: CallSite, cls: Classification, status: str, rules: dict) -> str | None:
    """For a site that stays put: what would have to be true for Tailorcut to move it."""
    if status == "convertible":
        return None
    if status == "skipped":
        return "Calls in test files are skipped. The same call in application code would be considered."
    if cls.kind != "generate" and rules["kinds"][cls.kind].get("needs_reindex"):
        return ("An embedding swap changes every stored vector, so Tailorcut reports it and leaves it to you: "
                "re-embed the index with the new model, then switch the call.")
    if site.shape in rewrite.UNREWRITABLE:
        if site.shape == "http":
            return "Call the model through the OpenAI or Anthropic SDK instead of a raw HTTP request; SDK calls can be rewritten."
        return ("Read the reply's text and parse it yourself (json.loads on the message content) instead of a "
                "structured-output parser; that shape can be rewritten.")
    if cls.migrate and not site.function:
        return "Move the call into a function. The rewrite needs the function's arguments as the text to judge."
    if cls.needs_check:
        return ("The code needs to show what the reply is used for: compare it with a fixed set of answers "
                "(reply == \"spam\"), read named keys from parsed JSON, or rank a list. A prompt hint alone is never "
                "enough; with an SIE key, a GLiNER2.5-Decide pass can confirm it instead.")
    if any("written by the model" in r or "write the values" in r for r in cls.reasons):
        return ("Only fields copied from the input can move to an extractor. If the model writes them (a summary, "
                "a reply), the call is generation and stays on the LLM.")
    return ("Nothing: open-ended text stays on a general model. If the reply is really one of a few fixed answers, "
            "make that visible in code by comparing it with those answers, and Tailorcut will pick it up.")


def rewrite_preview(source: str, site: CallSite, cls: Classification, rules: dict) -> dict | None:
    """Before/after of the call's lines with the existing rewrite code (spec copied from the code, no model)."""
    try:
        spec = naive_spec(source, site, cls, rules)
        if cls.kind in ("label", "yes_no"):
            spec["min_confidence"] = CUTOFF_SENTINEL
        data = source.encode("utf-8")
        lines = data.splitlines(keepends=True)
        first, last = lines[site.line - 1], lines[site.end_line - 1]
        indent_text = first.decode("utf-8")
        indent = indent_text[: len(indent_text) - len(indent_text.lstrip())]
        start = sum(len(x) for x in lines[: site.line - 1]) + site.col
        end = sum(len(x) for x in lines[: site.end_line - 1]) + site.end_col
        original = data[start:end].decode("utf-8")
        call = rewrite.helper_call(spec, site, indent, original, rewrite.is_awaited(source, site))
        before = b"".join(lines[site.line - 1:site.end_line]).decode("utf-8")
        after = first[: site.col].decode("utf-8") + call + last[site.end_col:].decode("utf-8")
        ast_check = data[:start] + call.encode("utf-8") + data[end:]
        ast.parse(ast_check.decode("utf-8"))  # the rewritten file must still parse (parsed only, never run)
    except Exception:  # noqa: BLE001 - a preview is optional; the site still shows
        return None
    after = after.replace(f"min_confidence={CUTOFF_SENTINEL!r}", "min_confidence=CUTOFF")
    b, a = before.splitlines(), after.splitlines()
    return {"start": site.line, "before": [_line(t) for t in b[:MAX_PREVIEW_LINES]],
            "after": [_line(t) for t in a[:MAX_PREVIEW_LINES]],
            "truncated": len(b) > MAX_PREVIEW_LINES or len(a) > MAX_PREVIEW_LINES,
            "import": rewrite.HELPER_IMPORT, "cascade": "min_confidence" in spec}


def scan_dir(root: Path, rules: dict) -> tuple[list[dict], list[str], dict[str, dict]]:
    """Scan and classify a checkout with the existing scanner. Parses only; nothing from it is run.

    Returns the list rows, parse errors, and each site's detail keyed by id (read while the checkout exists)."""
    sites, errors = scan_path(root, rules["call_patterns"])
    out, details, sources, seen = [], {}, {}, {}
    for s in sites:
        c = classify(s, rules)
        if _is_test(s.file):
            status, reason = "skipped", "in a test file"
        elif not c.migrate:
            status, reason = "held", c.reasons[-1] if c.reasons else "left alone"
        else:
            ok, why = convertible(s, c, rules)
            if ok:
                status = "convertible"
                reason = f"can move to {c.target_model}" + (f": {c.reasons[0]}" if c.reasons else "")
            else:
                status, reason = "held", why
        n = seen[s.id] = seen.get(s.id, 0) + 1
        sid = s.id if n == 1 else f"{s.id}#{n}"
        out.append({"id": sid, "path": s.file, "line": s.line, "function": s.function, "task": c.kind, "via": s.via,
                    "status": status, "reason": reason, "confidence": round(c.confidence, 2),
                    "target_model": c.target_model})
        if s.file not in sources:
            try:
                sources[s.file] = (root / s.file).read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                sources[s.file] = None
        src = sources[s.file]
        details[sid] = {
            **out[-1], "end_line": s.end_line, "api": s.api, "sdk_call": _clip(s.sdk_call, 200), "model": s.model,
            "needs_check": c.needs_check, "reasons": c.reasons,
            "labels": c.labels, "fields": c.fields or s.schema_fields, "prompt": _clip(s.prompt),
            "system": _clip(s.system), "response_format": s.response_format,
            "snippet": snippet(src, s) if src else None,
            "rewrite": rewrite_preview(src, s, c, rules) if src and status == "convertible" else None,
            "movable_if": movable_if(s, c, status, rules),
        }
    return out, errors, details


def build_response(repo: str, sha: str, files_scanned: int, sites: list[dict], errors: list[str]) -> dict:
    counts = {k: sum(s["status"] == k for s in sites) for k in ("convertible", "held", "skipped")}
    return {"repo": repo, "commit": sha, "files_scanned": files_scanned, "sites": sites,
            "summary": {"sites": len(sites), **counts, "parse_errors": len(errors)}}


class Scanner:
    """Clone, scan, clean up; with an in-memory cache by repo+sha and a limit on concurrent scans."""

    def __init__(self, rules: dict | None = None, max_concurrent: int = MAX_CONCURRENT, clone_fn=clone,
                 head_fn=remote_head, tmp_root: str | None = None):
        self.rules = rules or load_rules()
        self.slots = threading.BoundedSemaphore(max_concurrent)
        self.cache: dict[tuple[str, str], dict] = {}
        self.details: dict[tuple[str, str], dict[str, dict]] = {}
        self.lock = threading.Lock()
        self.clone_fn, self.head_fn, self.tmp_root = clone_fn, head_fn, tmp_root

    def scan(self, raw_repo: object) -> dict:
        repo = normalize_repo(raw_repo)
        if not self.slots.acquire(timeout=30):
            raise ScanError("the scanner is busy; try again in a minute", HTTPStatus.SERVICE_UNAVAILABLE)
        try:
            head = self.head_fn(repo)
            if head and (hit := self.cache.get((repo, head))):
                return {**hit, "cached": True}
            tmp = Path(tempfile.mkdtemp(prefix="tailorcut-scan-", dir=self.tmp_root))
            try:
                checkout = tmp / "repo"
                sha = self.clone_fn(repo, checkout)
                files = check_size(checkout)
                sites, errors, details = scan_dir(checkout, self.rules)
                result = build_response(repo, sha, files, sites, errors)
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
            with self.lock:
                if len(self.cache) > 128:
                    self.cache.clear()
                    self.details.clear()
                self.cache[(repo, sha)] = result
                self.details[(repo, sha)] = details
            return {**result, "cached": False}
        finally:
            self.slots.release()

    def site(self, raw_repo: object, sha: object, site_id: object) -> dict:
        """One site's detail from a scan still in the cache. 404 when it is not (the page offers a re-scan)."""
        if isinstance(raw_repo, str) and re.fullmatch(r"[A-Za-z0-9][\w.-]*/[\w.-]+", raw_repo.strip()):
            raw_repo = "https://github.com/" + raw_repo.strip()
        repo = normalize_repo(raw_repo)
        if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{40}", sha):
            raise ScanError("sha must be a 40-character commit id")
        if not isinstance(site_id, str) or not site_id or len(site_id) > 600:
            raise ScanError("id must name a call site from the scan")
        with self.lock:
            details = self.details.get((repo, sha))
        if details is None:
            raise ScanError("this scan is no longer in memory; scan the repository again", HTTPStatus.NOT_FOUND)
        if site_id not in details:
            raise ScanError("no call site with that id in this scan", HTTPStatus.NOT_FOUND)
        return {"repo": repo, "commit": sha, "min_confidence": float(self.rules.get("min_confidence", 0.6)),
                "site": details[site_id]}


STATIC_TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
                ".css": "text/css; charset=utf-8", ".png": "image/png", ".svg": "image/svg+xml",
                ".json": "application/json", ".ico": "image/x-icon", ".woff2": "font/woff2"}


def cors_origins(value: str | None = None) -> frozenset[str]:
    """Origins allowed to call /api/* from a browser: TAILORCUT_CORS_ORIGINS, comma-separated."""
    raw = os.environ.get("TAILORCUT_CORS_ORIGINS", DEFAULT_CORS_ORIGINS) if value is None else value
    return frozenset(o.strip().rstrip("/") for o in raw.split(",") if o.strip())


def make_handler(scanner: Scanner, web_dir: Path = WEB_DIR, origins: frozenset[str] | None = None):
    web_dir = web_dir.resolve()
    allowed = cors_origins() if origins is None else origins

    class Handler(BaseHTTPRequestHandler):
        server_version = "tailorcut"

        def _cors_origin(self) -> str | None:
            """The request's Origin if it may read /api/* responses, else None."""
            origin = self.headers.get("Origin")
            if not origin or not self.path.startswith("/api/"):
                return None
            if "*" in allowed:
                return "*"
            return origin if origin.rstrip("/") in allowed else None

        def _cors_headers(self) -> None:
            if self.path.startswith("/api/"):
                self.send_header("Vary", "Origin")
            origin = self._cors_origin()
            if origin:
                self.send_header("Access-Control-Allow-Origin", origin)

        def _send(self, status: int, body: bytes, ctype: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self._cors_headers()
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, status: int, data: dict) -> None:
            self._send(status, json.dumps(data).encode(), "application/json")

        def do_GET(self) -> None:  # noqa: N802
            path = self.path.split("?", 1)[0].split("#", 1)[0]
            if path == "/api/site":
                try:
                    q = parse_qs(urlsplit(self.path).query, max_num_fields=10)
                    return self._json(200, scanner.site(*((q.get(k) or [None])[0] for k in ("repo", "sha", "id"))))
                except ScanError as exc:
                    return self._json(int(exc.status), {"error": str(exc), "not_cached": exc.status == 404 and "memory" in str(exc)})
                except ValueError:
                    return self._json(400, {"error": "bad query string"})
            rel = "index.html" if path in ("", "/") else path.lstrip("/")
            target = (web_dir / rel).resolve()
            if not target.is_relative_to(web_dir) or not target.is_file() or target.suffix not in STATIC_TYPES:
                return self._json(404, {"error": "not found"})
            self._send(200, target.read_bytes(), STATIC_TYPES[target.suffix])

        do_HEAD = do_GET

        def do_OPTIONS(self) -> None:  # noqa: N802 - CORS preflight for /api/*
            path = self.path.split("?", 1)[0]
            if path not in ("/api/scan", "/api/site") or not self._cors_origin():
                self.send_response(403)
                self.send_header("Content-Length", "0")
                self._cors_headers()
                self.end_headers()
                return
            self.send_response(204)
            self._cors_headers()
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Access-Control-Max-Age", "600")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_POST(self) -> None:  # noqa: N802
            if self.path.split("?", 1)[0] != "/api/scan":
                return self._json(404, {"error": "not found"})
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if length <= 0 or length > MAX_BODY:
                return self._json(400, {"error": "send a small JSON body: {\"repo\": \"https://github.com/owner/name\"}"})
            try:
                body = json.loads(self.rfile.read(length))
                if not isinstance(body, dict):
                    raise ValueError
                self._json(200, scanner.scan(body.get("repo")))
            except (ValueError, UnicodeDecodeError):
                self._json(400, {"error": "body must be JSON: {\"repo\": \"https://github.com/owner/name\"}"})
            except ScanError as exc:
                self._json(int(exc.status), {"error": str(exc)})
            except Exception as exc:  # noqa: BLE001 - report, don't crash the server
                self._json(500, {"error": f"scan failed: {type(exc).__name__}"})

    return Handler


def serve(host: str = "127.0.0.1", port: int = 8000) -> None:
    httpd = ThreadingHTTPServer((host, port), make_handler(Scanner()))
    print(f"Tailorcut web: http://{host}:{port}/  (Ctrl-C to stop)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="tailorcut.web")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    args = ap.parse_args(argv)
    serve(args.host, args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
