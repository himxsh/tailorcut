import json
import re

from benchapp import llm


def find_similar_questions(query: str, candidates: dict[str, str], k: int = 5) -> list[str]:
    listing = "\n".join(f"[{cid}] {text}" for cid, text in candidates.items())
    resp = llm.client().chat.completions.create(
        model=llm.MODEL,
        temperature=0,
        max_tokens=4000,  # a reasoning model: room to think and still answer
        messages=[{"role": "user", "content": (
            f"Rank these StackOverflow questions by how likely each is a duplicate of the query question. Return the ids of the {k} most relevant, best first, as a JSON list of strings and nothing else."
            f"\n\nQuery: {query}\n\nCandidates:\n{listing}"
        )}],
    )
    reply = resp.choices[0].message.content
    match = re.search(r"\[.*\]", reply, re.DOTALL)  # the model sometimes wraps the list in prose or a code fence
    ids = json.loads(match.group(0) if match else reply)
    return [cid for cid in ids if cid in candidates][:k]
