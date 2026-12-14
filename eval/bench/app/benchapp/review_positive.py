from benchapp import llm


def is_positive_review(review: str) -> bool:
    resp = llm.client().chat.completions.create(
        model=llm.MODEL,
        temperature=0,
        messages=[{"role": "user", "content": f"Is this movie review positive? Answer yes or no.\n\nReview: {review}"}],
    )
    return resp.choices[0].message.content.strip().lower().startswith("yes")
