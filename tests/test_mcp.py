"""The MCP server: tool registration and the offline tools on the demo apps. No network."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import anyio
import pytest

from tailorcut import mcp_server

DEMO = Path(__file__).resolve().parents[1] / "demo_apps"


@pytest.fixture
def helpdesk(tmp_path: Path) -> Path:
    """A clean copy: no .tailorcut/run.json from an earlier live run."""
    dst = tmp_path / "helpdesk_app"
    shutil.copytree(DEMO / "helpdesk_app", dst, ignore=shutil.ignore_patterns(".tailorcut", "__pycache__"))
    return dst


def _tools() -> dict:
    return {t.name: t for t in anyio.run(mcp_server.mcp.list_tools)}


def _schema(tool) -> dict:
    return getattr(tool, "input_schema", None) or tool.inputSchema


def test_tools_registered_with_schemas():
    tools = _tools()
    assert set(tools) == {"scan_repo", "explain_site", "preview_rewrite", "run_gate"}
    assert _schema(tools["scan_repo"])["required"] == ["path"]
    assert set(_schema(tools["explain_site"])["required"]) == {"path", "site_id"}
    assert set(_schema(tools["preview_rewrite"])["required"]) == {"path", "site_id"}
    gate = _schema(tools["run_gate"])
    assert set(gate["required"]) == {"path", "site_id"}
    assert gate["properties"]["samples"]["type"] == "integer"
    assert "COSTS SIE CREDITS" in tools["run_gate"].description


def test_scan_repo(helpdesk):
    out = mcp_server.scan_repo(str(helpdesk))
    assert out["count"] == 6 and out["convertible"] == 4
    by_fn = {s["function"]: s for s in out["sites"]}
    assert by_fn["triage_ticket"]["kind"] == "label" and by_fn["triage_ticket"]["convertible"]
    assert by_fn["draft_reply"]["kind"] == "generate" and not by_fn["draft_reply"]["convertible"]
    assert "re-index" in by_fn["embed_texts"]["reason"]
    json.dumps(out)


def test_scan_repo_via_call_tool_is_json(helpdesk):
    result = anyio.run(mcp_server.mcp.call_tool, "scan_repo", {"path": str(helpdesk)})
    assert json.loads(result.content[0].text)["count"] == 6


def test_scan_repo_missing_path(tmp_path):
    assert "no such path" in mcp_server.scan_repo(str(tmp_path / "nope"))["error"]


def test_explain_site(helpdesk):
    out = mcp_server.explain_site(str(helpdesk), "is_spam")  # a unique substring of the id works
    assert out["id"] == "helpdesk/spam.py::is_spam:7" and out["kind"] == "yes_no"
    assert "def is_spam" in out["snippet"] and "> " in out["snippet"]
    assert out["why"] and "spam" in out["prompt"]
    assert "ambiguous" in mcp_server.explain_site(str(helpdesk), "faq.py")["error"]
    assert "unknown" in mcp_server.explain_site(str(helpdesk), "nope")["error"]


def test_preview_rewrite_writes_nothing(helpdesk):
    before = {p: p.read_bytes() for p in helpdesk.rglob("*") if p.is_file()}
    out = mcp_server.preview_rewrite(str(helpdesk), "triage_ticket")
    assert out["target_model"] == "fastino/GLiNER2.5-Decide"
    assert "+from _tailorcut import sie_client" in out["diff"]
    assert "+    resp = sie_client.label(" in out["diff"]
    assert "-    resp = llm.openai_client().chat.completions.create(" in out["diff"]
    assert {p: p.read_bytes() for p in helpdesk.rglob("*") if p.is_file()} == before
    assert mcp_server.preview_rewrite(str(helpdesk), "draft_reply")["convertible"] is False


def test_preview_rewrite_result_parses(helpdesk):
    out = mcp_server.preview_rewrite(str(helpdesk), "extract_order_details")
    new = "".join(l[1:] for l in out["diff"].splitlines(keepends=True)[2:] if l[:1] in " +")
    assert "sie_client.extract(" in new


def test_offline_tools_never_run_project_code(tmp_path):
    marker = tmp_path / "ran"
    (tmp_path / "app.py").write_text(
        f"open({str(marker)!r}, 'w').write('x')\n"
        "from openai import OpenAI\n"
        "def is_spam(m):\n"
        "    r = OpenAI().chat.completions.create(model='gpt-4o', messages=[{'role': 'user', 'content': "
        "f'Is this spam? Answer yes or no.\\n{m}'}])\n"
        "    return r.choices[0].message.content.strip().lower().startswith('yes')\n")
    sites = mcp_server.scan_repo(str(tmp_path))["sites"]
    assert sites
    for s in sites:
        mcp_server.explain_site(str(tmp_path), s["id"])
        mcp_server.preview_rewrite(str(tmp_path), s["id"])
    assert not marker.exists()


def test_run_gate_without_key(helpdesk, monkeypatch):
    monkeypatch.delenv("SIE_API_KEY", raising=False)
    out = anyio.run(mcp_server.mcp.call_tool, "run_gate", {"path": str(helpdesk), "site_id": "is_spam"})
    assert "SIE_API_KEY is not set" in json.loads(out.content[0].text)["error"]
    assert not (helpdesk / ".tailorcut").exists()


def test_cli_has_mcp_command(capsys):
    from tailorcut import cli

    with pytest.raises(SystemExit):
        cli.main(["mcp", "--help"])
    assert "run_gate" in capsys.readouterr().out
