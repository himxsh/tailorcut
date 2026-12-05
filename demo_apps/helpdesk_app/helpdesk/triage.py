"""Route each incoming ticket to a team."""

from helpdesk import llm

CATEGORIES = {"billing", "bug", "feature_request", "account"}
FALLBACK = "account"


def triage_ticket(body: str) -> str:
    resp = llm.openai_client().chat.completions.create(
        model=llm.MODEL,
        temperature=0,
        messages=[
            {"role": "system", "content": "You are a support triage assistant."},
            {
                "role": "user",
                "content": (
                    "Classify this support ticket as one of: billing, bug, feature_request, account. "
                    f"Reply with only the label.\n\nTicket: {body}"
                ),
            },
        ],
    )
    label = resp.choices[0].message.content.strip().lower()
    if label not in CATEGORIES:
        return FALLBACK
    return label
