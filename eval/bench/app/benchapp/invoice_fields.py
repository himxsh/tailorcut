import json

from benchapp import llm


def read_invoice(ocr_text: str) -> dict:
    resp = llm.client().chat.completions.create(
        model=llm.MODEL,
        temperature=0,
        response_format={"type": "json_object"},
        messages=[{"role": "user", "content": (
            "This is the OCR text of an invoice. Return a JSON object with invoice_number, invoice_date, "
            "seller_tax_id, iban and total (the total gross amount), each exactly as written. "
            f"Use null for anything missing.\n\n{ocr_text}"
        )}],
    )
    data = json.loads(resp.choices[0].message.content)
    return {
        "invoice_number": data.get("invoice_number"),
        "invoice_date": data.get("invoice_date"),
        "seller_tax_id": data.get("seller_tax_id"),
        "iban": data.get("iban"),
        "total": data.get("total"),
    }
