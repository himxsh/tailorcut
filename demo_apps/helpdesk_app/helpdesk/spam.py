"""Drop spam before it reaches an agent."""

from helpdesk import llm


def is_spam(message: str) -> bool:
    resp = llm.openai_client().chat.completions.create(
        model=llm.MODEL,
        max_tokens=50,
        messages=[
            {
                "role": "user",
                "content": f"Is this message spam? Answer yes or no.\n\nMessage: {message}",
            }
        ],
    )
    answer = resp.choices[0].message.content.strip().lower()
    return answer.startswith("yes")
