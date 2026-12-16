"""Call one function of the app under test on a batch of samples, in its own process.

Started by shadow.py as `python -m tailorcut._runner <job.json> <out.json>` with the app's import
root as the working directory. Chat and embedding calls made through the OpenAI SDK are metered
(SIE reports credits in each reply). A chat model name without a "/" (a hosted model's name)
is sent to the "before" model on SIE instead, so a real repo's original prompt can be replayed.
LangChain's ChatOpenAI goes through the same SDK classes, so it is metered and redirected too; ChatAnthropic
(the Anthropic SDK) is not patched. Calls made through the Tailorcut helper are metered by the helper itself.
"""

from __future__ import annotations

import asyncio
import contextvars
import importlib
import inspect
import json
import sys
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
            resp = original(self, *args, **kwargs)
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
            resp = await original(self, *args, **kwargs)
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
        raw = None
        if helper:
            hm = helper.take_meter()
            m["credits"] += hm["credits"]
            m["calls"] += hm["calls"]
            raw = hm["raw"]
        return {"id": sample["id"], "output": output, "error": error, "credits": m["credits"],
                "calls": m["calls"], "ms": round(ms, 1), "raw": raw}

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
