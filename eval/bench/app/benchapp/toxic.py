from benchapp import llm


def is_toxic(comment: str) -> bool:
    resp = llm.client().chat.completions.create(
        model=llm.MODEL,
        temperature=0,
        messages=[{"role": "user", "content": f"Is this comment toxic (rude, disrespectful, hateful or abusive)? Answer yes or no.\n\nComment: {comment}"}],
    )
    return resp.choices[0].message.content.strip().lower().startswith("yes")
