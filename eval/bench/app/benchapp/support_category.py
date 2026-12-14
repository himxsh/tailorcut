from benchapp import llm

LABELS = ["account", "cancel", "contact", "delivery", "feedback", "invoice", "order", "payment", "refund", "shipping", "subscription"]
FALLBACK = "contact"


def support_category(message: str) -> str:
    resp = llm.client().chat.completions.create(
        model=llm.MODEL,
        temperature=0,
        messages=[{"role": "user", "content": (
            f"Classify this customer support message by topic. Reply with only one of: {', '.join(LABELS)}.\n\n{message}"
        )}],
    )
    label = resp.choices[0].message.content.strip().lower()
    return label if label in LABELS else FALLBACK
