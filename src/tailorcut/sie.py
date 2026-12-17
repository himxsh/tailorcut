"""Tailorcut's own calls to SIE: chat models (OpenAI-compatible endpoint) and the native SDK.

Every call records the credits SIE reports in its reply, under a purpose (samples, before,
convert, escalate, after), so a run can say what it cost to migrate a repo, not just what the
migrated code costs.
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

DEFAULT_BASE_URL = "https://api.superlinked.com/v1"


def load_env(start: Path | None = None) -> None:
    """Load SIE_API_KEY from .env in the working directory or the Tailorcut checkout."""
    load_dotenv(Path.cwd() / ".env")
    load_dotenv(Path(__file__).resolve().parents[2] / ".env")
    if start:
        load_dotenv(Path(start) / ".env")


def api_key() -> str:
    load_env()
    key = os.environ.get("SIE_API_KEY", "").strip()
    if not key:
        raise RuntimeError("SIE_API_KEY is not set: put it in .env (see .env.example)")
    return key


def base_url() -> str:
    return os.environ.get("SIE_BASE_URL", "").strip() or DEFAULT_BASE_URL


@dataclass
class Ledger:
    """Credits and calls per purpose. Thread-safe; one per run.

    `credits` is what was billed. `replayed` is the list cost of specialist requests the gate's dev cache
    answered for free (kept apart so "this run spent" is not overstated)."""

    credits: dict[str, float] = field(default_factory=lambda: defaultdict(float))
    calls: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    replayed: dict[str, float] = field(default_factory=lambda: defaultdict(float))
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def add(self, purpose: str, credits: float, calls: int = 1, replayed: float = 0.0) -> None:
        """Record `credits` metered on `calls` calls, of which `replayed` came from the cache (not billed)."""
        replayed = min(max(replayed, 0.0), credits)
        with self._lock:
            self.credits[purpose] += credits - replayed
            self.calls[purpose] += calls
            if replayed:
                self.replayed[purpose] += replayed

    def to_dict(self) -> dict:
        return {"credits": dict(self.credits), "calls": dict(self.calls), "total_credits": sum(self.credits.values()),
                "replayed_credits": dict(self.replayed), "total_replayed_credits": sum(self.replayed.values())}


LEDGER = Ledger()

_openai = None
_sie = None
_lock = threading.Lock()


def openai_client():
    global _openai
    with _lock:
        if _openai is None:
            from openai import OpenAI

            _openai = OpenAI(api_key=api_key(), base_url=base_url(), timeout=120, max_retries=2)
    return _openai


def sie_client():
    global _sie
    with _lock:
        if _sie is None:
            from sie_sdk import SIEClient

            _sie = SIEClient(api_key=api_key(), timeout_s=600)
    return _sie


def usage_credits(usage: Any) -> float:
    """credits_charged from an OpenAI-SDK usage object or a dict."""
    if usage is None:
        return 0.0
    if not isinstance(usage, dict):
        usage = usage.model_dump() if hasattr(usage, "model_dump") else vars(usage)
    return float(usage.get("credits_charged") or 0)


@dataclass
class ChatReply:
    content: str
    credits: float
    seconds: float
    tool_calls: list[dict]
    message: dict  # the assistant message, ready to append to a conversation


def chat(model: str, messages: list[dict], *, purpose: str, tools: list[dict] | None = None,
         response_format: dict | None = None, temperature: float | None = 0, max_tokens: int | None = 8192,
         retries: int = 2) -> ChatReply:
    kwargs: dict[str, Any] = {"model": model, "messages": messages}
    if tools:
        kwargs["tools"] = tools
    if response_format:
        kwargs["response_format"] = response_format
    if temperature is not None:
        kwargs["temperature"] = temperature
    if max_tokens:
        kwargs["max_tokens"] = max_tokens
    last: Exception | None = None
    for attempt in range(retries + 1):
        start = time.time()
        try:
            resp = openai_client().chat.completions.create(**kwargs)
        except Exception as exc:  # network blips, cold starts, 5xx after the SDK's own retries
            last = exc
            time.sleep(2 * (attempt + 1))
            continue
        credits = usage_credits(resp.usage)
        LEDGER.add(purpose, credits)
        msg = resp.choices[0].message
        calls = [
            {"id": tc.id, "name": tc.function.name, "arguments": tc.function.arguments}
            for tc in (msg.tool_calls or [])
        ]
        message: dict[str, Any] = {"role": "assistant", "content": msg.content or ""}
        if calls:
            message["tool_calls"] = [
                {"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": c["arguments"]}}
                for c in calls
            ]
        return ChatReply(msg.content or "", credits, time.time() - start, calls, message)
    raise RuntimeError(f"SIE chat call to {model} failed: {last}")


def chat_json(model: str, messages: list[dict], schema: dict, *, purpose: str, name: str = "reply",
              temperature: float | None = 0, retries: int = 2, max_tokens: int = 8192) -> tuple[dict, float]:
    """A chat call constrained to a JSON schema. Returns (parsed, credits)."""
    rf = {"type": "json_schema", "json_schema": {"name": name, "strict": True, "schema": schema}}
    total = 0.0
    last = ""
    for _ in range(retries + 1):
        reply = chat(model, messages, purpose=purpose, response_format=rf, temperature=temperature,
                     max_tokens=max_tokens)
        total += reply.credits
        last = reply.content
        try:
            return json.loads(_strip_fence(reply.content)), total
        except json.JSONDecodeError:
            continue
    raise RuntimeError(f"{model} did not return valid JSON: {last[:200]}")


def _strip_fence(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else text
        text = text.rsplit("```", 1)[0]
    return text.strip()


def list_models() -> list[dict]:
    """Every model SIE Serverless offers, as plain dicts."""
    import httpx

    resp = httpx.get(f"{base_url()}/models", headers={"Authorization": f"Bearer {api_key()}"}, timeout=60)
    resp.raise_for_status()
    body = resp.json()
    return body.get("models") or body.get("data") or []


# ------------------------------------------------------------ budget guard


class BudgetExceeded(RuntimeError):
    pass


def balance() -> dict:
    """The account's balance from GET /v1/usage, in credits and dollars."""
    import httpx

    resp = httpx.get(f"{base_url()}/usage", headers={"Authorization": f"Bearer {api_key()}"}, timeout=30)
    resp.raise_for_status()
    body = resp.json()
    credits = float(body.get("balance_decimal") or body.get("balance") or 0)
    return {"credits": credits, "usd": credits * CREDIT_USD,
            "key_spent_credits": float((body.get("key") or {}).get("spent_credits_decimal") or 0)}


CREDIT_USD = 0.00001
STOP_BELOW_USD = float(os.environ.get("TAILORCUT_STOP_BELOW_USD", "10"))


def check_budget(stop_below_usd: float | None = None) -> dict:
    """Raise BudgetExceeded if the SIE balance is under the floor (default $10, rules.yaml budget)."""
    floor = STOP_BELOW_USD if stop_below_usd is None else stop_below_usd
    info = balance()
    if info["usd"] < floor:
        raise BudgetExceeded(f"SIE balance ${info['usd']:.2f} is below the ${floor:.2f} floor: stopping")
    return info
