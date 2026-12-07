"""Draft an email disputing an invoice."""

from invoices import llm


def draft_dispute(invoice_text: str, problem: str) -> str:
    resp = llm.client().chat.completions.create(
        model=llm.MODEL,
        messages=[
            {"role": "system", "content": "You write firm but polite emails for an accounts-payable team."},
            {"role": "user", "content": f"Write an email to the vendor disputing this invoice because {problem}.\n\n{invoice_text}"},
        ],
    )
    return resp.choices[0].message.content
