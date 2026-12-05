"""Find the FAQ entries that answer a ticket."""

import json

from helpdesk import llm


def embed_texts(texts: list[str]) -> list[list[float]]:
    resp = llm.openai_client().embeddings.create(model="text-embedding-3-small", input=texts)
    return [item.embedding for item in resp.data]


def rank_faqs(question: str, faqs: dict[str, str], k: int = 3) -> list[str]:
    listing = "\n".join(f"[{faq_id}] {text}" for faq_id, text in faqs.items())
    resp = llm.openai_client().chat.completions.create(
        model=llm.MODEL,
        messages=[
            {
                "role": "user",
                "content": (
                    f"Rank these FAQ entries by how well they answer the question and return the {k} most relevant "
                    f"ids as a JSON list.\n\nQuestion: {question}\n\nFAQ:\n{listing}"
                ),
            }
        ],
    )
    ids = json.loads(resp.choices[0].message.content)
    return [faq_id for faq_id in ids if faq_id in faqs][:k]
