# SPDX-License-Identifier: MIT
# Copyright 2026 Himesh. This helper file, which Tailorcut copies into your codebase, is licensed
# under the MIT License (https://opensource.org/license/mit) so you can use, change and ship it
# freely. The Tailorcut tool itself is licensed under FSL-1.1-ALv2.
"""Specialist-model calls on Superlinked SIE, added by Tailorcut.

Each function stands in for one LLM call and returns an object shaped like that SDK's reply
(`.choices[0].message.content`, `.content[0].text` or `.output_text`), so the code that reads
the reply did not have to change. Needs `sie-sdk` and SIE_API_KEY in the environment.

Generated file: re-run Tailorcut instead of editing it by hand.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import threading
from contextvars import ContextVar
from datetime import datetime
from types import SimpleNamespace
from typing import Any, Iterable

_client = None
_lock = threading.Lock()
# Per thread and per asyncio task: concurrent awaited calls on one event loop each keep their own meter.
_meter: ContextVar[dict | None] = ContextVar("tailorcut_sie_meter", default=None)


def _sie():
    global _client
    with _lock:
        if _client is None:
            from sie_sdk import SIEClient

            _client = SIEClient(api_key=os.environ["SIE_API_KEY"].strip(), timeout_s=600)
    return _client


# ------------------------------------------------------------ metering and an optional dev cache
# Tailorcut's gate sets TAILORCUT_SIE_CACHE so re-scoring a conversion does not pay twice.
# Production code never sets it.


def _empty_meter() -> dict:
    return {"credits": 0.0, "calls": 0, "raw": None, "cached_credits": 0.0}


def take_meter() -> dict:
    """Credits, calls and the last raw model output on this thread (or asyncio task) since the last take_meter().
    cached_credits: the part of credits that the dev cache replayed, so it was not billed again."""
    meter = _meter.get() or _empty_meter()
    _meter.set(_empty_meter())
    return meter


def _record(credits: float, raw: Any, replayed: bool = False) -> None:
    meter = _meter.get() or _empty_meter()
    meter["credits"] += credits
    meter["calls"] += 1
    meter["raw"] = raw
    if replayed:
        meter["cached_credits"] = meter.get("cached_credits", 0.0) + credits
    _meter.set(meter)


def _cache():
    path = os.environ.get("TAILORCUT_SIE_CACHE")
    if not path:
        return None
    conn = sqlite3.connect(path, timeout=60)
    conn.execute("create table if not exists sie (key text primary key, value text)")
    return conn


def _cached(key_parts: dict, fetch):
    """fetch() -> (value, credits, replayed). With the dev cache on, a repeat request is free: it still reports
    the request's list cost (so per-call costs stay comparable) but is flagged as replayed, not billed."""
    conn = _cache()
    key = hashlib.sha256(json.dumps(key_parts, sort_keys=True).encode()).hexdigest()
    if conn is not None:
        row = conn.execute("select value from sie where key = ?", (key,)).fetchone()
        if row:
            value, credits = json.loads(row[0])
            conn.close()
            return value, credits, True
    value, credits = _retry(fetch)
    if conn is not None:
        with conn:
            conn.execute("insert or replace into sie values (?, ?)", (key, json.dumps([value, credits])))
        conn.close()
    return value, credits, False


_RETRY_STATUS = (429, 502, 503, 504)
_PERMANENT = ("TooLong", "Validation", "Value", "Type", "Key", "Gated", "InsufficientCredits", "SpendLimit",
              "AccountInactive")


def _transient(exc: Exception) -> bool:
    """Rate limits (429), overload (502/503/504), timeouts and connection drops: worth another try.
    Any other 4xx (a request the model refuses, e.g. too many options) never is."""
    status = getattr(exc, "status_code", None)
    if status in _RETRY_STATUS:
        return True
    if isinstance(status, int) and 400 <= status < 500:
        return False
    name = type(exc).__name__
    if "RateLimit" in name:
        return True
    return not any(word in name for word in _PERMANENT) and name != "RequestError"


def _retry_delay(exc: Exception, attempt: int) -> float:
    """The server's Retry-After when it sent one, else exponential backoff with jitter (capped at 30 s)."""
    import random

    hint = getattr(exc, "retry_after", None)
    if isinstance(hint, (int, float)) and hint >= 0:
        return min(float(hint), 60.0)
    return min(30.0, 1.0 * 2 ** attempt) * (0.5 + random.random() / 2)


def _sleep(seconds: float) -> None:
    import time

    time.sleep(seconds)


def _retry(fetch, attempts: int = 6, max_wait_s: float = 120.0):
    """Retry transient SIE failures with backoff, at most `attempts` tries and `max_wait_s` of waiting;
    never retry a request that is invalid."""
    waited = 0.0
    for attempt in range(attempts):
        try:
            return fetch()
        except Exception as exc:
            if not _transient(exc) or attempt == attempts - 1:
                raise
            delay = _retry_delay(exc, attempt)
            if waited + delay > max_wait_s:
                raise
            waited += delay
            _sleep(delay)


def _credits(reply: Any) -> float:
    if isinstance(reply, list):
        reply = reply[0] if reply else {}
    request = reply.get("request") or {}
    usage = reply.get("usage") or request.get("usage") or {}
    return float(request.get("credits_debited") or usage.get("credits_charged") or 0)


# ------------------------------------------------------------ reply shapes


def _shape(text: str, shape: str):
    if shape == "text":  # a wrapper that returns the reply's text, or a chain ending in StrOutputParser
        return text
    if shape == "message":  # a LangChain chat model's AIMessage: code reads .content
        return SimpleNamespace(content=text, type="ai", role="assistant")
    if shape == "anthropic":
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=text)], stop_reason="end_turn")
    if shape == "openai_responses":
        return SimpleNamespace(output_text=text)
    message = SimpleNamespace(role="assistant", content=text, tool_calls=None)
    return SimpleNamespace(choices=[SimpleNamespace(index=0, message=message, finish_reason="stop")])


# ------------------------------------------------------------ the three kinds of call


def _confidence(probabilities: dict, positive: str | None, threshold: float | None) -> float:
    """How sure the model was of the option it finally chose (same rule as Tailorcut's gate)."""
    probs = {k: float(v) for k, v in (probabilities or {}).items()}
    if not probs:
        return 0.0
    if positive and threshold is not None:
        p = probs.get(positive, 0.0)
        if p >= threshold:
            return p
        others = [v for k, v in probs.items() if k != positive]
        return max(others) if others else 1.0 - p
    return max(probs.values())


def _fell_back() -> None:
    meter = _meter.get()
    if meter is not None and isinstance(meter.get("raw"), dict):
        meter["raw"] = {**meter["raw"], "fallback": True}


def label(text: str, *, options: dict[str, str], instructions: str, reply_as: dict[str, str] | None = None,
          positive: str | None = None, threshold: float | None = None,
          min_confidence: float | None = None, fallback=None,
          model: str = "fastino/GLiNER2.5-Decide", shape: str = "openai_chat"):
    """Pick one of `options` (name -> what it means) for `text`, and reply with reply_as[name].

    With `positive` and `threshold`, the positive option wins only when its probability is at
    least `threshold` (tuned by Tailorcut on held-in samples).

    Confidence cascade: with `min_confidence` and `fallback` (the original LLM call, as a function),
    the specialist answers only when it is at least that sure; otherwise fallback() runs and its reply
    is returned unchanged. A specialist error also falls back."""
    if fallback is not None and min_confidence is not None:
        try:
            choice, confidence = _label_choice(text, options, instructions, positive, threshold, model)
        except Exception:
            _fell_back()
            return fallback()
        if confidence < min_confidence:
            _fell_back()
            return fallback()
        return _label_reply(choice, reply_as, shape)
    choice, _ = _label_choice(text, options, instructions, positive, threshold, model)
    return _label_reply(choice, reply_as, shape)


async def alabel(text: str, *, fallback=None, **kwargs):
    """label() for async code: the SIE call runs in a worker thread and an async fallback is awaited."""
    import asyncio

    min_confidence = kwargs.pop("min_confidence", None)
    shape = kwargs.get("shape", "openai_chat")
    keys = ("options", "instructions", "positive", "threshold", "model")
    args = {k: kwargs[k] for k in keys if k in kwargs}
    args.setdefault("positive", None)
    args.setdefault("threshold", None)
    args.setdefault("model", "fastino/GLiNER2.5-Decide")
    try:
        choice, confidence = await _in_thread(_label_choice, text, args["options"], args["instructions"],
                                              args["positive"], args["threshold"], args["model"])
    except Exception:
        if fallback is None or min_confidence is None:
            raise
        _fell_back()
        return await fallback()
    if fallback is not None and min_confidence is not None and confidence < min_confidence:
        _fell_back()
        return await fallback()
    return _label_reply(choice, kwargs.get("reply_as"), shape)


def _label_reply(choice, reply_as, shape):
    reply_text = (reply_as or {}).get(choice, choice) if choice else ""
    return _shape(reply_text, shape)


def _label_choice(text, options, instructions, positive, threshold, model):
    """(chosen option name, confidence in it)."""

    def fetch():
        if "Decide" not in model:  # a zero-shot classifier: labels are the option descriptions
            by_label = {f"{name.replace('_', ' ')}: {desc}": name for name, desc in options.items()}
            reply = _sie().extract(model, [_item(text)], labels=list(by_label), instruction=instructions)
            result = reply[0] if isinstance(reply, list) else reply
            scores = {by_label.get(c["label"]): float(c["score"]) for c in result.get("classifications") or []}
            scores.pop(None, None)
            total = sum(scores.values()) or 1.0
            probabilities = {name: score / total for name, score in scores.items()}
            choice = max(probabilities, key=probabilities.get) if probabilities else None
            return {"choice": choice, "probabilities": probabilities}, _credits(reply)
        reply = _sie().extract(model, [_item(text)], output_schema={
            "answer": {"type": "choice", "instructions": instructions, "criteria": options}})
        result = reply[0] if isinstance(reply, list) else reply
        data = (result.get("data") or {}).get("answer") or {}
        return {"choice": data.get("choice"), "probabilities": data.get("probabilities") or {}}, _credits(reply)

    raw, credits, replayed = _cached({"m": model, "t": text, "o": options, "i": instructions}, fetch)
    _record(credits, raw, replayed)
    choice = raw["choice"]
    if positive and threshold is not None:
        p = float(raw["probabilities"].get(positive, 0.0))
        others = [name for name in options if name != positive]
        if p >= threshold:
            choice = positive
        elif choice == positive and others:
            choice = max(others, key=lambda name: raw["probabilities"].get(name, 0.0))
    return choice, _confidence(raw.get("probabilities") or {}, positive, threshold)


def extract(text: str, *, fields: dict[str, str], formats: dict[str, str] | None = None,
            model: str = "fastino/gliner2-large-v1", shape: str = "openai_chat"):
    """Pull `fields` (name -> description) out of `text` and reply with them as a JSON object.

    formats: as_written (default), date (YYYY-MM-DD), number, lower."""
    schema = {"type": "object", "properties": {name: {"type": "string", "description": desc}
                                               for name, desc in fields.items()}}

    def fetch():
        reply = _sie().extract(model, [_item(text)], output_schema=schema)
        result = reply[0] if isinstance(reply, list) else reply
        return result.get("data") or {}, _credits(reply)

    raw, credits, replayed = _cached({"m": model, "t": text, "s": schema}, fetch)
    _record(credits, raw, replayed)
    out = {}
    for name in fields:
        value = raw.get(name)
        if isinstance(value, list):
            value = value[0] if value else None
        if value in ("", None):
            out[name] = None
            continue
        out[name] = _format(str(value), (formats or {}).get(name, "as_written"))
    return _shape(json.dumps(out), shape)


def rank(query: str, candidates: Iterable, *, k: int | None = None, instruction: str | None = None,
         model: str = "Qwen/Qwen3-Reranker-4B", shape: str = "openai_chat"):
    """Order `candidates` ((id, text) pairs or a dict id -> text) by relevance to `query` and
    reply with a JSON list of the top-k ids."""
    pairs = list(candidates.items()) if isinstance(candidates, dict) else [tuple(c) for c in candidates]
    pairs = [(str(cid), str(ctext)) for cid, ctext in pairs]

    def fetch():
        from sie_sdk.types import Item

        kwargs = {"instruction": instruction} if instruction else {}
        reply = _sie().score(model, Item(text=query), [Item(id=cid, text=ctext) for cid, ctext in pairs], **kwargs)
        scores = sorted(reply.get("scores") or [], key=lambda s: s.get("rank", 0))
        return [s["item_id"] for s in scores], _credits(reply)

    if not pairs:
        return _shape("[]", shape)
    raw, credits, replayed = _cached({"m": model, "q": query, "c": pairs, "i": instruction}, fetch)
    _record(credits, raw, replayed)
    ids = raw[: int(k)] if k is not None else raw
    return _shape(json.dumps(ids), shape)


async def aextract(text: str, **kwargs):
    """extract() for async code."""
    return await _in_thread(extract, text, **kwargs)


async def arank(query: str, candidates: Iterable, **kwargs):
    """rank() for async code."""
    return await _in_thread(rank, query, candidates, **kwargs)


async def _in_thread(fn, *args, **kwargs):
    """Run a blocking SIE call in a worker thread; its credits are metered on the calling thread."""
    import asyncio

    def call():
        take_meter()
        result = fn(*args, **kwargs)
        return result, take_meter()

    result, meter = await asyncio.to_thread(call)
    mine = _meter.get() or _empty_meter()
    mine["credits"] += meter["credits"]
    mine["cached_credits"] = mine.get("cached_credits", 0.0) + meter.get("cached_credits", 0.0)
    mine["calls"] += meter["calls"]
    mine["raw"] = meter["raw"] if meter["raw"] is not None else mine["raw"]
    _meter.set(mine)
    return result


# ------------------------------------------------------------ helpers


def _item(text: str):
    from sie_sdk.types import Item

    return Item(text=str(text))


_DATE_FORMATS = ["%Y-%m-%d", "%d %b %Y", "%d %B %Y", "%b %d, %Y", "%B %d, %Y", "%b %d %Y", "%B %d %Y",
                 "%d/%m/%Y", "%m/%d/%Y", "%d.%m.%Y", "%Y/%m/%d", "%d-%m-%Y", "%d %b, %Y", "%d %B, %Y"]


def _format(value: str, fmt: str) -> str:
    value = value.strip()
    if fmt == "date":
        cleaned = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", value).replace("Sept", "Sep")
        for pattern in _DATE_FORMATS:
            try:
                return datetime.strptime(cleaned, pattern).strftime("%Y-%m-%d")
            except ValueError:
                continue
        return value
    if fmt == "number":
        digits = re.sub(r"[^\d.\-]", "", value.replace(",", ""))
        try:
            number = float(digits)
            return str(int(number)) if number.is_integer() else str(number)
        except ValueError:
            return value
    if fmt == "lower":
        return value.lower()
    return value
