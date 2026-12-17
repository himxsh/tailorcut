"""Web scan endpoint: URL validation, response shape, temp-dir cleanup. Offline: the clone is mocked."""

import json
import shutil
import threading
import urllib.error
import urllib.parse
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


def test_scan_rows_carry_ids_and_targets(tmp_path):
    scanner = web.Scanner(RULES, clone_fn=_fake_clone([]), head_fn=lambda url: None, tmp_root=str(tmp_path))
    out = scanner.scan("https://github.com/owner/name")
    ids = [s["id"] for s in out["sites"]]
    assert len(set(ids)) == len(ids)
    spam = next(s for s in out["sites"] if s["path"] == "app/llm.py" and s["function"] == "is_spam")
    assert spam["target_model"] and spam["id"] == "app/llm.py::is_spam:6"
    # the list stays lean: code and previews only come from /api/site
    assert not {"snippet", "rewrite", "prompt"} & set(spam)


def test_site_detail_from_cache(tmp_path):
    scanner = web.Scanner(RULES, clone_fn=_fake_clone([]), head_fn=lambda url: None, tmp_root=str(tmp_path))
    scanner.scan("https://github.com/owner/name")
    assert list(tmp_path.iterdir()) == []  # detail was captured before the checkout was deleted

    d = scanner.site("owner/name", "a" * 40, "app/llm.py::is_spam:6")["site"]
    assert d["status"] == "convertible" and d["function"] == "is_spam" and d["task"] == "yes_no"
    assert d["target_model"] == RULES["kinds"]["yes_no"]["target_model"]
    assert d["reasons"] and "{text}" in d["prompt"] and d["labels"] == ["yes"]
    snip = d["snippet"]
    assert snip["call"] == [6, 6] and snip["start"] == 1
    assert "client.chat.completions.create" in snip["lines"][6 - snip["start"]]
    rw = d["rewrite"]
    assert rw["before"][0].lstrip().startswith("r = client.chat.completions.create(")
    after = "\n".join(rw["after"])
    assert "sie_client.label(" in after and "min_confidence=CUTOFF" in after
    assert "fallback=lambda: client.chat.completions.create(" in after
    assert rw["import"] == "from _tailorcut import sie_client" and rw["cascade"] is True
    assert d["movable_if"] is None

    held = scanner.site("https://github.com/owner/name", "a" * 40, "app/llm.py::write_poem:10")["site"]
    assert held["status"] == "held" and held["rewrite"] is None and held["movable_if"]
    skipped = scanner.site("owner/name", "a" * 40, "tests/test_llm.py::is_spam:6")["site"]
    assert skipped["status"] == "skipped" and skipped["rewrite"] is None and "test" in skipped["movable_if"]


def test_site_detail_errors(tmp_path):
    scanner = web.Scanner(RULES, clone_fn=_fake_clone([]), head_fn=lambda url: None, tmp_root=str(tmp_path))
    with pytest.raises(web.ScanError) as exc:
        scanner.site("owner/name", "a" * 40, "app/llm.py::is_spam:6")
    assert exc.value.status == 404  # not scanned yet
    scanner.scan("https://github.com/owner/name")
    for args, status in [(("owner/name", "a" * 40, "nope"), 404), (("owner/name", "xyz", "x"), 400),
                         (("evil.com/a/b/c", "a" * 40, "x"), 400), (("owner/name", "a" * 40, ""), 400),
                         (("owner/name", "b" * 40, "app/llm.py::is_spam:6"), 404)]:
        with pytest.raises(web.ScanError) as exc:
            scanner.site(*args)
        assert exc.value.status == status


def test_movable_if_and_snippet_limits(tmp_path, monkeypatch):
    long_call = "def ask(text):\n    r = client.chat.completions.create(\n" + "".join(
        f"        # pad {i}\n" for i in range(80)) + "        model='gpt-4o', messages=[])\n    return r\n"
    monkeypatch.setattr(web, "MAX_SNIPPET_LINES", 20)

    def clone(url, dest):
        dest.mkdir(parents=True)
        (dest / "a.py").write_text("from openai import OpenAI\nclient = OpenAI()\n" + long_call)
        return "c" * 40

    scanner = web.Scanner(RULES, clone_fn=clone, head_fn=lambda url: None, tmp_root=str(tmp_path))
    site = scanner.scan("https://github.com/o/r")["sites"][0]
    d = scanner.site("o/r", "c" * 40, site["id"])["site"]
    assert len(d["snippet"]["lines"]) <= 20 and d["snippet"]["truncated"] is True


def _get(url):
    try:
        with urllib.request.urlopen(url) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_http_site_endpoint(server):
    status, data = _get(server + "/api/site?repo=owner/name&sha=" + "a" * 40 + "&id=x")
    assert status == 404 and data["not_cached"] is True
    status, scan = _post(server, json.dumps({"repo": "https://github.com/owner/name"}).encode())
    sid = next(s["id"] for s in scan["sites"] if s["status"] == "convertible")
    q = urllib.parse.urlencode({"repo": "owner/name", "sha": scan["commit"], "id": sid})
    status, data = _get(server + "/api/site?" + q)
    assert status == 200 and data["site"]["id"] == sid and data["site"]["rewrite"]["after"]
    assert _get(server + "/api/site?repo=owner/name&sha=bad&id=x")[0] == 400


def _request(url, method="GET", headers=None, data=None):
    req = urllib.request.Request(url, method=method, headers=headers or {}, data=data)
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, r.headers
    except urllib.error.HTTPError as e:
        return e.code, e.headers


def test_cors_origins_from_env(monkeypatch):
    monkeypatch.delenv("TAILORCUT_CORS_ORIGINS", raising=False)
    assert web.cors_origins() == {"http://localhost:3000"}
    monkeypatch.setenv("TAILORCUT_CORS_ORIGINS", " https://a.example , https://b.example/ ,")
    assert web.cors_origins() == {"https://a.example", "https://b.example"}


def test_cors_preflight_and_headers(tmp_path, monkeypatch):
    monkeypatch.setenv("TAILORCUT_CORS_ORIGINS", "https://tailorcut.example")
    scanner = web.Scanner(RULES, clone_fn=_fake_clone([]), head_fn=lambda url: None, tmp_root=str(tmp_path))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), web.make_handler(scanner, tmp_path))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        good = {"Origin": "https://tailorcut.example", "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type"}
        status, h = _request(base + "/api/scan", "OPTIONS", good)
        assert status == 204
        assert h["Access-Control-Allow-Origin"] == "https://tailorcut.example"
        assert "POST" in h["Access-Control-Allow-Methods"] and "Content-Type" in h["Access-Control-Allow-Headers"]

        status, h = _request(base + "/api/scan", "OPTIONS", {**good, "Origin": "https://evil.example"})
        assert status == 403 and "Access-Control-Allow-Origin" not in h
        assert _request(base + "/nope", "OPTIONS", good)[0] == 403

        body = json.dumps({"repo": "https://github.com/owner/name"}).encode()
        status, h = _request(base + "/api/scan", "POST", {"Origin": "https://tailorcut.example",
                                                         "Content-Type": "application/json"}, body)
        assert status == 200 and h["Access-Control-Allow-Origin"] == "https://tailorcut.example"
        assert h["Vary"] == "Origin"
        status, h = _request(base + "/api/site?repo=owner/name&sha=bad&id=x", headers={"Origin": "https://evil.example"})
        assert status == 400 and "Access-Control-Allow-Origin" not in h
        status, h = _request(base + "/api/site?repo=owner/name&sha=bad&id=x")
        assert "Access-Control-Allow-Origin" not in h
    finally:
        httpd.shutdown()
        httpd.server_close()
