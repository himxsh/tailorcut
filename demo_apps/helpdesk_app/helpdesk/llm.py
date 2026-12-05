"""SDK clients, created on first use so tests can swap in fakes."""

import os

MODEL = os.environ.get("HELPDESK_MODEL", "gpt-5-mini")
CLAUDE_MODEL = os.environ.get("HELPDESK_CLAUDE_MODEL", "claude-haiku-5-5")

_openai = None
_anthropic = None


def openai_client():
    global _openai
    if _openai is None:
        from openai import OpenAI

        _openai = OpenAI()
    return _openai


def anthropic_client():
    global _anthropic
    if _anthropic is None:
        from anthropic import Anthropic

        _anthropic = Anthropic()
    return _anthropic
