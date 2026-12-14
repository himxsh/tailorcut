from benchapp import llm

QUEUES = ["technical_support", "customer_service", "billing_and_payments", "product_support", "it_support",
          "returns_and_exchanges", "sales_and_pre_sales", "human_resources", "service_outages_and_maintenance",
          "general_inquiry"]


def route_ticket(subject: str, body: str) -> str:
    resp = llm.client().chat.completions.create(
        model=llm.MODEL,
        temperature=0,
        messages=[
            {"role": "system", "content": "You route support tickets to the right queue."},
            {"role": "user", "content": (
                f"Which queue should handle this ticket? Reply with only one of: {', '.join(QUEUES)}.\n\n"
                f"Subject: {subject}\n\n{body}"
            )},
        ],
    )
    queue = resp.choices[0].message.content.strip().lower()
    if queue not in QUEUES:
        return "general_inquiry"
    return queue
