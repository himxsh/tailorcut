"""Draft a first reply for the agent to edit."""

from helpdesk import llm


def draft_reply(body: str, customer_name: str) -> str:
    resp = llm.openai_client().chat.completions.create(
        model=llm.MODEL,
        messages=[
            {"role": "system", "content": "You write warm, concise support replies."},
            {
                "role": "user",
                "content": f"Write a reply to {customer_name} about this ticket. Sign off as the Support Team.\n\n{body}",
            },
        ],
    )
    return resp.choices[0].message.content
