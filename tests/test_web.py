"""Web scan endpoint: URL validation, response shape, temp-dir cleanup. Offline: the clone is mocked."""

import json
import shutil
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from textwrap import dedent

import pytest

from tailorcut import web
from tailorcut.config import load_rules

ROOT = Path(__file__).resolve().parents[1]
RULES = load_rules(ROOT / "rules.yaml")

APP = dedent('''
    from openai import OpenAI
    client = OpenAI()

    def is_spam(text):
        r = client.chat.completions.create(model="gpt-4o", messages=[{"role": "user", "content": f"Is this spam? Answer yes or no: {text}"}])
        return r.choices[0].message.content.strip().lower() == "yes"

    def write_poem(topic):
        r = client.chat.completions.create(model="gpt-4o", messages=[{"role": "user", "content": f"Write a poem about {topic}"}])
        return r.choices[0].message.content
''')


@pytest.mark.parametrize("raw,expected", [
    ("https://github.com/owner/name", "https://github.com/owner/name"),
    ("https://github.com/owner/name/", "https://github.com/owner/name"),
    ("https://github.com/owner/name.git", "https://github.com/owner/name"),
    ("  github.com/Some-Org/repo.py_x  ", "https://github.com/Some-Org/repo.py_x"),
])
def test_accepts_github_urls(raw, expected):
    assert web.normalize_repo(raw) == expected


@pytest.mark.parametrize("raw", [
    None, 42, "", "owner/name", "http://github.com/owner/name", "https://gitlab.com/owner/name",
    "https://github.com.evil.com/owner/name", "https://github.com/owner", "https://github.com/owner/name/tree/main",
    "https://github.com/owner/name?x=1", "https://user@github.com/owner/name", "https://github.com/owner/..",
    "https://github.com/-owner/name", "file:///etc/passwd", "https://github.com/owner/na\nme",
    "ssh://git@github.com/owner/name", "https://github.com/owner/name.git.git", "--upload-pack=x",
])
def test_rejects_everything_else(raw):
    with pytest.raises(web.ScanError) as exc:
        web.normalize_repo(raw)
    assert exc.value.status == 400


def _fake_clone(made: list):
    def clone(url, dest):
        made.append(dest.parent)
        (dest / "app").mkdir(parents=True)
        (dest / "app" / "llm.py").write_text(APP)
        (dest / "tests").mkdir()
        (dest / "tests" / "test_llm.py").write_text(APP)
        (dest / "README.md").write_text("hi")
        return "a" * 40
    return clone


def test_scan_shape_cache_and_cleanup(tmp_path):
    made = []
    calls = {"clone": 0}
    base = _fake_clone(made)

    def clone(url, dest):
        calls["clone"] += 1
        return base(url, dest)

    scanner = web.Scanner(RULES, clone_fn=clone, head_fn=lambda url: "a" * 40, tmp_root=str(tmp_path))
    out = scanner.scan("github.com/owner/name")
    assert out["repo"] == "https://github.com/owner/name"
    assert out["commit"] == "a" * 40
    assert out["files_scanned"] == 2
    assert set(out["summary"]) >= {"sites", "convertible", "held", "skipped"}
    for site in out["sites"]:
        assert set(site) >= {"path", "line", "task", "via", "status", "reason", "confidence"}
        assert site["status"] in {"convertible", "held", "skipped"}
    by = {(s["path"], s["status"]) for s in out["sites"]}
    assert ("app/llm.py", "convertible") in by and ("app/llm.py", "held") in by
    assert all(s["status"] == "skipped" for s in out["sites"] if s["path"].startswith("tests/"))
    assert out["summary"]["convertible"] == 1 and out["summary"]["held"] == 1 and out["summary"]["skipped"] == 2
    assert made and not any(p.exists() for p in made)
    assert list(tmp_path.iterdir()) == []

    again = scanner.scan("https://github.com/owner/name")
    assert again["cached"] is True and calls["clone"] == 1


def test_temp_dir_removed_on_failure(tmp_path, monkeypatch):
    made = []
    monkeypatch.setattr(web, "MAX_PY_FILES", 1)
    scanner = web.Scanner(RULES, clone_fn=_fake_clone(made), head_fn=lambda url: None, tmp_root=str(tmp_path))
    with pytest.raises(web.ScanError) as exc:
        scanner.scan("https://github.com/owner/name")
    assert exc.value.status == 413
    assert made and list(tmp_path.iterdir()) == []

    def boom(url, dest):
        dest.mkdir(parents=True)
        made.append(dest.parent)
        raise web.ScanError("could not clone", 502)

    scanner.clone_fn = boom
    with pytest.raises(web.ScanError):
        scanner.scan("https://github.com/owner/name")
    assert list(tmp_path.iterdir()) == []


def test_git_runs_safely(monkeypatch, tmp_path):
    seen = {}

    def fake_run(cmd, **kw):
        seen["cmd"], seen["env"] = cmd, kw["env"]
        class P: returncode, stdout = 0, ""
        return P()

    monkeypatch.setattr(web.subprocess, "run", fake_run)
    web._git(["clone", "--depth", "1", "--", "https://github.com/o/r", str(tmp_path / "x")])
    assert "core.hooksPath=/dev/null" in seen["cmd"] and "core.symlinks=false" in seen["cmd"]
    assert seen["env"]["GIT_TERMINAL_PROMPT"] == "0"


@pytest.fixture
def server(tmp_path):
    web_dir = tmp_path / "web"
    web_dir.mkdir()
    (web_dir / "index.html").write_text("<h1>hi</h1>")
    (tmp_path / "secret.txt").write_text("no")
    scanner = web.Scanner(RULES, clone_fn=_fake_clone([]), head_fn=lambda url: None, tmp_root=str(tmp_path))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), web.make_handler(scanner, web_dir))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


def _post(url, body):
    req = urllib.request.Request(url + "/api/scan", data=body, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_http_endpoint(server):
    with urllib.request.urlopen(server + "/") as r:
        assert r.read() == b"<h1>hi</h1>"
    for bad in ("/../secret.txt", "/%2e%2e/secret.txt", "/nope.js"):
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(server + bad)
    status, data = _post(server, json.dumps({"repo": "https://github.com/owner/name"}).encode())
    assert status == 200 and data["summary"]["sites"] == 4
    assert _post(server, json.dumps({"repo": "https://evil.com/a/b"}).encode())[0] == 400
    assert _post(server, b"not json")[0] == 400
    assert _post(server, b"[1]")[0] == 400
