"""Flag invoices that need a second look before they are paid."""

from invoices import llm

RISK_LEVELS = ["low", "medium", "high"]


def fraud_risk(invoice_text: str, vendor_history: str) -> str:
    resp = llm.client().chat.completions.create(
        model=llm.MODEL,
        temperature=0,
        messages=[
            {
                "role": "user",
                "content": (
                    "You review invoices for payment fraud. Weigh the invoice against what we know about the vendor "
                    "(new bank details, unusual amounts, urgency, mismatched names) and rate the fraud risk as "
                    "one of: low, medium, high. Reply with the rating only.\n\n"
                    f"Vendor history:\n{vendor_history}\n\nInvoice:\n{invoice_text}"
                ),
            }
        ],
    )
    risk = resp.choices[0].message.content.strip().lower()
    if risk not in RISK_LEVELS:
        return "high"
    return risk
