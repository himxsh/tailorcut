"""Pull order details out of a ticket so agents don't have to."""

import json

from helpdesk import llm


def extract_order_details(body: str) -> dict:
    resp = llm.openai_client().chat.completions.create(
        model=llm.MODEL,
        response_format={"type": "json_object"},
        messages=[
            {
                "role": "user",
                "content": (
                    "Extract order_id, product, order_date and amount from this ticket as a JSON object. "
                    f"Use null for anything missing.\n\n{body}"
                ),
            }
        ],
    )
    data = json.loads(resp.choices[0].message.content)
    return {
        "order_id": data.get("order_id"),
        "product": data.get("product"),
        "order_date": data["order_date"],
        "amount": data.get("amount"),
    }
