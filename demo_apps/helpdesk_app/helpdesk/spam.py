"""Drop spam before it reaches an agent."""

from helpdesk import llm


def is_spam(message: str) -> bool:
    resp = llm.anthropic_client().messages.create(
        model=llm.CLAUDE_MODEL,
        max_tokens=5,
        messages=[
            {
                "role": "user",
                "content": f"Is this message spam? Answer yes or no.\n\nMessage: {message}",
            }
        ],
    )
    answer = resp.content[0].text.strip().lower()
    return answer.startswith("yes")
