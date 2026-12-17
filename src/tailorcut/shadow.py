"""The shadow-eval gate: run the original and the rewritten function on the same samples, compare.

Python decides, never a model. The original ("before") outputs are cached in SQLite, so a site is
only paid for once. The rewritten function runs in a throwaway copy of the repo, exactly as it
would after the PR is merged, with SIE replies cached too (TAILORCUT_SIE_CACHE), so scoring a new
conversion of the same samples is free.

Samples are split in two by a seeded hash: the *tune* half is what the converter, the
escalation agent and any threshold tuning may look at; the *held-out* half decides the gate.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from tailorcut import rewrite, sie
from tailorcut.scan import CallSite

COPY_IGNORE = shutil.ignore_patterns(".git", ".tailorcut", ".venv", "venv", "node_modules", "__pycache__",
                                     ".pytest_cache", "*.pyc", ".mypy_cache", ".ruff_cache")


# ------------------------------------------------------------ samples and splits


def split(samples: list[dict], seed: int = 7) -> tuple[list[dict], list[dict]]:
    """Seeded half/half split by sample id: (tune, held_out)."""
    tune, held = [], []
    for s in samples:
        h = int(hashlib.sha256(f"{seed}:{s['id']}".encode()).hexdigest(), 16)
        (tune if h % 2 == 0 else held).append(s)
    return tune, held


# ------------------------------------------------------------ running the app's function


def _env(cache_path: Path | None) -> dict:
    env = dict(os.environ)
    key = sie.api_key()
    env["SIE_API_KEY"] = key
    env.setdefault("OPENAI_API_KEY", key)  # a real repo's bare OpenAI() is pointed at SIE for replay
    env.setdefault("OPENAI_BASE_URL", sie.base_url())
    if cache_path:
        env["TAILORCUT_SIE_CACHE"] = str(cache_path)
    env.pop("PYTHONPATH", None)
    return env


def run_function(import_root: Path, module: str, function: str, samples: list[dict], *,
                 before_model: str | None, cache_path: Path | None = None, concurrency: int = 8,
                 timeout: int | None = None) -> list[dict]:
    """Call module.function(**args) for each sample in a subprocess rooted at import_root.
    timeout: by default 30 minutes, or longer for big batches (a 1,000-sample run at concurrency 4 with
    retries on rate limits can need it)."""
    if not samples:
        return []
    if timeout is None:
        timeout = max(1800, int(len(samples) * 24 / max(concurrency, 1)))
    with tempfile.TemporaryDirectory(prefix="tailorcut-job-") as tmp:
        job = Path(tmp) / "job.json"
        out = Path(tmp) / "out.json"
        job.write_text(json.dumps({"module": module, "function": function, "samples": samples,
                                   "before_model": before_model, "concurrency": concurrency}), encoding="utf-8")
        proc = subprocess.run([sys.executable, "-m", "tailorcut._runner", str(job), str(out)],
                              cwd=import_root, env=_env(cache_path), capture_output=True, text=True,
                              timeout=timeout)
        if proc.returncode != 0 or not out.exists():
            tail = (proc.stderr or proc.stdout)[-1500:]
            return [{"id": s["id"], "output": None, "error": f"runner failed: {tail}", "credits": 0, "calls": 0,
                     "ms": 0, "raw": None} for s in samples]
        return json.loads(out.read_text(encoding="utf-8"))


class BeforeCache:
    """Original outputs per (site, function source, sample, before model)."""

    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path)
        self.conn.execute("create table if not exists before (key text primary key, result text)")

    @staticmethod
    def key(site_id: str, func_source: str, sample: dict, model: str | None) -> str:
        blob = json.dumps([site_id, func_source, sample["args"], model], sort_keys=True)
        return hashlib.sha256(blob.encode()).hexdigest()

    def get(self, key: str) -> dict | None:
        row = self.conn.execute("select result from before where key = ?", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def put(self, key: str, result: dict) -> None:
        with self.conn:
            self.conn.execute("insert or replace into before values (?, ?)", (key, json.dumps(result)))


def function_source(repo: Path, site: CallSite) -> str:
    lines = (repo / site.file).read_text(encoding="utf-8").splitlines()
    return "\n".join(lines[site.func_line - 1: site.func_end_line])


def run_before(repo: Path, site: CallSite, samples: list[dict], cache: BeforeCache, before_model: str,
               concurrency: int = 8) -> dict[str, dict]:
    """The original function's result for every sample, from the cache where possible."""
    src = function_source(repo, site)
    keys = {s["id"]: BeforeCache.key(site.id, src, s, before_model) for s in samples}
    results = {sid: hit for sid, k in keys.items() if (hit := cache.get(k)) is not None}
    todo = [s for s in samples if s["id"] not in results]
    if todo:
        fresh = run_function(rewrite.import_root(repo, site.file), rewrite.module_name(repo, site.file),
                             site.function, todo, before_model=before_model, concurrency=concurrency)
        for r in fresh:
            if r["error"] is None or not r["error"].startswith("runner failed"):
                cache.put(keys[r["id"]], r)
            results[r["id"]] = r
            sie.LEDGER.add("before", r["credits"], r["calls"])
    return results


class Workspace:
    """A throwaway copy of the repo in which one call site can be rewritten and run."""

    def __init__(self, repo: Path, site: CallSite, cache_path: Path):
        self.repo = repo.resolve()
        self.site = site
        self.cache_path = cache_path
        self.tmp = Path(tempfile.mkdtemp(prefix="tailorcut-ws-"))
        self.copy = self.tmp / self.repo.name
        shutil.copytree(self.repo, self.copy, ignore=COPY_IGNORE)
        self.original = (self.repo / site.file).read_text(encoding="utf-8")
        self.root = rewrite.import_root(self.copy, site.file)
        rewrite.install_helper(self.root)

    def run(self, spec: dict, samples: list[dict], concurrency: int = 8,
            before_model: str | None = None) -> dict[str, dict]:
        """Run the rewritten function. before_model: where a cascade's fallback LLM calls go (as in run_before)."""
        try:
            new_source = rewrite.apply(self.original, self.site, spec)
        except (SyntaxError, ValueError, KeyError) as exc:
            return {s["id"]: {"id": s["id"], "output": None, "error": f"rewrite failed: {exc}", "credits": 0,
                              "calls": 0, "ms": 0, "raw": None} for s in samples}
        (self.copy / self.site.file).write_text(new_source, encoding="utf-8")
        results = run_function(self.root, rewrite.module_name(self.copy, self.site.file), self.site.function,
                               samples, before_model=before_model, cache_path=self.cache_path,
                               concurrency=concurrency)
        for r in results:
            sie.LEDGER.add("after", r["credits"], r["calls"], replayed=r.get("cached_credits") or 0.0)
        return {r["id"]: r for r in results}

    def close(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)


# ------------------------------------------------------------ comparing outputs

_DATE_FORMATS = ["%Y-%m-%d", "%d %b %Y", "%d %B %Y", "%b %d, %Y", "%B %d, %Y", "%b %d %Y", "%B %d %Y",
                 "%d/%m/%Y", "%m/%d/%Y", "%d.%m.%Y", "%Y/%m/%d", "%d-%m-%Y", "%d %b, %Y", "%d %B, %Y"]


def norm(value):
    """Loose canonical form: case, whitespace, currency signs, thousands separators, date formats."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, (list, tuple)):
        return [norm(v) for v in value]
    if isinstance(value, dict):
        return {k: norm(v) for k, v in value.items()}
    text = re.sub(r"\s+", " ", str(value)).strip().lower().strip(".")
    if text in ("", "null", "none", "n/a"):
        return None
    money = re.sub(r"^(usd|eur|gbp|inr)\s*|\s*(usd|eur|gbp|inr)$|[$€£₹,]", "", text).strip()
    try:
        return float(money)
    except ValueError:
        pass
    cleaned = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", text).replace("sept", "sep")
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(cleaned, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return text


def same(a, b) -> bool:
    return norm(a) == norm(b)


def _truthy(v):
    if v is None or isinstance(v, bool):
        return v
    if isinstance(v, str):
        return v.strip().lower().startswith(("yes", "true", "y"))
    return bool(v)


def _as_list(v) -> list:
    return [str(x) for x in v] if isinstance(v, (list, tuple)) else []


def compare(kind: str, before, after, gold=None) -> dict:
    """Per-sample comparison: agree (0..1), ok (agree, or the specialist matches gold), right_before/after."""
    has_gold = gold is not None
    if kind == "yes_no":
        before, after = _truthy(before), _truthy(after)
        gold = _truthy(gold) if has_gold else None
    if kind in ("label", "yes_no"):
        agree = 1.0 if same(before, after) else 0.0
        rb = same(before, gold) if has_gold else None
        ra = same(after, gold) if has_gold else None
        ok = 1.0 if (agree or ra) else 0.0
        return {"agree": agree, "ok": ok, "right_before": rb, "right_after": ra}
    if kind == "extract":
        b = before if isinstance(before, dict) else {}
        a = after if isinstance(after, dict) else {}
        g = gold if isinstance(gold, dict) else {}
        fields = sorted(set(b) | set(a) | set(g)) or ["_"]
        agree = sum(same(b.get(f), a.get(f)) for f in fields) / len(fields)
        ok = sum(same(b.get(f), a.get(f)) or (has_gold and same(a.get(f), g.get(f))) for f in fields) / len(fields)
        rb = sum(same(b.get(f), g.get(f)) for f in fields) / len(fields) if has_gold else None
        ra = sum(same(a.get(f), g.get(f)) for f in fields) / len(fields) if has_gold else None
        return {"agree": agree, "ok": ok, "right_before": rb, "right_after": ra}
    if kind == "rank":
        b, a = _as_list(before), _as_list(after)
        k = min(5, len(b)) or 1
        agree = len(set(b[:k]) & set(a[:k])) / k if b else (1.0 if not a else 0.0)
        rb = (b[:1] == [str(gold)]) if has_gold else None
        ra = (a[:1] == [str(gold)]) if has_gold else None
        ok = 1.0 if (ra and not rb) else agree
        return {"agree": agree, "ok": ok, "right_before": rb, "right_after": ra}
    raise ValueError(kind)


THRESHOLD_KEY = {"label": "label_agreement", "yes_no": "yes_no_agreement", "extract": "extract_field_match",
                 "rank": "rank_overlap_at_5"}


@dataclass
class GateResult:
    passed: bool
    kind: str
    n: int
    agreement: float
    adjusted_agreement: float | None
    threshold: float
    before_accuracy: float | None
    after_accuracy: float | None
    errors: int
    reasons: list[str]
    failures: list[dict] = field(default_factory=list)
    cost: dict = field(default_factory=dict)

    @property
    def score(self) -> float:
        """One number to compare attempts by (higher is better)."""
        base = self.adjusted_agreement if self.adjusted_agreement is not None else self.agreement
        return base - (self.errors / max(self.n, 1))

    def to_dict(self) -> dict:
        return {**asdict(self), "score": self.score}


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def wilson_lower(p: float, n: int, z: float) -> float:
    """Lower end of the Wilson interval for a proportion p measured on n rows (z=0: p itself)."""
    if n == 0:
        return 0.0
    if z <= 0:
        return p
    d = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / d
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, centre - half)


def accuracy_change_lower(diffs: list[float], z: float) -> float:
    """Low end of a one-sided z-interval on the mean per-row accuracy change (right after - right before).

    Paired rows, so only the rows where the two disagree on correctness carry the noise. z=0: the mean itself."""
    n = len(diffs)
    if n == 0:
        return 0.0
    mean = sum(diffs) / n
    if z <= 0 or n < 2:
        return mean
    var = sum((d - mean) ** 2 for d in diffs) / (n - 1)
    return mean - z * math.sqrt(var / n)


def gate(kind: str, samples: list[dict], before: dict[str, dict], after: dict[str, dict], rules: dict,
         max_failures: int = 12) -> GateResult:
    g = rules["gate"]
    threshold = float(g[THRESHOLD_KEY[kind]])
    rows, failures = [], []
    errors = 0
    first_error = None
    for s in samples:
        b, a = before.get(s["id"], {}), after.get(s["id"], {})
        if b.get("error"):
            continue  # the original failed on this input: nothing to compare against
        if a.get("error"):
            errors += 1
            first_error = first_error or a["error"]
        c = compare(kind, b.get("output"), a.get("output"), s.get("gold"))
        rows.append(c)
        if c["agree"] < 1.0 and len(failures) < max_failures:
            failures.append({"id": s["id"], "args": _short_args(s["args"]), "before": b.get("output"),
                             "after": a.get("output"), "gold": s.get("gold"), "error": a.get("error")})
    n = len(rows)
    agreement = _mean([r["agree"] for r in rows]) or 0.0
    has_gold = any(s.get("gold") is not None for s in samples)
    adjusted = _mean([r["ok"] for r in rows]) if has_gold and g.get("forgive_correct_disagreements", True) else None
    acc_b = _mean([r["right_before"] for r in rows]) if has_gold else None
    acc_a = _mean([r["right_after"] for r in rows]) if has_gold else None
    metric = adjusted if adjusted is not None else agreement
    reasons = []
    passed = n > 0
    if n == 0:
        reasons.append("no samples to compare (the original function failed on every input)")
    if errors:
        passed = False
        reasons.append(f"the rewritten function raised on {errors}/{n} samples: {first_error[:300]}")
    if metric < threshold:
        passed = False
        name = "agreement (disagreements where the specialist matched the real answer forgiven)" \
            if adjusted is not None else "agreement"
        reasons.append(f"{name} {metric:.1%} is below the {threshold:.0%} gate")
    else:
        # A pass on few rows can be luck: also ask that the worst case the rows allow is not far under the bar.
        z, tolerance = float(g.get("confidence_z", 0)), float(g.get("confidence_tolerance", 0))
        lower = wilson_lower(metric, n, z)
        if n and lower < threshold - tolerance:
            passed = False
            gap = f"more than {tolerance:.0%} under" if tolerance > 0 else "under"
            reasons.append(f"{metric:.1%} on {n} rows is too few to be sure: the true rate could be as low as "
                           f"{lower:.1%}, {gap} the {threshold:.0%} gate (add samples)")
    if acc_b is not None and acc_a is not None:
        max_drop = float(g["max_accuracy_drop_vs_before"])
        diffs = [float(r["right_after"]) - float(r["right_before"]) for r in rows
                 if r["right_before"] is not None and r["right_after"] is not None]
        acc_z = float(g.get("accuracy_confidence_z", 0))
        low = accuracy_change_lower(diffs, acc_z)
        if acc_a < acc_b - max_drop:
            passed = False
            reasons.append(f"accuracy on real answers fell from {acc_b:.1%} to {acc_a:.1%}")
        elif low < -max_drop:
            passed = False
            reasons.append(f"accuracy on real answers went from {acc_b:.1%} to {acc_a:.1%}; on {len(diffs)} rows "
                           f"the true change could be as bad as {low:+.1%}, past the {max_drop:.0%} allowed drop "
                           f"(add samples)")
    cost = cost_summary(samples, before, after)
    return GateResult(passed, kind, n, agreement, adjusted, threshold, acc_b, acc_a, errors, reasons, failures, cost)


def cost_summary(samples: list[dict], before: dict[str, dict], after: dict[str, dict]) -> dict:
    ids = [s["id"] for s in samples]
    b = [before[i] for i in ids if i in before and not before[i].get("error")]
    a = [after[i] for i in ids if i in after and not after[i].get("error")]
    out = {
        "before_credits_per_call": _mean([r["credits"] for r in b]) or 0.0,
        "after_credits_per_call": _mean([r["credits"] for r in a]) or 0.0,
        "before_ms": _median([r["ms"] for r in b]),
        "after_ms": _median([r["ms"] for r in a]),
    }
    bc, ac = out["before_credits_per_call"], out["after_credits_per_call"]
    out["saving"] = (1 - ac / bc) if bc else None
    return out


def _median(xs):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    mid = len(xs) // 2
    return xs[mid] if len(xs) % 2 else (xs[mid - 1] + xs[mid]) / 2


def _short_args(args: dict, limit: int = 240) -> dict:
    out = {}
    for k, v in args.items():
        text = v if isinstance(v, str) else json.dumps(v)
        out[k] = text if len(text) <= limit else text[:limit] + "…"
    return out


# ------------------------------------------------------------ tuning (tune half only)


def tune_threshold(spec: dict, samples: list[dict], before: dict[str, dict], after: dict[str, dict],
                   rules: dict) -> tuple[float | None, float]:
    """For a two-option label, pick the probability the positive option needs, on the tune half.

    The function's output depends only on which option won, so each threshold is scored offline
    from the probabilities SIE already returned. Returns (threshold or None, tuned score)."""
    options = list(spec.get("options") or {})
    if spec.get("kind") not in ("yes_no", "label") or len(options) != 2:
        return None, -1.0
    positive = spec.get("positive") or options[0]
    other = [o for o in options if o != positive][0]
    output_of: dict[str, object] = {}
    probs: dict[str, float] = {}
    for s in samples:
        a = after.get(s["id"]) or {}
        raw = a.get("raw") or {}
        if a.get("error") or not raw.get("choice"):
            continue
        output_of.setdefault(raw["choice"], a.get("output"))
        probs[s["id"]] = float((raw.get("probabilities") or {}).get(positive, 0.0))
    if set(output_of) != {positive, other}:
        return None, -1.0
    best_t, best = None, -1.0
    for step in range(5, 96, 5):
        t = step / 100
        simulated = {sid: {**after[sid], "output": output_of[positive if p >= t else other]}
                     for sid, p in probs.items()}
        result = gate(spec["kind"], samples, before, {**after, **simulated}, rules)
        if result.score > best + 1e-9 or (abs(result.score - best) < 1e-9 and abs(t - 0.5) < abs((best_t or 0) - 0.5)):
            best_t, best = t, result.score
    return best_t, best


# ------------------------------------------------------------ the confidence cascade
# The specialist answers when it is sure; below a cutoff the original LLM call runs instead. The cutoff is
# chosen on the tune half from the probabilities SIE already returned, so choosing it costs nothing, and the
# held-out half then runs the real cascade code. The helper template computes confidence the same way.


def deciding_gate(run: dict) -> dict:
    """The gate result that decided a site: the cascade's when it migrated as a cascade, else the full swap's."""
    c = run.get("cascade") or {}
    if run.get("status") == "migrated" and c.get("gate") and (run.get("spec") or {}).get("min_confidence") is not None:
        return c["gate"]
    return run.get("held_out_gate") or {}


def cascade_note(run: dict) -> str | None:
    """One sentence on the cascade, for evidence, PR bodies and reports."""
    c, spec = run.get("cascade") or {}, run.get("spec") or {}
    if run.get("status") != "migrated" or spec.get("min_confidence") is None:
        return None
    return (f"Confidence cascade: the specialist answers when it is at least {spec['min_confidence']:.2f} sure "
            f"({c.get('held_out_share', 0):.0%} of held-out inputs); otherwise the original LLM call runs unchanged.")


def confidence_of(raw: dict | None, spec: dict) -> float | None:
    """How sure the specialist was of the option it finally chose (after any tuned threshold)."""
    probs = (raw.get("probabilities") if isinstance(raw, dict) else None) or {}
    if not probs:
        return None
    probs = {k: float(v) for k, v in probs.items()}
    positive, threshold = spec.get("positive"), spec.get("threshold")
    if positive and threshold is not None:
        p = probs.get(positive, 0.0)
        if p >= float(threshold):
            return p
        others = [v for k, v in probs.items() if k != positive]
        return max(others) if others else 1.0 - p
    return max(probs.values())


def with_cascade(spec: dict, samples: list[dict], before: dict[str, dict], after: dict[str, dict],
                 cutoff: float) -> tuple[dict[str, dict], float]:
    """What the cascade would have returned: below `cutoff` the original's (recorded) output and cost.
    Returns (simulated after, share of rows the specialist answered)."""
    out, mine, total = dict(after), 0, 0
    for s in samples:
        a, b = after.get(s["id"]), before.get(s["id"])
        if not a or not b or b.get("error"):
            continue
        total += 1
        conf = confidence_of(a.get("raw"), spec)
        if a.get("error") or conf is None or conf < cutoff:
            out[s["id"]] = {**a, "output": b.get("output"), "error": None, "fallback": True,
                            "credits": (a.get("credits") or 0) + (b.get("credits") or 0)}
        else:
            mine += 1
    return out, (mine / total if total else 0.0)


def pick_cutoff(kind: str, spec: dict, samples: list[dict], before: dict[str, dict], after: dict[str, dict],
                rules: dict) -> dict | None:
    """The lowest confidence cutoff whose cascade clears the gate, by a safety margin, on these rows.
    Returns {"cutoff", "share", "score"} or None if the specialist cannot take enough of the traffic."""
    c = rules.get("cascade") or {}
    if not c.get("enabled", True) or kind not in ("label", "yes_no"):
        return None
    margin, min_share = float(c.get("tune_margin", 0.02)), float(c.get("min_share", 0.2))
    threshold = float(rules["gate"][THRESHOLD_KEY[kind]])
    # the bounds are the held-out half's job
    plain = {**rules, "gate": {**rules["gate"], "confidence_z": 0, "accuracy_confidence_z": 0}}
    confs = sorted({x for s in samples
                    if (x := confidence_of((after.get(s["id"]) or {}).get("raw"), spec)) is not None})
    for cut in confs:
        mixed, share = with_cascade(spec, samples, before, after, cut)
        if share < min_share:
            break
        g = gate(kind, samples, before, mixed, plain)
        metric = g.adjusted_agreement if g.adjusted_agreement is not None else g.agreement
        if g.passed and metric >= threshold + margin:
            return {"cutoff": cut, "share": share, "score": g.score}
    return None
