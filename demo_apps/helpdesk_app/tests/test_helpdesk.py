"""Offline tests for the demo app: fake SDK clients return canned replies."""

from types import SimpleNamespace

import pytest

from helpdesk import faq, llm, orders, replies, spam, triage


class FakeOpenAI:
    """Answers chat calls with the next canned reply and records every request."""

    def __init__(self, replies=(), embedding_dim=3):
        self.replies = list(replies)
        self.requests = []
        self.embedding_dim = embedding_dim
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._chat))
        self.embeddings = SimpleNamespace(create=self._embed)

    def _chat(self, **kwargs):
        self.requests.append(kwargs)
        content = self.replies.pop(0)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])

    def _embed(self, **kwargs):
        self.requests.append(kwargs)
        return SimpleNamespace(
            data=[SimpleNamespace(embedding=[0.1] * self.embedding_dim) for _ in kwargs["input"]]
        )


class FakeAnthropic:
    def __init__(self, replies=()):
        self.replies = list(replies)
        self.requests = []
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kwargs):
        self.requests.append(kwargs)
        return SimpleNamespace(content=[SimpleNamespace(text=self.replies.pop(0))])


@pytest.fixture
def fake_openai(monkeypatch):
    def install(*canned, embedding_dim=3):
        fake = FakeOpenAI(canned, embedding_dim)
        monkeypatch.setattr(llm, "openai_client", lambda: fake)
        return fake

    return install


@pytest.fixture
def fake_anthropic(monkeypatch):
    def install(*canned):
        fake = FakeAnthropic(canned)
        monkeypatch.setattr(llm, "anthropic_client", lambda: fake)
        return fake

    return install


def test_triage_returns_known_label(fake_openai):
    fake_openai("  Billing\n")
    assert triage.triage_ticket("I was charged twice") == "billing"


def test_triage_falls_back_on_unknown_label(fake_openai):
    fake_openai("refunds")
    assert triage.triage_ticket("Where is my refund?") == triage.FALLBACK


def test_spam_yes_and_no(fake_anthropic):
    fake_anthropic("Yes.", "no")
    assert spam.is_spam("WIN A FREE CRUISE") is True
    assert spam.is_spam("My invoice is wrong") is False


def test_extract_order_details(fake_openai):
    fake_openai('{"order_id": "A-1001", "product": "Desk lamp", "order_date": "2026-11-30", "amount": null}')
    assert orders.extract_order_details("Order A-1001, the desk lamp, arrived broken") == {
        "order_id": "A-1001",
        "product": "Desk lamp",
        "order_date": "2026-11-30",
        "amount": None,
    }


def test_rank_faqs_drops_unknown_ids_and_caps_k(fake_openai):
    fake_openai('["f2", "nope", "f1", "f3"]')
    faqs = {"f1": "How do refunds work?", "f2": "Reset your password", "f3": "Change your plan"}
    assert faq.rank_faqs("I can't log in", faqs, k=2) == ["f2", "f1"]


def test_embed_texts_one_vector_per_text(fake_openai):
    fake_openai(embedding_dim=4)
    vectors = faq.embed_texts(["a", "b"])
    assert len(vectors) == 2 and all(len(v) == 4 for v in vectors)


def test_draft_reply_passes_text_through(fake_openai):
    fake = fake_openai("Hi Sam, sorry about that. — Support Team")
    assert replies.draft_reply("Broken lamp", "Sam").startswith("Hi Sam")
    assert "Sam" in fake.requests[0]["messages"][1]["content"]
