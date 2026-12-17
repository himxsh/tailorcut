"""Call one function of the app under test on a batch of samples, in its own process.

Started by shadow.py as `python -m tailorcut._runner <job.json> <out.json>` with the app's import
root as the working directory. Chat and embedding calls made through the OpenAI SDK are metered
(SIE reports credits in each reply). A chat model name without a "/" (a hosted model's name)
is sent to the "before" model on SIE instead, so a real repo's original prompt can be replayed.
LangChain's ChatOpenAI goes through the same SDK classes, so it is metered and redirected too; ChatAnthropic
(the Anthropic SDK) is not patched. Calls made through the Tailorcut helper are metered by the helper itself.

A patched call that fails with 429 or 502/503/504 is retried with backoff (the server's Retry-After when it sends
one), on top of the SDK's own retries, so rate limits do not silently drop samples. Each call gets at most
RETRY_ATTEMPTS tries and the whole job at most `retry_budget` extra tries.
"""

from __future__ import annotations

import asyncio
import contextvars
import importlib
import inspect
import email.utils
import json
import random
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

# Per thread (sync functions run in a thread pool) and per asyncio task (async functions all run on one
# event loop, so an app's module-level async client is not used across closed loops).
_meter_var: contextvars.ContextVar[dict | None] = contextvars.ContextVar("tailorcut_meter", default=None)


def _meter() -> dict:
    m = _meter_var.get()
    if m is None:
        m = {"credits": 0.0, "calls": 0}
        _meter_var.set(m)
    return m


def _usage(resp, kwargs: dict):
    """The reply's usage. LangChain's ChatOpenAI calls `create` through `with_raw_response`, which hands back
    the raw HTTP response: parse it (the SDK caches the parsed reply, so the caller's own parse() is free)."""
    usage = getattr(resp, "usage", None)
    if usage is None and not kwargs.get("stream") and hasattr(resp, "parse") and hasattr(resp, "http_response"):
        try:
            usage = getattr(resp.parse(), "usage", None)
        except Exception:
            usage = None
    return usage


def _credits(usage) -> float:
    if usage is None:
        return 0.0
    data = usage.model_dump() if hasattr(usage, "model_dump") else dict(usage)
    return float(data.get("credits_charged") or 0)


RETRY_STATUS = (429, 502, 503, 504)
RETRY_ATTEMPTS = 6
MAX_DELAY_S = 60.0
_retry_lock = threading.Lock()
_retry_budget = {"left": 1000, "used": 0}


def _status(exc: Exception) -> int | None:
    status = getattr(exc, "status_code", None)
    if status is None:
        status = getattr(getattr(exc, "response", None), "status_code", None)
    return status if isinstance(status, int) else None


def _retry_after(exc: Exception) -> float | None:
    """Seconds from a Retry-After header (seconds or an HTTP date), or a retry_after attribute."""
    hint = getattr(exc, "retry_after", None)
    if isinstance(hint, (int, float)):
        return float(hint)
    headers = getattr(getattr(exc, "response", None), "headers", None) or {}
    value = headers.get("retry-after") if hasattr(headers, "get") else None
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        return max(0.0, email.utils.parsedate_to_datetime(value).timestamp() - time.time())
    except (TypeError, ValueError):
        return None


def _delay(exc: Exception, attempt: int) -> float:
    hint = _retry_after(exc)
    if hint is not None:
        return min(hint, MAX_DELAY_S)
    return min(30.0, 2.0 * 2 ** attempt) * (0.5 + random.random() / 2)


def _should_retry(exc: Exception, attempt: int) -> bool:
    if _status(exc) not in RETRY_STATUS or attempt >= RETRY_ATTEMPTS - 1:
        return False
    with _retry_lock:
        if _retry_budget["left"] <= 0:
            return False
        _retry_budget["left"] -= 1
        _retry_budget["used"] += 1
    return True


def _sleep(seconds: float) -> None:
    time.sleep(seconds)


async def _asleep(seconds: float) -> None:
    await asyncio.sleep(seconds)


def patch_openai(before_model: str | None) -> None:
    try:
        from openai.resources.chat.completions import Completions
        from openai.resources.embeddings import Embeddings
    except ImportError:
        return

    def wrap(original, chat: bool):
        def create(self, *args, **kwargs):
            if chat and before_model and "/" not in str(kwargs.get("model", "/")):
                kwargs["model"] = before_model
            attempt = 0
            while True:
                try:
                    resp = original(self, *args, **kwargs)
                    break
                except Exception as exc:
                    if not _should_retry(exc, attempt):
                        raise
                    _sleep(_delay(exc, attempt))
                    attempt += 1
            m = _meter()
            m["credits"] += _credits(_usage(resp, kwargs))
            m["calls"] += 1
            return resp

        return create

    Completions.create = wrap(Completions.create, True)
    Embeddings.create = wrap(Embeddings.create, False)

    try:
        from openai.resources.chat.completions import AsyncCompletions
    except ImportError:
        return

    def wrap_async(original):
        async def create(self, *args, **kwargs):
            if before_model and "/" not in str(kwargs.get("model", "/")):
                kwargs["model"] = before_model
            attempt = 0
            while True:
                try:
                    resp = await original(self, *args, **kwargs)
                    break
                except Exception as exc:
                    if not _should_retry(exc, attempt):
                        raise
                    await _asleep(_delay(exc, attempt))
                    attempt += 1
            m = _meter()
            m["credits"] += _credits(_usage(resp, kwargs))
            m["calls"] += 1
            return resp

        return create

    AsyncCompletions.create = wrap_async(AsyncCompletions.create)


def jsonable(value):
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [jsonable(v) for v in value]
    if hasattr(value, "tolist"):
        return value.tolist()
    if hasattr(value, "model_dump"):
        return value.model_dump()
    if hasattr(value, "__dict__"):
        return {k: jsonable(v) for k, v in vars(value).items() if not k.startswith("_")}
    return repr(value)


def main(job_path: str, out_path: str) -> int:
    job = json.loads(Path(job_path).read_text(encoding="utf-8"))
    sys.path.insert(0, str(Path.cwd()))
    _retry_budget["left"] = int(job.get("retry_budget") or max(20, 3 * len(job["samples"])))
    patch_openai(job.get("before_model"))
    module = importlib.import_module(job["module"])
    fn = getattr(module, job["function"])
    try:
        helper = importlib.import_module("_tailorcut.sie_client")
    except ImportError:
        helper = None

    def start() -> float:
        _meter_var.set({"credits": 0.0, "calls": 0})
        if helper:
            helper.take_meter()
        return time.perf_counter()

    def error_of(exc: Exception) -> str:  # the app's own error: recorded, never fatal to the batch
        error = f"{type(exc).__name__}: {exc}"[:400]
        if job.get("traceback"):
            error += "\n" + traceback.format_exc()[-800:]
        return error

    def finish(sample: dict, output, error, started: float) -> dict:
        ms = (time.perf_counter() - started) * 1000
        m = _meter()
        raw, cached = None, 0.0
        if helper:
            hm = helper.take_meter()
            m["credits"] += hm["credits"]
            m["calls"] += hm["calls"]
            raw = hm["raw"]
            cached = float(hm.get("cached_credits") or 0.0)
        return {"id": sample["id"], "output": output, "error": error, "credits": m["credits"],
                "cached_credits": cached, "calls": m["calls"], "ms": round(ms, 1), "raw": raw}

    def run_one(sample: dict) -> dict:
        started = start()
        try:
            result = fn(**sample["args"])
            if inspect.isawaitable(result):  # a sync function that hands back an awaitable
                result = asyncio.run(result)
            output, error = jsonable(result), None
        except Exception as exc:
            output, error = None, error_of(exc)
        return finish(sample, output, error, started)

    async def run_one_async(sample: dict, sem: asyncio.Semaphore) -> dict:
        async with sem:  # each gathered call is its own task, with its own copy of the meters
            started = start()
            try:
                output, error = jsonable(await fn(**sample["args"])), None
            except Exception as exc:
                output, error = None, error_of(exc)
            return finish(sample, output, error, started)

    async def run_all_async() -> list[dict]:
        sem = asyncio.Semaphore(int(job.get("concurrency", 8)))
        return list(await asyncio.gather(*(run_one_async(s, sem) for s in job["samples"])))

    if inspect.iscoroutinefunction(inspect.unwrap(fn)):
        results = asyncio.run(run_all_async())
    else:
        with ThreadPoolExecutor(max_workers=int(job.get("concurrency", 8))) as pool:
            results = list(pool.map(run_one, job["samples"]))
    Path(out_path).write_text(json.dumps(results), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1], sys.argv[2]))
