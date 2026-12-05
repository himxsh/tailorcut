"""Load rules.yaml: from --rules, the current directory, or the copy shipped with the repo."""

from __future__ import annotations

from pathlib import Path

import yaml

REPO_RULES = Path(__file__).resolve().parents[2] / "rules.yaml"


def load_rules(path: str | Path | None = None) -> dict:
    candidates = [Path(path)] if path else [Path.cwd() / "rules.yaml", REPO_RULES]
    for candidate in candidates:
        if candidate.is_file():
            with candidate.open(encoding="utf-8") as fh:
                return yaml.safe_load(fh)
    raise FileNotFoundError(f"rules.yaml not found (looked in {', '.join(map(str, candidates))})")
