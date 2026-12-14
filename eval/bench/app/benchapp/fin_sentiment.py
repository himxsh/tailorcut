from benchapp import llm

LABELS = ["bearish", "bullish", "neutral"]
FALLBACK = "neutral"


def market_sentiment(tweet: str) -> str:
    resp = llm.client().chat.completions.create(
        model=llm.MODEL,
        temperature=0,
        messages=[{"role": "user", "content": (
            f"Classify the market sentiment of this financial news tweet. Reply with only one of: {', '.join(LABELS)}.\n\n{tweet}"
        )}],
    )
    label = resp.choices[0].message.content.strip().lower()
    return label if label in LABELS else FALLBACK
