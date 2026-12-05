"""Decide what kind of job each call site does, from evidence in the code.

Usage evidence (what the code does with the reply) decides. Prompt wording only adds a hint,
and a hint alone never reaches the confidence needed to migrate: such sites are marked
`needs_check` for a GLiNER2.5-Decide pass on SIE (added once an SIE key is configured).
Anything unclear defaults to "generate", which Tailorcut leaves alone. A missed migration
costs money; a wrong one breaks the app.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from tailorcut.scan import CallSite

YES_NO_WORDS = {"yes", "no", "true", "false", "y", "n"}
ONE_OF = re.compile(r"(?:one of|either|from)\s*[:\-]?\s*([^\n.]+)", re.IGNORECASE)
JSON_FIELDS = re.compile(r"extract\s+(.+?)\s+(?:from|as|into)\b", re.IGNORECASE)


@dataclass
class Classification:
    site_id: str
    kind: str  # label | yes_no | extract | rank | embed | generate
    confidence: float
    target_model: str | None
    labels: list[str] = field(default_factory=list)
    fields: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    needs_check: bool = False  # only prompt hints, no usage evidence: confirm with Decide

    @property
    def migrate(self) -> bool:
        return self.kind != "generate" and self.target_model is not None

    def to_dict(self) -> dict:
        return {**asdict(self), "migrate": self.migrate}


def _split_list(text: str) -> list[str]:
    parts = re.split(r",|\bor\b|\band\b|/", text)
    words = [p.strip(" '\"`*").lower() for p in parts]
    return [w for w in words if w and re.fullmatch(r"[a-z][a-z0-9_ \-]{0,40}", w) and len(w.split()) <= 3]


def prompt_labels(prompt: str) -> list[str]:
    match = ONE_OF.search(prompt)
    return _split_list(match.group(1)) if match else []


def prompt_fields(prompt: str) -> list[str]:
    match = JSON_FIELDS.search(prompt)
    if not match:
        return []
    return [f.replace(" ", "_") for f in _split_list(match.group(1))]


def prompt_hint(prompt: str, hints: dict[str, list[str]]) -> str | None:
    text = prompt.lower()
    scores = {kind: sum(text.count(word) for word in words) for kind, words in hints.items()}
    best = max(scores, key=lambda k: scores[k]) if scores else None
    return best if best and scores[best] > 0 else None


def classify(site: CallSite, rules: dict) -> Classification:
    kinds = rules["kinds"]
    min_conf = float(rules.get("min_confidence", 0.6))
    u = site.usage
    hint = prompt_hint(site.prompt, rules.get("prompt_hints", {}))
    literals = [s.strip().lower() for s in u.compared_literals if s.strip()]

    def result(kind: str, confidence: float, reasons: list[str], **extra) -> Classification:
        if kind != "generate" and confidence < min_conf:
            reasons = reasons + [f"confidence {confidence:.2f} is under {min_conf}: left alone until confirmed"]
            return Classification(site.id, "generate", confidence, None, reasons=reasons, needs_check=True, **extra)
        return Classification(site.id, kind, confidence, kinds[kind].get("target_model"), reasons=reasons, **extra)

    # 1. Embeddings are unambiguous.
    if site.api == "embed":
        return result("embed", 0.99, ["embeddings API call"] + u.evidence)

    # 2. Reply checked against yes/no words.
    if literals and set(literals) <= YES_NO_WORDS:
        return result("yes_no", 0.9, u.evidence, labels=sorted(set(literals)))

    # 3. Reply checked against a set of labels.
    if len(set(literals)) >= 2:
        labels = list(dict.fromkeys(literals))
        from_prompt = prompt_labels(site.prompt)
        reasons = list(u.evidence)
        conf = 0.9
        if from_prompt and set(from_prompt) != set(labels):
            reasons.append(f"prompt lists {from_prompt}, code checks {labels}: using the code's labels")
            conf = 0.8
        return result("label", conf, reasons, labels=labels)

    # 4. Parsed JSON read by key, or a JSON schema → extraction.
    if (u.json_parsed and u.json_keys and not u.json_iterated) or site.schema_fields:
        fields = list(dict.fromkeys(site.schema_fields + u.json_keys))
        reasons = list(u.evidence)
        if site.response_format:
            reasons.append(f"response_format is {site.response_format}")
        return result("extract", 0.85, reasons, fields=fields)

    # 5. Parsed JSON used as a list → ranking, if the prompt talks about relevance.
    if u.json_parsed and u.json_iterated:
        if hint == "rank":
            return result("rank", 0.8, u.evidence + ["prompt asks for a relevance ranking"])
        return result("rank", 0.5, u.evidence + ["list output, but the prompt doesn't mention ranking"])

    # 6. A single label compared, plus a label list in the prompt.
    if len(literals) == 1 and (from_prompt := prompt_labels(site.prompt)):
        labels = list(dict.fromkeys(from_prompt + literals))
        return result("label", 0.7, u.evidence + [f"prompt lists labels {from_prompt}"], labels=labels)

    # 7. Only the prompt suggests a kind: not enough to migrate.
    if hint and hint != "generate":
        extra = {}
        if hint == "label":
            extra["labels"] = prompt_labels(site.prompt)
        if hint == "extract":
            extra["fields"] = prompt_fields(site.prompt)
        return result(hint, 0.5, u.evidence + [f"only the prompt suggests '{hint}'; no usage evidence"], **extra)

    # 8. Free text used as it is.
    reasons = u.evidence or ["no structured use of the reply found"]
    return Classification(site.id, "generate", 0.9 if u.returned else 0.7, None, reasons=reasons + ["open-ended text: left alone"])
