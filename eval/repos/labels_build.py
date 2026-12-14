"""Write eval/repos/labels.json: the hand labels for the 120 sampled grep hits.

Each hit was labelled by reading the function around it (contexts dumped by scan_repos.py).
truth is what the call really is:
  wrapper          generic helper; the prompt and task come from its callers
  generate         free text, code, JSON the model writes, images, vision captions
  agent_tool_call  the model picks tools / drives a loop
  label, yes_no, rank, numeric_score, embed   task kinds
  not_a_call       grep false positive: URL strings, config, proxies, comments, cache pings
"""
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
GROUPS = {
    "not_a_call": "53 55 57 58 60 65 66 67 68 69 75 82 88 94 97 99",
    "wrapper": "0 4 5 6 7 12 13 15 17 20 22 23 24 29 30 32 33 36 39 40 41 43 44 45 46 47 48 49 50 51 56 59 "
               "80 85 86 87 89 91 92 93 95 96 98 104 106 107 108 109 111 112 113 114",
    "agent_tool_call": "31 71 74 81 83 110",
    "generate": "1 2 3 16 8 9 10 11 18 19 26 27 28 34 35 37 42 52 54 61 64 70 72 73 78 79 84 90 100 101 102 103 105",
    "numeric_score": "14 21",
    "label": "25 63",
    "yes_no": "62 76 77",
    "rank": "38",
    "embed": "115 116 117 118 119",
}
NOTES = {
    "S006": "wrapper; its caller grades answers A/B/C: a label task one call up",
    "S016": "writes a forum post; the startswith('内容：') check only strips a prefix (first labelled label by mistake)",
    "S025": "tool selection: a label whose options are built at run time",
    "S038": "graphiti reranker: one yes/no relevance call per passage, used to rank",
    "S053": "Assistants API thread message, not a completion",
    "S062": "LLM-as-judge: is the answer correct",
    "S063": "pairwise judge (Answer 1 or 2), written to a batch file",
    "S065": "same call as S064 (two grep hits)",
    "S076": "corrective-RAG document grader: relevant yes/no (LangChain)",
    "S077": "LLM-as-judge: do two results match",
    "S099": "cache-warming ping with max_tokens=1",
    "S028": "translation", "S042": "writes descriptions", "S054": "writes descriptions",
}

truth = {f"S{int(i):03d}": kind for kind, ids in GROUPS.items() for i in ids.split()}
sample = json.loads((HERE / "out" / "label_sample.json").read_text())
assert len(truth) == len(sample) == 120 and set(truth) == {s["id"] for s in sample}
rows = [{**s, "truth": truth[s["id"]], **({"note": NOTES[s["id"]]} if s["id"] in NOTES else {})} for s in sample]
(HERE / "labels.json").write_text(json.dumps(rows, indent=1, ensure_ascii=False) + "\n")
print(f"wrote {len(rows)} labels")
