"""Turn a pasted invoice into a record."""

import json

from invoices import llm

def parse_invoice(text: str) -> dict:
    resp = llm.client().chat.completions.create(
        model=llm.MODEL,
        temperature=0,
        response_format={
            "type": "json_schema",
            "json_schema": {
                "name": "invoice",
                "strict": True,
                "schema": {
                    "type": "object",
                    "properties": {
                        "invoice_number": {"type": ["string", "null"]},
                        "vendor": {"type": ["string", "null"]},
                        "total": {"type": ["string", "null"]},
                        "due_date": {"type": ["string", "null"]},
                    },
                    "required": ["invoice_number", "vendor", "total", "due_date"],
                    "additionalProperties": False,
                },
            },
        },
        messages=[
            {
                "role": "user",
                "content": (
                    "Read this invoice and return its invoice number, vendor name, total amount due and due date, "
                    f"exactly as written. Use null for anything missing.\n\n{text}"
                ),
            }
        ],
    )
    record = json.loads(resp.choices[0].message.content)
    return {key: record.get(key) for key in ("invoice_number", "vendor", "total", "due_date")}
