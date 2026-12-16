"""Route each customer message to a queue, from inside an async web handler."""

from shipdesk import llm

QUEUES = {"billing", "shipping", "technical", "account"}


async def route_message(body: str) -> str:
    resp = await llm.client().chat.completions.create(
        model=llm.MODEL,
        temperature=0,
        messages=[
            {
                "role": "user",
                "content": (
                    "Classify this customer message as one of: billing, shipping, technical, account. "
                    f"Reply with only the label.\n\nMessage: {body}"
                ),
            }
        ],
    )
    label = resp.choices[0].message.content.strip().lower()
    return label if label in QUEUES else "account"
