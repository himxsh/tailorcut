"""Sort the accounts-payable inbox."""

from invoices import llm


def is_payment_reminder(email: str) -> bool:
    resp = llm.client().chat.completions.create(
        model=llm.MODEL,
        temperature=0,
        messages=[
            {"role": "system", "content": "You triage an accounts-payable inbox."},
            {
                "role": "user",
                "content": (
                    "Is this email a reminder or demand about a payment that is overdue? "
                    f"Answer true or false.\n\nEmail:\n{email}"
                ),
            },
        ],
    )
    verdict = resp.choices[0].message.content.strip().lower()
    return verdict == "true"
