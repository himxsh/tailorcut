from benchapp import llm


def is_offensive(tweet: str) -> bool:
    resp = llm.client().chat.completions.create(
        model=llm.MODEL,
        temperature=0,
        messages=[{"role": "user", "content": f"Is this tweet offensive? Answer yes or no.\n\nTweet: {tweet}"}],
    )
    return resp.choices[0].message.content.strip().lower().startswith("yes")
