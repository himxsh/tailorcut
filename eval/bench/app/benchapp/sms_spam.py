from benchapp import llm


def is_sms_spam(message: str) -> bool:
    resp = llm.client().chat.completions.create(
        model=llm.MODEL,
        temperature=0,
        messages=[{"role": "user", "content": f"Is this SMS message spam? Answer yes or no.\n\nMessage: {message}"}],
    )
    return resp.choices[0].message.content.strip().lower().startswith("yes")
