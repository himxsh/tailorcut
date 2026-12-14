"""The chat client: DeepSeek V4.1 Flash on SIE's OpenAI-compatible endpoint (the "before" model)."""

import os

MODEL = os.environ.get("BENCH_MODEL", "deepseek-ai/DeepSeek-V4.1-Flash-1017")

_client = None


def client():
    global _client
    if _client is None:
        from openai import OpenAI

        _client = OpenAI(api_key=os.environ["SIE_API_KEY"].strip(),
                         base_url=os.environ.get("SIE_BASE_URL") or "https://api.superlinked.com/v1",
                         max_retries=4)
    return _client
