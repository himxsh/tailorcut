import json

from benchapp import llm


def extract_contact(message: str) -> dict:
    resp = llm.client().chat.completions.create(
        model=llm.MODEL,
        temperature=0,
        response_format={"type": "json_object"},
        messages=[{"role": "user", "content": (
            "Extract the person's first_name, last_name, email and phone_number from this message as a JSON "
            f"object, exactly as written. Use null for anything not in the message.\n\n{message}"
        )}],
    )
    data = json.loads(resp.choices[0].message.content)
    return {key: data.get(key) for key in ("first_name", "last_name", "email", "phone_number")}
