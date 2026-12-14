from benchapp import llm

LABELS = ["sadness", "joy", "love", "anger", "fear", "surprise"]
FALLBACK = "joy"


def detect_emotion(text: str) -> str:
    resp = llm.client().chat.completions.create(
        model=llm.MODEL,
        temperature=0,
        messages=[{"role": "user", "content": (
            f"Which emotion does this text express? Reply with only one of: {', '.join(LABELS)}.\n\n{text}"
        )}],
    )
    label = resp.choices[0].message.content.strip().lower()
    return label if label in LABELS else FALLBACK
