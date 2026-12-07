"""Which SIE models can do each kind of job, checked against SIE's live model list.

The families below are the ones the helper in `_tailorcut/sie_client.py` knows how to call. The
live list (`GET /v1/models`, cached for a day) says which of them are actually served right now.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from tailorcut import sie

# kind -> (model, how the helper calls it, note), best first
FAMILIES: dict[str, list[tuple[str, str, str]]] = {
    "label": [
        ("fastino/GLiNER2.5-Decide", "decide", "choice over named options with descriptions; returns probabilities"),
        ("knowledgator/gliclass-instruct-large-v1.0", "zeroshot", "zero-shot classifier that takes an instruction"),
        ("MoritzLaurer/deberta-v3-large-zeroshot-v2.0", "zeroshot", "NLI zero-shot classifier"),
    ],
    "extract": [
        ("fastino/gliner2-large-v1", "gliner2", "fields from a JSON schema with descriptions"),
        ("fastino/gliner2-base-v1", "gliner2", "smaller and faster gliner2"),
    ],
    "rank": [
        ("Qwen/Qwen3-Reranker-4B", "score", "cross-encoder reranker, takes an instruction"),
        ("Qwen/Qwen3-Reranker-0.6B", "score", "smaller Qwen3 reranker"),
        ("tencent/R3-rerank-0.6b", "score", "small reranker"),
        ("BAAI/bge-m3", "score", "multi-purpose model with a score output"),
    ],
    "embed": [
        ("Qwen/Qwen3-Embedding-4B", "encode", "2560-dim dense embeddings"),
        ("BAAI/bge-m3", "encode", "1024-dim dense, sparse and multivector"),
    ],
}
FAMILIES["yes_no"] = FAMILIES["label"]


def live_models(workdir: Path | None = None, max_age_s: int = 86400) -> list[dict]:
    cache = (workdir / "catalog.json") if workdir else None
    if cache and cache.exists() and time.time() - cache.stat().st_mtime < max_age_s:
        return json.loads(cache.read_text(encoding="utf-8"))
    models = [{"name": m.get("name") or m.get("id"), "outputs": m.get("outputs"), "state": m.get("state"),
               "max_sequence_length": m.get("max_sequence_length")} for m in sie.list_models()]
    if cache:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(models), encoding="utf-8")
    return models


def candidates(kind: str, workdir: Path | None = None) -> list[dict]:
    """Models for a kind, best first, with whether SIE serves them right now."""
    try:
        live = {m["name"]: m for m in live_models(workdir)}
    except Exception:  # offline: fall back to the static list
        live = {}
    out = []
    for name, api, note in FAMILIES.get(kind, []):
        info = live.get(name)
        out.append({"model": name, "api": api, "note": note,
                    "available": (info or {}).get("state") == "available" if live else None,
                    "max_sequence_length": (info or {}).get("max_sequence_length")})
    return out


def search(query: str, workdir: Path | None = None, limit: int = 15) -> list[dict]:
    """Free-text search over the live list (for the escalation agent)."""
    words = query.lower().split()
    models = live_models(workdir)
    hits = [m for m in models if all(w in json.dumps(m).lower() for w in words)]
    return hits[:limit]
