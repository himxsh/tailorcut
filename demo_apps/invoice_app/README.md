# invoice_app (demo)

An accounts-payable backend: the second demo app. Every AI job goes to DeepSeek V4.1 Flash
through SIE's OpenAI-compatible endpoint.

| File | Function | What it asks the LLM | Expected kind | Tailorcut should |
|---|---|---|---|---|
| `invoices/expenses.py` | `categorize_expense` | book a line item to a category | label | migrate to GLiNER2.5-Decide |
| `invoices/inbox.py` | `is_payment_reminder` | is this an overdue-payment reminder? (true/false) | yes_no | migrate to GLiNER2.5-Decide |
| `invoices/parse.py` | `parse_invoice` | fields of an invoice, with a JSON schema | extract | migrate to gliner2 |
| `invoices/risk.py` | `fraud_risk` | rate fraud risk low/medium/high from two texts | label | try; a judgement call over two texts may fail the gate |
| `invoices/disputes.py` | `draft_dispute` | write a dispute email | generate | leave alone |

`fraud_risk` is here on purpose: it weighs an invoice against a vendor's history, which is
harder for a small classifier. If the gate fails, Tailorcut must leave it alone and say why.
