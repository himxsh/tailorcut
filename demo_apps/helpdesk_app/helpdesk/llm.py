"""The chat client, created on first use so tests can swap in a fake.

The app talks to DeepSeek V4.1 Flash through SIE's OpenAI-compatible endpoint: the "before"
model that Tailorcut migrates call sites away from.
"""

import os

MODEL = os.environ.get("HELPDESK_MODEL", "deepseek-ai/DeepSeek-V4.1-Flash-1017")
EMBEDDING_MODEL = os.environ.get("HELPDESK_EMBEDDING_MODEL", "BAAI/bge-m3")

_openai = None


def openai_client():
    global _openai
    if _openai is None:
        from openai import OpenAI

        _openai = OpenAI(
            api_key=os.environ["SIE_API_KEY"].strip(),
            base_url=os.environ.get("SIE_BASE_URL") or "https://api.superlinked.com/v1",
            max_retries=4,
        )
    return _openai
