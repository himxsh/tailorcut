"""One call site, end to end: samples -> before -> convert -> gate -> escalate -> held-out gate.

Modes (used by the evaluation to compare against baselines):
- full: the first model converts (with memory), the escalation agent fixes failures.
- naive: copy option names from the code, no descriptions, no tuning, no agent.
- escalation_only: the escalation model does every attempt, no cheap first model.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path

from rich.console import Console

from tailorcut import convert, escalate, rewrite, samples as samples_mod, shadow, sie
from tailorcut.classify import Classification
from tailorcut.memory import Memory
from tailorcut.scan import CallSite

console = Console(stderr=True)


@dataclass
class Options:
    n_samples: int = 1000  # the CLI, CI and MCP pass rules.yaml gate.samples_per_site
    mode: str = "full"  # full | naive | escalation_only
    concurrency: int = 8
    seed: int = 7
    verbose: bool = True
    samples: list[dict] | None = None  # use these rows instead of looking for or generating samples


@dataclass
class SiteRun:
    site: dict
    classification: dict
    status: str  # migrated | rejected | skipped
    reason: str
    samples: dict = field(default_factory=dict)
    attempts: list[dict] = field(default_factory=list)
    escalation: dict | None = None
    spec: dict | None = None
    tune_gate: dict | None = None
    held_out_gate: dict | None = None
    cascade: dict | None = None  # set when the full swap failed and a confidence cascade was tried
    credits: dict = field(default_factory=dict)  # billed credits per purpose
    replayed_credits: float = 0.0  # specialist requests the gate cache answered again for free (not billed)
    seconds: float = 0.0
    files: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return self.__dict__.copy()


def _say(opts: Options, msg: str) -> None:
    if opts.verbose:
        console.print(msg)


def _ledger_snapshot() -> dict:
    return dict(sie.LEDGER.credits)


def _ledger_diff(before: dict) -> dict:
    now = sie.LEDGER.credits
    return {k: round(now[k] - before.get(k, 0.0), 2) for k in now if now[k] - before.get(k, 0.0)}


def run_site(repo: Path, site: CallSite, cls: Classification, rules: dict, opts: Options, memory: Memory,
             workdir: Path) -> SiteRun:
    start, ledger0 = time.time(), _ledger_snapshot()
    replayed0 = sum(sie.LEDGER.replayed.values())
    run = SiteRun(site=site.to_dict(), classification=cls.to_dict(), status="skipped", reason="")
    name = f"{site.file}:{site.line} {site.function}()"

    def done(status: str, reason: str) -> SiteRun:
        run.status, run.reason = status, reason
        run.credits = _ledger_diff(ledger0)
        run.replayed_credits = round(sum(sie.LEDGER.replayed.values()) - replayed0, 2)
        run.seconds = round(time.time() - start, 1)
        colour = {"migrated": "green", "rejected": "yellow", "skipped": "dim"}[status]
        _say(opts, f"[{colour}]{status}[/{colour}] {name}: {reason}")
        return run

    if not cls.migrate:
        return done("skipped", "open-ended generation: left alone" if cls.kind == "generate"
                    else f"{cls.kind}: no specialist model")
    if rules["kinds"][cls.kind].get("needs_reindex"):
        return done("skipped", "switching embedding models means re-indexing every stored vector, so it is "
                               "reported, not rewritten")
    if not site.function:
        return done("skipped", "module-level call: nothing to run it through")
    if site.shape in rewrite.UNREWRITABLE:
        return done("skipped", rewrite.UNREWRITABLE[site.shape])

    limit = convert.max_options(rules, cls.target_model)
    if cls.kind in ("label", "yes_no") and limit is not None and len(cls.labels) > limit:
        return done("skipped", f"{len(cls.labels)} labels, but {cls.target_model} accepts at most {limit} options "
                               "per request (rules.yaml model_limits): held before spending any credits")

    floor = float(rules.get("budget", {}).get("stop_below_usd", 10))
    bal = sie.check_budget(floor)
    _say(opts, f"  SIE balance ${bal['usd']:.2f} (stops below ${floor:.0f})")
    source = (repo / site.file).read_text(encoding="utf-8")
    func_src = shadow.function_source(repo, site)
    _say(opts, f"[bold]{name}[/bold] ({cls.kind}) → {rules['kinds'][cls.kind]['target_model']}")

    # 1. samples
    sample_model = rules.get("samples", {}).get("model") or rules["rewrite"]["first_model"]
    if opts.samples is not None:
        rows, source_kind = list(opts.samples), "given"
    else:
        rows, source_kind = samples_mod.get_samples(repo, site, cls, func_src, opts.n_samples, sample_model, workdir)
    tune, held = shadow.split(rows, opts.seed)
    run.samples = {"n": len(rows), "source": source_kind, "tune": len(tune), "held_out": len(held),
                   "with_gold": sum(r.get("gold") is not None for r in rows), "writer": sample_model}
    _say(opts, f"  samples: {len(rows)} ({source_kind}), tune {len(tune)} / held-out {len(held)}")
    if len(tune) < 4 or len(held) < 4:
        return done("skipped", f"only {len(rows)} usable samples")

    # 2. the original function on every sample
    sie.check_budget(floor)
    cache = shadow.BeforeCache(workdir / "cache.sqlite")
    before = shadow.run_before(repo, site, rows, cache, rules["before_model"], opts.concurrency)
    failed = [r for r in before.values() if r.get("error")]
    run.samples["before_errors"] = len(failed)
    run.samples["before_error_example"] = failed[0]["error"][:200] if failed else None
    _say(opts, f"  before: {len(rows) - len(failed)} ok, {len(failed)} errors")
    if len(failed) > len(rows) / 2:
        return done("skipped", f"the original function failed on {len(failed)}/{len(rows)} samples: "
                               f"{failed[0]['error'][:200]}")

    ws = shadow.Workspace(repo, site, workdir / "sie_cache.sqlite")
    try:
        def evaluate(spec: dict, problems: list[str], by: str, model: str, notes: str = "") -> dict:
            entry = {"by": by, "model": model, "spec": spec, "problems": problems, "notes": notes, "gate": None}
            if not problems:
                after = ws.run(spec, tune, opts.concurrency)
                entry["gate"] = shadow.gate(cls.kind, tune, before, after, rules).to_dict()
                entry["_after"] = after
            run.attempts.append({k: v for k, v in entry.items() if k != "_after"})
            g = entry["gate"]
            _say(opts, f"  attempt {len(run.attempts)} ({by}): " + (
                f"problems: {'; '.join(problems)}" if problems else
                f"agreement {g['agreement']:.1%}" + (f", forgiving correct {g['adjusted_agreement']:.1%}"
                                                     if g['adjusted_agreement'] is not None else "")
                + (" ✓" if g["passed"] else "")))
            return entry

        def better(a: dict | None, b: dict) -> bool:
            return b.get("gate") is not None and (a is None or a.get("gate") is None
                                                  or b["gate"]["score"] > a["gate"]["score"])

        best: dict | None = None
        hints = memory.recall(cls.kind, site.prompt, exclude_site=f"{repo.name}/{site.id}")

        if opts.mode == "naive":
            spec = convert.naive_spec(source, site, cls, rules)
            best = evaluate(spec, [], "naive", "-")
        else:
            first = rules["rewrite"]["escalation_model"] if opts.mode == "escalation_only" else rules["rewrite"]["first_model"]
            n_first = rules["rewrite"]["first_attempts"]
            feedback = None
            for _ in range(n_first):
                try:
                    spec, problems, notes = convert.llm_spec(first, source, site, cls, rules, purpose="convert",
                                                             hints=hints, feedback=feedback)
                except RuntimeError as exc:
                    run.attempts.append({"by": "first", "model": first, "error": str(exc)})
                    continue
                entry = evaluate(spec, problems, "first" if opts.mode == "full" else "escalation_model", first, notes)
                if better(best, entry):
                    best = entry
                if entry["gate"] and entry["gate"]["passed"]:
                    break
                feedback = {"previous": escalate.spec_to_raw(spec), "problems": problems,
                            "disagreements": (entry["gate"] or {}).get("failures", [])[:8]}
                feedback = [feedback]

            if not (best and best.get("gate") and best["gate"]["passed"]):
                sie.check_budget(floor)
                esc_model = rules["rewrite"]["escalation_model"]
                _say(opts, f"  escalating to {esc_model}")

                def evaluate_raw(raw: dict) -> dict:
                    spec, problems = convert.normalize(raw, source, site, cls, rules, model=raw.get("model"))
                    entry = evaluate(spec, problems, "escalation", esc_model)
                    return {"spec": spec, "problems": problems, "gate": entry["gate"], "_entry": entry}

                start_best = best or {"spec": convert.naive_spec(source, site, cls, rules), "gate": None}
                result = escalate.escalate(
                    esc_model, rules["rewrite"]["escalation_attempts"],
                    convert.context(source, site, cls), {"spec": start_best["spec"], "gate": start_best.get("gate")},
                    evaluate_raw, workdir)
                run.escalation = {"lesson": result["lesson"], "attempts": result["attempts"], "log": result["log"]}
                if result["best"].get("gate") and better(best, result["best"]):
                    best = {**result["best"], "by": "escalation"}
                if result["lesson"]:
                    memory.add({"site_key": f"{repo.name}/{site.id}", "kind": cls.kind, "prompt": site.prompt,
                                "lesson": result["lesson"], "passed": False})

        if not best or not best.get("gate"):
            return done("rejected", "no conversion could be run: " + "; ".join(
                p for a in run.attempts for p in (a.get("problems") or [a.get("error", "")]))[:400])

        spec = dict(best["spec"])
        # 3. tune the decision threshold of a two-way choice, on the tune half only
        if opts.mode != "naive" and spec.get("kind") in ("yes_no", "label") and len(spec.get("options", {})) == 2:
            after_tune = ws.run(spec, tune, opts.concurrency)
            t, score = shadow.tune_threshold(spec, tune, before, after_tune, rules)
            current = shadow.gate(cls.kind, tune, before, after_tune, rules).score
            if t is not None and score > current + 1e-9:
                spec["positive"] = spec.get("positive") or next(iter(spec["options"]))
                spec["threshold"] = t
                _say(opts, f"  tuned threshold: {spec['positive']} needs p ≥ {t:.2f} (tune score {current:.3f} → {score:.3f})")
        run.spec = spec
        after_tune = ws.run(spec, tune, opts.concurrency)
        run.tune_gate = shadow.gate(cls.kind, tune, before, after_tune, rules).to_dict()

        sie.check_budget(floor)
        # 4. the decision: the held-out half, never seen by the converter, the agent or the tuning
        after_held = ws.run(spec, held, opts.concurrency)
        held_gate = shadow.gate(cls.kind, held, before, after_held, rules)
        run.held_out_gate = held_gate.to_dict()
        run.held_out_gate["records"] = [
            {"id": s["id"], "args": s["args"], "gold": s.get("gold"), "before": before[s["id"]].get("output"),
             "after": after_held.get(s["id"], {}).get("output")}
            for s in held if not before[s["id"]].get("error")]
        c = held_gate.cost
        _say(opts, f"  held-out: agreement {held_gate.agreement:.1%}"
                   + (f" (forgiving correct {held_gate.adjusted_agreement:.1%})" if held_gate.adjusted_agreement is not None else "")
                   + (f", accuracy {held_gate.before_accuracy:.1%} → {held_gate.after_accuracy:.1%}"
                      if held_gate.before_accuracy is not None else "")
                   + f", credits/call {c['before_credits_per_call']:.1f} → {c['after_credits_per_call']:.1f}")

        memory.add({"site_key": f"{repo.name}/{site.id}", "kind": cls.kind, "prompt": site.prompt,
                    "labels": cls.labels, "fields": cls.fields, "spec": spec, "passed": held_gate.passed,
                    "metric": held_gate.adjusted_agreement if held_gate.adjusted_agreement is not None
                    else held_gate.agreement, "reasons": held_gate.reasons})
        if held_gate.passed:
            return done("migrated", f"held-out agreement {held_gate.agreement:.1%}, "
                                    f"{(c['saving'] or 0):.0%} fewer credits per call")

        # 5. the full swap failed: can the specialist take the inputs it is sure about, and leave the rest
        #    to the original call? The cutoff comes from the tune half; the held-out half runs the real cascade.
        if opts.mode != "naive":
            pick = shadow.pick_cutoff(cls.kind, spec, tune, before, after_tune, rules)
            if pick is None:
                run.cascade = {"tried": True, "cutoff": None,
                               "reason": "no confidence cutoff clears the gate on the tune half while the specialist "
                                         f"still answers at least {float((rules.get('cascade') or {}).get('min_share', .2)):.0%}"}
            else:
                c_spec = {**spec, "min_confidence": pick["cutoff"]}
                sie.check_budget(floor)
                after_c = ws.run(c_spec, held, opts.concurrency, before_model=rules["before_model"])
                c_gate = shadow.gate(cls.kind, held, before, after_c, rules)
                rows = [after_c.get(s["id"], {}) for s in held if not before[s["id"]].get("error")]
                share = sum(1 for r in rows if not (r.get("raw") or {}).get("fallback")) / max(len(rows), 1)
                run.cascade = {"tried": True, "cutoff": pick["cutoff"], "tune_share": pick["share"],
                               "held_out_share": share, "gate": c_gate.to_dict()}
                run.cascade["gate"]["records"] = [
                    {"id": s["id"], "args": s["args"], "gold": s.get("gold"), "before": before[s["id"]].get("output"),
                     "after": after_c.get(s["id"], {}).get("output"),
                     "fallback": bool((after_c.get(s["id"], {}).get("raw") or {}).get("fallback"))}
                    for s in held if not before[s["id"]].get("error")]
                cc = c_gate.cost
                _say(opts, f"  cascade: specialist answers when ≥ {pick['cutoff']:.2f} sure "
                           f"({share:.0%} of held-out inputs), agreement {c_gate.agreement:.1%}"
                           + (f" (forgiving correct {c_gate.adjusted_agreement:.1%})"
                              if c_gate.adjusted_agreement is not None else "") + (" ✓" if c_gate.passed else ""))
                if c_gate.passed:
                    run.spec = c_spec
                    return done("migrated", f"cascade: the specialist answers {share:.0%} of inputs (when at least "
                                            f"{pick['cutoff']:.2f} sure) and the original call the rest; held-out "
                                            f"agreement {c_gate.agreement:.1%}, {(cc['saving'] or 0):.0%} fewer "
                                            f"credits per call")
                return done("rejected", "; ".join(held_gate.reasons) + " | cascade at "
                            f"{pick['cutoff']:.2f} ({share:.0%} of inputs): " + "; ".join(c_gate.reasons))
        return done("rejected", "; ".join(held_gate.reasons))
    finally:
        ws.close()


def score_spec(repo: Path, site: CallSite, cls: Classification, rules: dict, spec: dict, rows: list[dict],
               workdir: Path, concurrency: int = 8) -> dict:
    """Score a frozen spec on new rows, with no conversion or tuning: does a gate decision made on a
    small held-out half hold on data the spec never saw? Returns the gate result plus per-row records
    (before, after, gold and the specialist's raw output, which carries its confidence)."""
    cache = shadow.BeforeCache(workdir / "cache.sqlite")
    before = shadow.run_before(repo, site, rows, cache, rules["before_model"], concurrency)
    ws = shadow.Workspace(repo, site, workdir / "sie_cache.sqlite")
    try:
        after = ws.run(spec, rows, concurrency)
    finally:
        ws.close()
    result = shadow.gate(cls.kind, rows, before, after, rules).to_dict()
    result["records"] = [
        {"id": r["id"], "gold": r.get("gold"), "before": before[r["id"]].get("output"),
         "before_error": before[r["id"]].get("error"), "after": after.get(r["id"], {}).get("output"),
         "after_error": after.get(r["id"], {}).get("error"), "raw": after.get(r["id"], {}).get("raw"),
         "credits_before": before[r["id"]].get("credits"), "credits_after": after.get(r["id"], {}).get("credits")}
        for r in rows]
    return result
