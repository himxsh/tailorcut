"""Offline tests for the invoice demo: a fake client returns canned replies."""

from types import SimpleNamespace

import pytest

from invoices import disputes, expenses, inbox, llm, parse, risk


class FakeClient:
    def __init__(self, replies):
        self.replies = list(replies)
        self.requests = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.requests.append(kwargs)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=self.replies.pop(0)))])


@pytest.fixture
def fake(monkeypatch):
    def install(*replies):
        client = FakeClient(replies)
        monkeypatch.setattr(llm, "client", lambda: client)
        return client

    return install


def test_categorize_expense(fake):
    fake("Office Supplies", "catering")
    assert expenses.categorize_expense("2x toner cartridges") == "office_supplies"
    assert expenses.categorize_expense("Team lunch") == "other"


def test_payment_reminder(fake):
    fake("True", "false")
    assert inbox.is_payment_reminder("Your invoice INV-9 is 30 days overdue") is True
    assert inbox.is_payment_reminder("Thanks for your order") is False


def test_parse_invoice(fake):
    fake('{"invoice_number": "INV-204", "vendor": "Acme Ltd", "total": "$1,200.00", "due_date": null, "extra": 1}')
    assert parse.parse_invoice("...") == {
        "invoice_number": "INV-204", "vendor": "Acme Ltd", "total": "$1,200.00", "due_date": None}


def test_fraud_risk_defaults_to_high(fake):
    fake("Medium", "unsure")
    assert risk.fraud_risk("inv", "history") == "medium"
    assert risk.fraud_risk("inv", "history") == "high"


def test_draft_dispute(fake):
    fake("Dear Acme, ...")
    assert disputes.draft_dispute("inv", "the amount is wrong").startswith("Dear")
