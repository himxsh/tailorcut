"""`tailorcut balance`. Offline: sie.balance is monkeypatched, so no network and no real key."""

import json
from pathlib import Path

import httpx
import pytest

from tailorcut import cli, sie

ROOT = Path(__file__).resolve().parents[1]
RULES = str(ROOT / "rules.yaml")


@pytest.fixture
def fake_balance(monkeypatch):
    def install(credits=1_234_567.0, spent=2_500.0):
        info = {"credits": credits, "usd": credits * sie.CREDIT_USD, "key_spent_credits": spent}
        monkeypatch.setattr(sie, "balance", lambda: dict(info))
        return info

    return install


def main(*argv: str) -> int:
    return cli.main(["--rules", RULES, *argv])


def test_three_plain_lines(fake_balance, capsys):
    fake_balance()
    assert main("balance") == 0
    out = capsys.readouterr().out.splitlines()
    assert len(out) == 3
    assert out[0] == "Balance: $12.35 (1,234,567 credits)"
    assert out[1] == "This key has spent 2,500 credits ($0.03)"
    assert out[2] == "Budget floor: $10.00; runs are allowed"


def test_json_is_one_object_with_exactly_the_expected_keys(fake_balance, capsys):
    fake_balance()
    assert main("balance", "--json") == 0
    body = json.loads(capsys.readouterr().out)
    assert body == {"credits": 1_234_567.0, "usd": 12.34567, "key_spent_credits": 2_500.0,
                    "stop_below_usd": 10.0, "below_floor": False}


def test_below_the_floor_exits_3(fake_balance, capsys):
    fake_balance(credits=90_000)
    assert main("balance") == 3
    assert "runs will stop" in capsys.readouterr().out.splitlines()[-1]


def test_below_the_floor_in_json(fake_balance, capsys):
    fake_balance(credits=90_000)
    assert main("balance", "--json") == 3
    assert json.loads(capsys.readouterr().out)["below_floor"] is True


def test_exactly_at_the_floor_is_allowed(fake_balance, capsys):
    fake_balance(credits=1_000_000)  # $10.00
    assert main("balance") == 0
    assert "runs are allowed" in capsys.readouterr().out


def test_global_rules_option_sets_the_floor(tmp_path, fake_balance, capsys):
    fake_balance(credits=1_000_000)  # $10.00, above the default floor
    rules = tmp_path / "rules.yaml"
    rules.write_text((ROOT / "rules.yaml").read_text().replace("stop_below_usd: 10", "stop_below_usd: 20"))
    assert cli.main(["--rules", str(rules), "balance"]) == 3
    assert "Budget floor: $20.00; runs will stop" in capsys.readouterr().out


def test_missing_key_is_one_stderr_line_and_exit_2(monkeypatch, capsys):
    def boom():
        raise RuntimeError("SIE_API_KEY is not set: put it in .env (see .env.example)")

    monkeypatch.setattr(sie, "balance", boom)
    assert main("balance") == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.splitlines() == ["SIE_API_KEY is not set: put it in .env (see .env.example)"]


def test_failed_request_is_one_stderr_line_and_exit_2(monkeypatch, capsys):
    def boom():
        raise ConnectionError("connection refused")

    monkeypatch.setattr(sie, "balance", boom)
    assert main("balance", "--json") == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert len(captured.err.splitlines()) == 1
    assert "could not read the SIE balance" in captured.err
    assert "Traceback" not in captured.err


def test_http_status_error_is_one_stderr_line_and_exit_2(monkeypatch, capsys):
    request = httpx.Request("GET", "https://api.sie.example/v1/balance")
    response = httpx.Response(503, request=request)
    with pytest.raises(httpx.HTTPStatusError) as raised:
        response.raise_for_status()

    def boom():
        raise raised.value

    monkeypatch.setattr(sie, "balance", boom)
    assert main("balance") == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    err = captured.err.splitlines()
    assert len(err) == 1
    assert "could not read the SIE balance: Server error '503 Service Unavailable' for url" in err[0]
    assert "For more information check" not in captured.err


def test_empty_exception_message_is_one_stderr_line_and_exit_2(monkeypatch, capsys):
    def boom():
        raise ValueError("")

    monkeypatch.setattr(sie, "balance", boom)
    assert main("balance") == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.splitlines() == ["could not read the SIE balance: ValueError"]
