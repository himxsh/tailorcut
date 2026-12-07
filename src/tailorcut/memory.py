"""What Tailorcut learned from earlier conversions, reused as examples for the next one.

Every gated conversion is appended to a JSONL file: the call site's kind, prompt and labels or
fields, the spec that was tried, whether it passed and why, and (when the escalation agent fixed
a failure) the lesson it wrote down. The converter gets the most similar accepted conversions
and lessons as few-shot examples. Similarity is word overlap, so recall costs nothing.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path


def default_path() -> Path:
    home = Path(os.environ.get("TAILORCUT_HOME") or Path.home() / ".tailorcut")
    return home / "memory.jsonl"


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z]{3,}", text.lower()))


class Memory:
    def __init__(self, path: Path | None = None, enabled: bool = True):
        self.path = path or default_path()
        self.enabled = enabled

    def entries(self) -> list[dict]:
        if not self.enabled or not self.path.exists():
            return []
        out = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return out

    def add(self, entry: dict) -> None:
        if not self.enabled:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"time": time.time(), **entry}) + "\n")

    def recall(self, kind: str, prompt: str, exclude_site: str | None = None, k: int = 3) -> dict:
        """The k most similar accepted conversions of this kind, and recent lessons for it."""
        query = _words(prompt)
        accepted, lessons = [], []
        for e in self.entries():
            if e.get("kind") != kind or e.get("site_key") == exclude_site:
                continue
            if e.get("lesson"):
                lessons.append(e["lesson"])
            if e.get("passed"):
                words = _words(e.get("prompt", ""))
                score = len(query & words) / (len(query | words) or 1)
                accepted.append((score, e))
        accepted.sort(key=lambda x: -x[0])
        seen, examples = set(), []
        for _, e in accepted:
            key = json.dumps(e.get("spec"), sort_keys=True)
            if key not in seen:
                seen.add(key)
                examples.append({"prompt": e.get("prompt", "")[:400], "spec": e.get("spec"),
                                 "metric": e.get("metric")})
            if len(examples) >= k:
                break
        return {"examples": examples, "lessons": list(dict.fromkeys(lessons))[-6:]}
