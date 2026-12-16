"""Clients, created on first use. OPENAI_API_KEY / OPENAI_BASE_URL point the OpenAI SDK (and ChatOpenAI) at SIE."""

import os

MODEL = os.environ.get("GRADER_MODEL", "gpt-4o-mini")  # a hosted model name: Tailorcut replays it on SIE

_client = None


def openai_client():
    global _client
    if _client is None:
        from openai import OpenAI

        _client = OpenAI(max_retries=4)
    return _client
