"""Summarise Track B (does the scanner work on real code?) into eval/repos/results.md.

Inputs: out/scan_before.json and out/scan_after.json (scan_repos.py with the scanner before and after the
fixes this study led to) and labels.json (hand labels for 120 random grep hits).
"""
import collections
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONVERTIBLE = {"label", "yes_no", "extract", "rank"}
LEAVE = {"wrapper", "generate", "agent_tool_call", "numeric_score"}  # right answer: leave it alone


def load(tag):
    return json.loads((HERE / "out" / f"scan_{tag}.json").read_text())


def kind_at(scan, repo, file, line):
    r = scan[repo]
    for h in r["grep"]:
        if h["file"] == file and h["line"] == line:
            return None if h["scanner"] is None else r["sites"][h["scanner"]]["kind"]
    return None


def coverage(scan):
    hits, found = collections.Counter(), collections.Counter()
    for r in scan.values():
        for h in r["grep"]:
            if not h["test"]:
                hits[h["style"]] += 1
                found[h["style"]] += h["scanner"] is not None
    return hits, found


def flags(scan):
    out = []
    for name, r in scan.items():
        for s in r["sites"]:
            if not s["test"] and s["kind"] in CONVERTIBLE:
                out.append((name, s))
    return out


def verdict(truth, kind):
    """How the scanner did on one real call site."""
    if kind is None:
        return "missed"
    if truth in CONVERTIBLE:
        return "right" if kind in CONVERTIBLE else "missed task"
    if truth == "embed":
        return "right" if kind == "embed" else "wrong"
    return "right" if kind == "generate" else "false flag"


STAGES = [("before", "first scanner"), ("after", "precision fixes"), ("reach", "+ LangChain, HTTP, wrappers")]

# Hand audit of every site the final scanner calls convertible (read in the cloned repo): real or not.
AUDIT: dict[str, str] = {
    "Shubhamsaboo_awesome-llm-apps/rag_tutorials/ai_blog_search/app.py:147": "real: RAG relevance grader, yes/no",
    "Shubhamsaboo_awesome-llm-apps/rag_tutorials/corrective_rag/corrective_rag.py:338": "real: RAG relevance grader, yes/no",
    "assafelovic_gpt-researcher/evals/context_filter/judge.py:89": "real: pairwise judge, report 1 or 2 (long inputs: hard)",
    "assafelovic_gpt-researcher/evals/context_filter/judge.py:90": "real: the same judge, other order",
    "getzep_graphiti/graphiti_core/cross_encoder/openai_reranker_client.py:112": "real: relevance true/false per passage",
    "jiangnanboy_medical-diagnosis-assistant/app.py:85": "not: the model infers urgency and tests, nothing to copy",
    "jiangnanboy_medical-diagnosis-assistant/app.py:232": "not: the model writes a diagnosis, nothing to copy",
    "jiangnanboy_medical-diagnosis-assistant/app.py:349": "real: approve true/false",
    "kongfoo-ai_KFM/data/internTA2_evaluation_utils.py:142": "real: answer judge EQUIVALENT/DIFFERENT/AMBIGUOUS (raw HTTP: not rewritten)",
}


def main():
    scans = {tag: load(tag) for tag, _ in STAGES if (HERE / "out" / f"scan_{tag}.json").exists()}
    stages = [(t, n) for t, n in STAGES if t in scans]
    last = scans[stages[-1][0]]
    labels = json.loads((HERE / "labels.json").read_text())
    real = [x for x in labels if x["truth"] != "not_a_call"]
    lines = ["# Does the scanner work on real code?", "",
             f"{len(last)} public repos, cloned locally, read with `ast` only (nothing run or installed, no PRs).",
             "24 popular LLM projects, 40 random repos found by SDK code search (8 per style), 4 of our own.",
             "A broad grep finds candidate LLM calls in every style; the scanner is compared with it, and 120",
             "random grep hits were labelled by hand by reading the code around them. Test files are excluded.", "",
             "Three versions of the scanner: " + "; ".join(f"**{t}** = {n}" for t, n in stages) + ".", ""]

    lines += ["## 1. How many LLM calls the scanner sees (vs the grep)", "",
              "| style | grep hits | " + " | ".join(t for t, _ in stages) + " |",
              "|---|---:|" + "---:|" * len(stages)]
    cov = {t: coverage(scans[t]) for t, _ in stages}
    hits = cov[stages[0][0]][0]
    for style in sorted(hits, key=lambda s: -hits[s]):
        lines.append(f"| {style} | {hits[style]} | " + " | ".join(
            f"{cov[t][1][style]} ({cov[t][1][style] / hits[style]:.0%})" for t, _ in stages) + " |")
    tot = sum(hits.values())
    lines += [f"| **all** | {tot} | " + " | ".join(
        f"{sum(cov[t][1].values())} ({sum(cov[t][1].values()) / tot:.0%})" for t, _ in stages) + " |", "",
              "The grep over-counts: in the hand-labelled sample "
              f"{sum(x['truth'] == 'not_a_call' for x in labels)} of 120 hits were not LLM calls at all "
              "(URL strings, proxy routes, config, comments).", ""]
    if "reach" in scans:
        via = collections.Counter(s.get("via", "sdk") for r in last.values() for s in r["sites"] if not s["test"])
        lines += [f"Sites the final scanner reports, by how the model is reached: {dict(via)}. "
                  "A wrapper site is a call to a function like `ask(prompt)` that wraps an SDK call; each caller "
                  "is classified by what it does with the reply.", ""]

    lines += ["## 2. What real LLM calls are for (hand labels)", "",
              f"{len(real)} of the 120 sampled hits are real LLM calls.", "", "| what the call is | count | share |", "|---|---:|---:|"]
    tc = collections.Counter(x["truth"] for x in real)
    for k, v in tc.most_common():
        lines.append(f"| {k} | {v} | {v/len(real):.0%} |")
    conv = [x for x in real if x["truth"] in CONVERTIBLE or x["truth"] == "wrapper" and "one call up" in x.get("note", "")]
    lines += ["", f"Only a handful are label / yes-no / rank tasks a specialist could take over:", ""]
    for x in conv:
        found = kind_at(last, x["repo"], x["file"], x["line"])
        lines.append(f"- {x['id']} `{x['repo']}/{x['file']}:{x['line']}`: {x['truth']}"
                     f"{' - ' + x['note'] if x.get('note') else ''} (final scanner: {found or 'not found'})")
    lines.append("")

    lines += ["## 3. Scanner verdicts on the labelled real calls", "",
              "| verdict | " + " | ".join(t for t, _ in stages) + " |", "|---|" + "---:|" * len(stages)]
    vs = {t: collections.Counter(verdict(x["truth"], kind_at(scans[t], x["repo"], x["file"], x["line"])) for x in real)
          for t, _ in stages}
    for v in ["right", "false flag", "missed task", "wrong", "missed"]:
        lines.append(f"| {v} | " + " | ".join(str(vs[t][v]) for t, _ in stages) + " |")
    lines += ["", "right = found, and called convertible only when it is. false flag = a call that must be left alone "
              "(free text, a wrapper) called a label/extract task. missed = the scanner did not see the call.", ""]

    lines += ["## 4. Every call the scanner calls convertible, across all repos", ""]
    for tag, _ in stages:
        fl = flags(scans[tag])
        lines.append(f"**{tag}: {len(fl)} sites** ({dict(collections.Counter(s['kind'] for _, s in fl))})")
        lines.append("")
    fl = flags(last)
    if AUDIT:
        ok = sum(AUDIT.get(f"{n}/{s['file']}:{s['line']}", "").startswith("real") for n, s in fl)
        lines += [f"Hand audit of the final {len(fl)}: **{ok} are real decision calls**, {len(fl) - ok} are not.", ""]
    for name, s in fl:
        key = f"{name}/{s['file']}:{s['line']}"
        lines.append(f"- `{key}` {s['function']} ({s.get('via', 'sdk')}) → {s['kind']} {s['labels'] or s['fields']}"
                     + (f": {AUDIT[key]}" if key in AUDIT else ""))
    lines.append("")
    (HERE / "results.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
