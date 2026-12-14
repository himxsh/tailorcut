from benchapp import llm

LABELS = ["world", "sports", "business", "sci_tech"]
FALLBACK = "world"


def news_topic(article: str) -> str:
    resp = llm.client().chat.completions.create(
        model=llm.MODEL,
        temperature=0,
        messages=[{"role": "user", "content": (
            f"Classify the topic of this news article. Reply with only one of: {', '.join(LABELS)}.\n\n{article}"
        )}],
    )
    label = resp.choices[0].message.content.strip().lower()
    return label if label in LABELS else FALLBACK
