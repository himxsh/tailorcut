"""Book each invoice line to an expense category."""

from invoices import llm

EXPENSE_CATEGORIES = ("software", "travel", "office_supplies", "meals", "utilities")


def categorize_expense(line_item: str) -> str:
    prompt = (
        "You are a bookkeeper. Which expense category does this invoice line belong to? "
        "Choose from: software, travel, office_supplies, meals, utilities. Answer with the category only.\n\n"
        f"Line item: {line_item}"
    )
    resp = llm.client().chat.completions.create(
        model=llm.MODEL,
        temperature=0,
        messages=[{"role": "user", "content": prompt}],
    )
    category = resp.choices[0].message.content.strip().lower().replace(" ", "_")
    if category in EXPENSE_CATEGORIES:
        return category
    return "other"
