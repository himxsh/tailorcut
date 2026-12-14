"""Call one function of the app under test on a batch of samples, in its own process.

Started by shadow.py as `python -m tailorcut._runner <job.json> <out.json>` with the app's import
root as the working directory. Chat and embedding calls made through the OpenAI SDK are metered
(SIE reports credits in each reply). A chat model name without a "/" (a hosted model's name)
is sent to the "before" model on SIE instead, so a real repo's original prompt can be replayed.
Calls made through the Tailorcut helper are metered by the helper itself.
"""

from __future__ import annotations

import asyncio
import importlib
import inspect
import json
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

_local = threading.local()


def _meter() -> dict:
    m = getattr(_local, "m", None)
    if m is None:
        m = _local.m = {"credits": 0.0, "calls": 0}
    return m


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
            m["credits"] += _credits(getattr(resp, "usage", None))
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
            m["credits"] += _credits(getattr(resp, "usage", None))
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

    def run_one(sample: dict) -> dict:
        _local.m = {"credits": 0.0, "calls": 0}
        if helper:
            helper.take_meter()
        start = time.perf_counter()
        try:
            result = fn(**sample["args"])
            if inspect.isawaitable(result):  # an async function: run it to completion on this thread
                result = asyncio.run(result)
            output, error = jsonable(result), None
        except Exception as exc:  # the app's own error: recorded, never fatal to the batch
            output, error = None, f"{type(exc).__name__}: {exc}"[:400]
            if job.get("traceback"):
                error += "\n" + traceback.format_exc()[-800:]
        ms = (time.perf_counter() - start) * 1000
        m = _meter()
        raw = None
        if helper:
            hm = helper.take_meter()
            m["credits"] += hm["credits"]
            m["calls"] += hm["calls"]
            raw = hm["raw"]
        return {"id": sample["id"], "output": output, "error": error, "credits": m["credits"],
                "calls": m["calls"], "ms": round(ms, 1), "raw": raw}

    with ThreadPoolExecutor(max_workers=int(job.get("concurrency", 8))) as pool:
        results = list(pool.map(run_one, job["samples"]))
    Path(out_path).write_text(json.dumps(results), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1], sys.argv[2]))
