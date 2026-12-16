"""A thin wrapper around the chat call, and a caller that maps its letter reply."""

from grader import llm

TEMPLATE = (
    "Is this product review positive or negative? Reply A (positive) or B (negative), one letter only.\n\n"
    "Review: {review}"
)


def ask(prompt: str) -> str:
    resp = llm.openai_client().chat.completions.create(
        model=llm.MODEL,
        temperature=0,
        messages=[{"role": "user", "content": prompt}],
    )
    return resp.choices[0].message.content.strip()


def review_sentiment(review: str) -> str:
    reply = ask(TEMPLATE.format(review=review))
    return {"A": "positive", "B": "negative"}.get(reply[:1].upper(), "negative")
