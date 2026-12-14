from benchapp import llm


def is_email_spam(email: str) -> bool:
    resp = llm.client().chat.completions.create(
        model=llm.MODEL,
        temperature=0,
        messages=[{"role": "user", "content": f"Is this email spam? Answer yes or no.\n\nEmail: {email}"}],
    )
    return resp.choices[0].message.content.strip().lower().startswith("yes")
