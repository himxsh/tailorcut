"""Inputs to test a call site on, each with the answer it should get where we know it.

Three sources, in order:
1. `<repo>/.tailorcut/samples/<site>.jsonl` if it exists: one `{"args": {...}, "gold": ...}` per
   line (`gold` optional). Put real production inputs here.
2. Synthetic, labelled by construction: a chat model on SIE writes inputs *for a given answer*
   ("write 8 tickets whose correct category is billing"), so every sample has a known answer.
   The writer model is not the "before" model, so the before model is not graded on its own work.
3. Public datasets with real labels (`fetch_hf_rows`): opt-in, see eval/datasets.yaml.
"""

from __future__ import annotations

import ast
import hashlib
import json
import math
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from tailorcut import sie
from tailorcut.classify import Classification
from tailorcut.scan import CallSite

BATCH = 8

SCHEMA = {
    "type": "object",
    "properties": {
        "samples": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"args_json": {"type": "string"}, "answer": {"type": "string"}},
                "required": ["args_json", "answer"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["samples"],
    "additionalProperties": False,
}

STYLES = [
    "short and to the point", "long and rambling, with irrelevant details", "written by an annoyed customer",
    "formal business tone", "with typos and lowercase", "mixing two topics, one clearly dominant",
    "terse, a few words", "polite with lots of context", "copied from an email thread",
    "from a non-native English speaker", "with numbers, dates and IDs", "a borderline case that is easy to misread",
]


def slug(site: CallSite) -> str:
    stem = re.sub(r"[^A-Za-z0-9]+", "_", site.file.removesuffix(".py")).strip("_")
    return f"{stem}__{site.function or 'module'}"


def sample_id(args: dict) -> str:
    return hashlib.sha256(json.dumps(args, sort_keys=True).encode()).hexdigest()[:12]


def signature(func_source: str) -> str:
    """`def name(a: str, k: int = 3)` from the function's source."""
    try:
        tree = ast.parse(func_source.strip())
        fn = next(n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)))
        return f"def {fn.name}({ast.unparse(fn.args)})"
    except (SyntaxError, StopIteration):
        return func_source.strip().splitlines()[0]


def load(path: Path) -> list[dict]:
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            row.setdefault("id", sample_id(row["args"]))
            row.setdefault("gold", None)
            out.append(row)
    return out


def save(path: Path, samples: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(s) + "\n" for s in samples), encoding="utf-8")


def _targets(cls: Classification) -> list[str | None]:
    if cls.kind == "label" and cls.labels:
        return list(cls.labels)
    if cls.kind == "yes_no":
        return ["yes", "no"]
    return [None]


def _instructions(cls: Classification, target: str | None, m: int, style: str) -> str:
    if cls.kind == "label":
        return (f"Write {m} different realistic inputs for which the correct answer is \"{target}\". "
                f"The possible answers are: {', '.join(cls.labels)}. About a quarter should be borderline cases "
                f"that mention things from other categories but where \"{target}\" is still clearly right. "
                f"Set answer to \"{target}\".")
    if cls.kind == "yes_no":
        truth = "True (the answer to the question is yes)" if target == "yes" else "False (the answer is no)"
        return (f"Write {m} different realistic inputs for which the function should return {truth}. "
                f"Include a few borderline cases that look like the opposite but are still clearly \"{target}\". "
                f"Set answer to \"{target}\".")
    if cls.kind == "extract":
        fields = ", ".join(cls.fields) or "the fields the function reads"
        return (f"Write {m} different realistic inputs containing the information the function extracts ({fields}). "
                "Vary formats: dates written different ways, amounts with and without currency signs, IDs in "
                "different styles. In about a fifth of them leave one field out entirely. Set answer to a JSON "
                f"object with exactly the keys {fields}; copy each value exactly as it appears in the text, or "
                "null if the text does not contain it.")
    if cls.kind == "rank":
        return (f"Write {m} different realistic inputs. Each needs a query and a set of 5 to 10 candidates (with "
                "short ids) where exactly one candidate is clearly the best match and the others are plausible "
                "distractors that share words with the query. Set answer to the id of the best candidate.")
    raise ValueError(cls.kind)


def _one_batch(model: str, site: CallSite, cls: Classification, func_source: str, target: str | None,
               m: int, style: str) -> list[dict]:
    prompt = (
        "You write test inputs for a Python function that calls an LLM.\n\n"
        f"Function:\n```python\n{func_source}\n```\n\n"
        f"Signature: {signature(func_source)}\n\n"
        f"{_instructions(cls, target, m, style)}\n\n"
        f"Style for this batch: {style}. Make every input distinct and realistic for this app.\n"
        "args_json must be a JSON object (as a string) whose keys are the function's parameter names and whose "
        "values are what a caller would pass (plain strings, numbers, lists or objects)."
    )
    data, _ = sie.chat_json(model, [{"role": "user", "content": prompt}], SCHEMA, purpose="samples",
                            name="samples", temperature=0.9, max_tokens=16000)
    out = []
    for row in data.get("samples", [])[:m]:
        try:
            args = json.loads(row["args_json"])
        except (json.JSONDecodeError, TypeError):
            continue
        if not isinstance(args, dict) or not args or not set(args) <= set(site.params):
            continue
        gold = _gold(cls, row.get("answer"), target)
        if gold is None and cls.kind != "extract":
            continue
        out.append({"id": sample_id(args), "args": args, "gold": gold, "source": "synthetic"})
    return out


def _gold(cls: Classification, answer, target):
    if cls.kind == "label":
        return target
    if cls.kind == "yes_no":
        return target == "yes"
    if cls.kind == "extract":
        try:
            value = json.loads(answer) if isinstance(answer, str) else answer
        except json.JSONDecodeError:
            return None
        if not isinstance(value, dict):
            return None
        keys = cls.fields or list(value)
        return {k: value.get(k) for k in keys}
    if cls.kind == "rank":
        return str(answer).strip() or None
    return None


def generate(site: CallSite, cls: Classification, func_source: str, n: int, model: str,
             concurrency: int = 6) -> list[dict]:
    """About n synthetic samples, spread evenly over the possible answers, deduplicated."""
    global BATCH
    BATCH = 4 if cls.kind == "rank" else 8  # rank samples carry whole candidate lists: keep replies short
    targets = _targets(cls)
    per_target = math.ceil(n / len(targets))
    jobs = []
    for t_index, target in enumerate(targets):
        batches = math.ceil(per_target / BATCH)
        for b in range(batches):
            m = min(BATCH, per_target - b * BATCH)
            jobs.append((target, m, STYLES[(t_index * 5 + b) % len(STYLES)]))

    def run(job):
        target, m, style = job
        try:
            return _one_batch(model, site, cls, func_source, target, m, style)
        except Exception:  # one bad batch should not sink the site
            return []

    seen, out = set(), []
    counts: dict = {t: 0 for t in targets}
    for round_ in range(3):  # batches fail or come back short: top up what is missing, twice at most
        with ThreadPoolExecutor(max_workers=concurrency) as pool:
            batches = list(pool.map(run, jobs))
        for batch in batches:
            for s in batch:
                if s["id"] not in seen:
                    seen.add(s["id"])
                    out.append(s)
                    counts[_target_of(cls, s)] = counts.get(_target_of(cls, s), 0) + 1
        jobs = []
        for t_index, target in enumerate(targets):
            missing = per_target - counts.get(target, 0)
            for b in range(math.ceil(max(missing, 0) / BATCH)):
                m = min(BATCH, missing - b * BATCH)
                jobs.append((target, m, STYLES[(t_index * 3 + b + 7 * (round_ + 1)) % len(STYLES)]))
        if not jobs:
            break
    return out


def _target_of(cls: Classification, sample: dict):
    if cls.kind == "label":
        return sample["gold"]
    if cls.kind == "yes_no":
        return "yes" if sample["gold"] else "no"
    return None


def get_samples(repo: Path, site: CallSite, cls: Classification, func_source: str, n: int, model: str,
                workdir: Path) -> tuple[list[dict], str]:
    """Samples for a site: a user-provided file, a previous run's, or freshly generated."""
    for path, source in ((repo / ".tailorcut" / "samples" / f"{slug(site)}.jsonl", "provided"),
                         (workdir / "generated_samples" / f"{slug(site)}.jsonl", "cached")):
        if path.exists():
            rows = load(path)
            if source == "provided" or len(rows) >= n * 0.8:
                return rows[: max(n, len(rows)) if source == "provided" else n], source
    rows = generate(site, cls, func_source, n, model)
    save(workdir / "generated_samples" / f"{slug(site)}.jsonl", rows)
    return rows, "synthetic"


# ------------------------------------------------------------ public datasets (opt-in)


def fetch_hf_rows(dataset: str, config: str, split: str, length: int = 100, offset: int = 0) -> list[dict]:
    """Rows from the Hugging Face datasets-server API. Downloads data: only run it on purpose."""
    import httpx

    resp = httpx.get("https://datasets-server.huggingface.co/rows",
                     params={"dataset": dataset, "config": config, "split": split, "offset": offset,
                             "length": length}, timeout=60)
    resp.raise_for_status()
    return [r["row"] for r in resp.json().get("rows", [])]


def from_dataset(entry: dict, n: int) -> list[dict]:
    """Samples from an eval/datasets.yaml entry (downloads rows: opt-in)."""
    rows = fetch_hf_rows(entry["dataset"], entry["config"], entry["split"], length=min(n, 100))
    out = []
    gmap = entry["gold"].get("map") or {}
    for row in rows:
        args = {param: row[col] for param, col in entry["args"].items()}
        value = row[entry["gold"]["column"]]
        out.append({"id": sample_id(args), "args": args, "gold": gmap.get(value, value), "source": entry["dataset"]})
    return out
