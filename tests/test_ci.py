"""The GitHub Action and `tailorcut ci`. Offline: no SIE, no git push, no gh, no network."""

import ast
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from tailorcut import ci, cli, rewrite
from tailorcut.classify import classify
from tailorcut.config import load_rules
from tailorcut.scan import scan_path

ROOT = Path(__file__).resolve().parents[1]
HELPDESK = ROOT / "demo_apps" / "helpdesk_app"
RULES = load_rules(ROOT / "rules.yaml")


@pytest.fixture
def gh_env(tmp_path, monkeypatch):
    """Fresh GITHUB_OUTPUT / GITHUB_STEP_SUMMARY files and no inherited Actions/Tailorcut variables."""
    for name in list(ci.INPUTS.values()) + ["GITHUB_WORKSPACE", "GITHUB_REPOSITORY", "GITHUB_BASE_REF",
                                            "GITHUB_REF_NAME", "GITHUB_SERVER_URL", "GH_TOKEN", "RUNNER_TEMP"]:
        monkeypatch.delenv(name, raising=False)
    out, summary = tmp_path / "gh_output", tmp_path / "gh_summary"
    out.touch(), summary.touch()
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    monkeypatch.setenv("TAILORCUT_RULES", str(ROOT / "rules.yaml"))
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path / "runner_temp"))
    monkeypatch.setenv("TAILORCUT_HOME", str(tmp_path / "home"))
    return out, summary


def outputs(path: Path) -> dict:
    return dict(line.split("=", 1) for line in path.read_text().splitlines() if "=" in line)


# ---------------------------------------------------------------- action.yml


def test_action_yml_inputs_and_outputs_match_the_script():
    action = yaml.safe_load((ROOT / "action.yml").read_text())
    assert action["runs"]["using"] == "composite"
    assert set(action["inputs"]) == set(ci.INPUTS) | set(ci.SETUP_INPUTS)
    assert set(action["outputs"]) == set(ci.OUTPUTS)
    assert action["inputs"]["mode"]["default"] == "scan"
    run_step = next(s for s in action["runs"]["steps"] if s.get("id") == "tailorcut")
    for name, env in ci.INPUTS.items():  # every input reaches the script through the variable it reads
        assert run_step["env"][env] == "${{ inputs.%s }}" % name
        assert "${{" not in run_step["run"]  # inputs never interpolated into the shell script
    for name in ci.OUTPUTS:
        assert action["outputs"][name]["value"] == "${{ steps.tailorcut.outputs.%s }}" % name
    assert "tailorcut\" ci" in run_step["run"] or "tailorcut ci" in run_step["run"]


def test_example_workflow_is_manual_and_weekly_with_write_permissions():
    wf = yaml.safe_load((ROOT / "examples" / "workflows" / "tailorcut.yml").read_text())
    on = wf[True] if True in wf else wf["on"]  # PyYAML reads the bare key `on` as True
    assert "workflow_dispatch" in on and on["schedule"][0]["cron"]
    assert wf["permissions"] == {"contents": "write", "pull-requests": "write"}
    step = next(s for s in wf["jobs"]["tailorcut"]["steps"] if s.get("uses", "").startswith("himxsh/tailorcut@"))
    assert set(step["with"]) <= set(ci.INPUTS) | set(ci.SETUP_INPUTS)
    assert "secrets.SIE_API_KEY" in step["with"]["sie-api-key"]
    assert not (ROOT / ".github" / "workflows" / "tailorcut.yml").exists()


# ---------------------------------------------------------------- outputs and summary


def test_write_outputs_and_summary_append(tmp_path):
    out, summary = tmp_path / "o", tmp_path / "s"
    ci.write_outputs({"sites-found": 3, "pr-url": None}, str(out))
    ci.write_outputs({"note": "a\nb"}, str(out))
    assert out.read_text() == "sites-found=3\npr-url=\nnote<<TAILORCUT_EOF\na\nb\nTAILORCUT_EOF\n"
    ci.write_summary("## one", str(summary))
    ci.write_summary("## two\n\n", str(summary))
    assert summary.read_text() == "## one\n## two\n"


def test_outputs_are_skipped_when_not_in_actions(monkeypatch):
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    ci.write_outputs({"x": 1})
    ci.write_summary("hi")


def test_split_paths():
    assert ci.split_paths("") == ["."]
    assert ci.split_paths("a, b\nc  d") == ["a", "b", "c", "d"]


# ---------------------------------------------------------------- scan mode


def _fixture_app(root: Path) -> Path:
    app = root / "repo" / "app"
    app.mkdir(parents=True)
    (app / "__init__.py").write_text("")
    (app / "support.py").write_text(
        "from openai import OpenAI\n\nclient = OpenAI()\n\n\n"
        "def is_spam(message: str) -> bool:\n"
        "    resp = client.chat.completions.create(\n"
        "        model='gpt-4o-mini',\n"
        "        messages=[{'role': 'user', 'content': f'Is this message spam? Answer yes or no.\\n\\n{message}'}],\n"
        "    )\n"
        "    return resp.choices[0].message.content.strip().lower().startswith('yes')\n\n\n"
        "def write_poem(topic: str) -> str:\n"
        "    resp = client.chat.completions.create(\n"
        "        model='gpt-4o',\n"
        "        messages=[{'role': 'user', 'content': f'Write a long poem about {topic}.'}],\n"
        "    )\n"
        "    return resp.choices[0].message.content\n")
    return root / "repo"


def test_scan_mode_needs_no_keys(gh_env, tmp_path, monkeypatch):
    monkeypatch.delenv("SIE_API_KEY", raising=False)
    monkeypatch.setattr(ci, "gate_sites", lambda *a, **k: pytest.fail("scan mode must not gate"))
    repo = _fixture_app(tmp_path)
    monkeypatch.setenv("GITHUB_WORKSPACE", str(repo))
    assert cli.main(["ci", "--mode", "scan"]) == 0
    out, summary = gh_env
    assert outputs(out) == {"sites-found": "2", "convertible": "1", "migrated": "0", "pr-url": ""}
    md = summary.read_text()
    assert md.startswith("## Tailorcut (scan)")
    assert "`app/support.py:7` `is_spam()`" in md and "yes_no" in md
    assert "open-ended generation" in md


def test_scan_mode_on_the_demo_apps(gh_env, monkeypatch):
    monkeypatch.delenv("SIE_API_KEY", raising=False)
    assert cli.main(["ci", "--workspace", str(ROOT / "demo_apps"), "--paths", "helpdesk_app,invoice_app"]) == 0
    got = outputs(gh_env[0])
    assert got["sites-found"] == "11" and got["convertible"] == "8" and got["migrated"] == "0"


def test_missing_path_is_a_real_error(gh_env, tmp_path, capsys):
    assert cli.main(["ci", "--workspace", str(tmp_path), "--paths", "nope"]) == 2
    assert "::error::path not found" in capsys.readouterr().out


def test_gate_mode_without_a_key_fails_clearly(gh_env, tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("SIE_API_KEY", raising=False)
    monkeypatch.setattr(ci, "gate_sites", lambda *a, **k: pytest.fail("must not gate without a key"))
    assert cli.main(["ci", "--mode", "gate", "--workspace", str(_fixture_app(tmp_path))]) == 2
    assert "needs sie-api-key" in capsys.readouterr().out


def test_gate_mode_with_nothing_passing_does_not_fail(gh_env, tmp_path, monkeypatch):
    monkeypatch.setenv("SIE_API_KEY", "test-key")
    repo = _fixture_app(tmp_path)

    def fake_gate(scanned, rules, n, workdir):
        assert n == 40
        (site, cls), = [(s, c) for s, c in scanned[0]["sites"] if s.function == "is_spam"]
        return [{"_root": str(scanned[0]["root"]), "site": site.to_dict(), "classification": cls.to_dict(),
                 "status": "rejected", "reason": "held-out agreement 80.0% < 95%", "held_out_gate": {
                     "agreement": 0.8, "cost": {"saving": 0.7}}}], None

    monkeypatch.setattr(ci, "gate_sites", fake_gate)
    assert cli.main(["ci", "--mode", "pr", "--workspace", str(repo), "--samples", "40"]) == 0
    out, summary = gh_env
    assert outputs(out) == {"sites-found": "2", "convertible": "1", "migrated": "0", "pr-url": ""}
    md = summary.read_text()
    assert "**rejected**: held-out agreement 80.0% < 95%" in md and "80.0%" in md
    assert "no pull request was opened" in md


# ---------------------------------------------------------------- pr mode (git, push and gh mocked)


def _migrated(root: Path, site, spec) -> dict:
    held = {"passed": True, "kind": spec["kind"], "n": 2, "agreement": 1.0, "adjusted_agreement": 1.0,
            "threshold": 0.95, "before_accuracy": 1.0, "after_accuracy": 1.0, "errors": 0, "reasons": [],
            "failures": [], "score": 1.0,
            "cost": {"before_credits_per_call": 10.0, "after_credits_per_call": 2.0, "before_ms": 900,
                     "after_ms": 120, "saving": 0.8},
            "records": [{"id": "1", "args": {"x": "y"}, "gold": None, "before": "a", "after": "a"}]}
    return {"_root": str(root), "site": site.to_dict(), "classification": classify(site, RULES).to_dict(),
            "status": "migrated", "reason": "held-out agreement 100.0%",
            "samples": {"n": 4, "source": "synthetic", "tune": 2, "held_out": 2, "writer": "m"},
            "attempts": [{"by": "first", "model": "m", "gate": held, "problems": []}], "escalation": None,
            "spec": spec, "tune_gate": held, "held_out_gate": held, "credits": {}}


SPECS = {
    "triage_ticket": {"kind": "label", "model": "fastino/GLiNER2.5-Decide", "text": "body", "instructions": "?",
                      "options": {"billing": "money", "bug": "broken"}, "reply_as": {"billing": "billing", "bug": "bug"}},
    "is_spam": {"kind": "yes_no", "model": "fastino/GLiNER2.5-Decide", "text": "message", "instructions": "Spam?",
                "options": {"spam": "ads", "not_spam": "real"}, "reply_as": {"spam": "yes", "not_spam": "no"}},
}


@pytest.fixture
def pr_repo(tmp_path):
    repo = tmp_path / "userrepo"
    shutil.copytree(HELPDESK, repo / "helpdesk_app", ignore=shutil.ignore_patterns("__pycache__", ".tailorcut"))
    return repo


def test_pr_mode_branches_commits_pushes_and_opens_one_pr(gh_env, pr_repo, monkeypatch):
    monkeypatch.setenv("SIE_API_KEY", "test-key")
    monkeypatch.setenv("GITHUB_REPOSITORY", "someone/userrepo")
    monkeypatch.setenv("GITHUB_REF_NAME", "main")
    app = pr_repo / "helpdesk_app"

    def fake_gate(scanned, rules, n, workdir):
        sites = {s.function: s for s, _ in scanned[0]["sites"]}
        return [_migrated(scanned[0]["root"], sites[f], SPECS[f]) for f in ("triage_ticket", "is_spam")], None

    calls = []

    def fake_run(cmd, **kw):
        calls.append((cmd, kw))
        if cmd[:2] == ["git", "rev-parse"] and "--show-toplevel" in cmd:
            return subprocess.CompletedProcess(cmd, 0, f"{pr_repo}\n", "")
        if cmd[:2] == ["git", "rev-parse"]:
            return subprocess.CompletedProcess(cmd, 0, "abc1234\n", "")
        if cmd[:3] == ["gh", "pr", "create"]:
            body = Path(cmd[cmd.index("--body-file") + 1]).read_text()
            calls[-1] = (cmd, {**kw, "body": body})
            return subprocess.CompletedProcess(cmd, 0, "https://github.com/someone/userrepo/pull/7\n", "")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(ci, "gate_sites", fake_gate)
    monkeypatch.setattr(ci.subprocess, "run", fake_run)
    rc = cli.main(["ci", "--mode", "pr", "--workspace", str(pr_repo), "--paths", "helpdesk_app",
                   "--github-token", "ghs_testtoken"])
    assert rc == 0
    got = outputs(gh_env[0])
    assert got["migrated"] == "2" and got["pr-url"] == "https://github.com/someone/userrepo/pull/7"
    assert "Pull request: https://github.com/someone/userrepo/pull/7" in gh_env[1].read_text()

    cmds = [c for c, _ in calls]
    assert ["git", "checkout", "-B", "tailorcut/convert-abc1234"] in cmds
    add = next(c for c in cmds if c[:2] == ["git", "add"])
    assert "helpdesk_app/helpdesk/triage.py" in add and "helpdesk_app/helpdesk/spam.py" in add
    assert "helpdesk_app/_tailorcut/sie_client.py" in add and "-A" not in add
    assert not any(".tailorcut/" in a for a in add)  # only the PR's files, never the work dir
    commit = next(c for c in cmds if "commit" in c)
    assert commit[commit.index("-m") + 1] == "Move 2 LLM calls to specialist models on SIE"
    push = next(c for c in cmds if "push" in c)
    assert push[-2:] == ["https://github.com/someone/userrepo.git", "HEAD:refs/heads/tailorcut/convert-abc1234"]
    assert "ghs_testtoken" not in " ".join(push)  # sent base64 in a header, not in the URL
    assert any(a.startswith("http.https://github.com/.extraheader=AUTHORIZATION: basic ") for a in push)
    create, kw = next((c, k) for c, k in calls if c[:3] == ["gh", "pr", "create"])
    assert create[create.index("--base") + 1] == "main"
    assert create[create.index("--head") + 1] == "tailorcut/convert-abc1234"
    assert create[create.index("--repo") + 1] == "someone/userrepo"
    assert kw["env"]["GH_TOKEN"] == "ghs_testtoken"
    assert "triage_ticket()" in kw["body"] and "is_spam()" in kw["body"] and "80% less" in kw["body"]
    assert kw["body"].count("Generated with [Claude Code]") == 1

    # both rewrites landed on disk and parse; the original call is gone from each
    for f in ("triage.py", "spam.py"):
        text = (app / "helpdesk" / f).read_text()
        ast.parse(text)
        assert rewrite.HELPER_IMPORT in text and "chat.completions.create" not in text
    assert (app / "tests" / "tailorcut").is_dir()


def test_two_rewrites_in_one_file_are_combined(tmp_path):
    repo = tmp_path / "r"
    (repo / "pkg").mkdir(parents=True)
    (repo / "pkg" / "__init__.py").write_text("")
    (repo / "pkg" / "two.py").write_text(
        '"""Two calls."""\nfrom openai import OpenAI\n\nclient = OpenAI()\n\n\n'
        "def is_spam(message):\n"
        "    resp = client.chat.completions.create(model='m', messages=[{'role': 'user', "
        "'content': f'Is this spam? Answer yes or no. {message}'}])\n"
        "    return resp.choices[0].message.content.strip().lower().startswith('yes')\n\n\n"
        "def is_urgent(message):\n"
        "    resp = client.chat.completions.create(model='m', messages=[{'role': 'user', "
        "'content': f'Is this urgent? Answer yes or no. {message}'}])\n"
        "    return resp.choices[0].message.content.strip().lower().startswith('yes')\n")
    sites, _ = scan_path(repo, RULES["call_patterns"])
    assert len(sites) == 2
    spec = lambda text: {"kind": "yes_no", "model": "fastino/GLiNER2.5-Decide", "text": text, "instructions": "?",
                         "options": {"y": "y", "n": "n"}, "reply_as": {"y": "yes", "n": "no"}}
    runs = [_migrated(repo, s, spec("message")) for s in sites]
    text = ci.build_changes(runs, RULES)[repo / "pkg" / "two.py"]
    ast.parse(text)
    assert text.count(rewrite.HELPER_IMPORT) == 1 and "chat.completions.create" not in text
