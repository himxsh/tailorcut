from benchapp import llm

LABELS = ["abbreviation", "description", "entity", "human", "location", "numeric"]
FALLBACK = "description"


def question_type(question: str) -> str:
    resp = llm.client().chat.completions.create(
        model=llm.MODEL,
        temperature=0,
        messages=[{"role": "user", "content": (
            f"What type of answer does this question ask for? abbreviation: an abbreviation or its expansion; description: a definition, reason or manner; entity: a thing (animal, product, event, ...); human: a person or group; location: a place; numeric: a number, date or amount. Reply with only one of: {', '.join(LABELS)}.\n\n{question}"
        )}],
    )
    label = resp.choices[0].message.content.strip().lower()
    return label if label in LABELS else FALLBACK
