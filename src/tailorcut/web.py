"""Scan a public GitHub repository by URL, from a small web page.

  uv run tailorcut serve --port 8000        (or: uv run python -m tailorcut.web --port 8000)

Serves web/ at / and POST /api/scan {"repo": "https://github.com/owner/name"}. The repository is
shallow-cloned into a fresh temp dir, its .py files are parsed with the scanner (never executed,
imported, installed or built), and the temp dir is always deleted. Standard library only.
"""

from __future__ import annotations

import argparse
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

from tailorcut.classify import classify
from tailorcut.config import load_rules
from tailorcut.scan import SKIP_DIRS, scan_path

WEB_DIR = Path(__file__).resolve().parents[2] / "web"
CLONE_TIMEOUT = 60
MAX_BYTES = 200 * 1024 * 1024
MAX_PY_FILES = 5000
MAX_BODY = 4096
MAX_CONCURRENT = 2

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


def scan_dir(root: Path, rules: dict) -> tuple[list[dict], list[str]]:
    """Scan and classify a checkout with the existing scanner. Parses only; nothing from it is run."""
    sites, errors = scan_path(root, rules["call_patterns"])
    out = []
    for s in sites:
        c = classify(s, rules)
        if _is_test(s.file):
            status, reason = "skipped", "in a test file"
        elif c.migrate:
            status = "convertible"
            reason = f"can move to {c.target_model}" + (f": {c.reasons[0]}" if c.reasons else "")
        else:
            status, reason = "held", c.reasons[-1] if c.reasons else "left alone"
        out.append({"path": s.file, "line": s.line, "function": s.function, "task": c.kind, "via": s.via,
                    "status": status, "reason": reason, "confidence": round(c.confidence, 2)})
    return out, errors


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
                sites, errors = scan_dir(checkout, self.rules)
                result = build_response(repo, sha, files, sites, errors)
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
            with self.lock:
                if len(self.cache) > 256:
                    self.cache.clear()
                self.cache[(repo, sha)] = result
            return {**result, "cached": False}
        finally:
            self.slots.release()


STATIC_TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
                ".css": "text/css; charset=utf-8", ".png": "image/png", ".svg": "image/svg+xml",
                ".json": "application/json", ".ico": "image/x-icon", ".woff2": "font/woff2"}


def make_handler(scanner: Scanner, web_dir: Path = WEB_DIR):
    web_dir = web_dir.resolve()

    class Handler(BaseHTTPRequestHandler):
        server_version = "tailorcut"

        def _send(self, status: int, body: bytes, ctype: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, status: int, data: dict) -> None:
            self._send(status, json.dumps(data).encode(), "application/json")

        def do_GET(self) -> None:  # noqa: N802
            path = self.path.split("?", 1)[0].split("#", 1)[0]
            rel = "index.html" if path in ("", "/") else path.lstrip("/")
            target = (web_dir / rel).resolve()
            if not target.is_relative_to(web_dir) or not target.is_file() or target.suffix not in STATIC_TYPES:
                return self._json(404, {"error": "not found"})
            self._send(200, target.read_bytes(), STATIC_TYPES[target.suffix])

        do_HEAD = do_GET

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
