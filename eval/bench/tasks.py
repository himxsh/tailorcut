"""Benchmark tasks: one public labelled dataset per function in eval/bench/app/benchapp.

Each task says where its rows come from (Hugging Face datasets-server), how a row becomes the
function's arguments and the known right answer (`gold`), and how rows are grouped into classes
so every chunk of samples is balanced.
"""

from __future__ import annotations

import ast
import json
import random


def clip(text: str, limit: int = 2000) -> str:
    """Long emails and reviews are cut at a word boundary: apps rarely send unbounded text."""
    text = str(text).strip()
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0]


def _invoice(row: dict):
    try:
        parsed = json.loads(row["parsed_data"])
        data = ast.literal_eval(parsed["json"]) if isinstance(parsed["json"], str) else parsed["json"]
        words = ast.literal_eval(json.loads(row["raw_data"])["ocr_words"])
    except (ValueError, SyntaxError, KeyError, TypeError, json.JSONDecodeError):
        return None
    header, summary = data.get("header") or {}, data.get("summary") or {}
    if not header.get("invoice_no"):
        return None
    gold = {"invoice_number": header.get("invoice_no"), "invoice_date": header.get("invoice_date"),
            "seller_tax_id": header.get("seller_tax_id"), "iban": header.get("iban"),
            "total": summary.get("total_gross_worth")}
    return {"ocr_text": "\n".join(str(w) for w in words)}, gold


PII_FIELDS = {"FIRSTNAME": "first_name", "LASTNAME": "last_name", "EMAIL": "email", "PHONENUMBER": "phone_number"}


def _contact(row: dict):
    try:
        spans = row["privacy_mask"]
        spans = ast.literal_eval(spans) if isinstance(spans, str) else spans
    except (ValueError, SyntaxError):
        return None
    gold = {v: None for v in PII_FIELDS.values()}
    counts: dict[str, int] = {}
    for s in spans:
        if s["label"] in PII_FIELDS:
            counts[s["label"]] = counts.get(s["label"], 0) + 1
            gold[PII_FIELDS[s["label"]]] = s["value"]
    if any(c > 1 for c in counts.values()) or len(counts) < 2:
        return None  # ambiguous (two emails) or too little to extract
    return {"message": row["source_text"]}, gold


def _rank(row: dict, rng: random.Random, n_neg: int = 9):
    pos = [p for p in (row.get("positive") or []) if p]
    neg = [n for n in (row.get("negative") or []) if n and n not in pos]
    if not pos or len(neg) < 4:
        return None
    chosen = [(True, rng.choice(pos))] + [(False, n) for n in rng.sample(neg, min(n_neg, len(neg)))]
    rng.shuffle(chosen)
    candidates, gold = {}, None
    for i, (is_pos, text) in enumerate(chosen, 1):
        cid = f"c{i}"
        candidates[cid] = clip(text, 400)
        if is_pos:
            gold = cid
    return {"query": clip(row["query"], 600), "candidates": candidates}, gold


TASKS: dict[str, dict] = {
    # ---------------------------------------------------------------- yes / no
    "sms_spam": {"kind": "yes_no", "module": "benchapp/sms_spam.py", "function": "is_sms_spam",
                 "dataset": "ucirvine/sms_spam", "config": "plain_text", "split": "train",
                 "row": lambda r: ({"message": clip(r["sms"])}, r["label"] == 1),
                 "class_col": "label", "class_values": {True: 1, False: 0}},
    "email_spam": {"kind": "yes_no", "module": "benchapp/email_spam.py", "function": "is_email_spam",
                   "dataset": "SetFit/enron_spam", "config": "default", "split": "train",
                   "row": lambda r: ({"email": clip(f"Subject: {r['subject']}\n\n{r['message']}")}, r["label"] == 1),
                   "class_col": "label", "class_values": {True: 1, False: 0}},
    "toxic": {"kind": "yes_no", "module": "benchapp/toxic.py", "function": "is_toxic",
              "dataset": "SetFit/toxic_conversations_50k", "config": "default", "split": "train",
              "row": lambda r: ({"comment": clip(r["text"])}, r["label"] == 1),
              "class_col": "label", "class_values": {True: 1, False: 0}},
    "review_positive": {"kind": "yes_no", "module": "benchapp/review_positive.py", "function": "is_positive_review",
                        "dataset": "stanfordnlp/imdb", "config": "plain_text", "split": "train",
                        "row": lambda r: ({"review": clip(r["text"])}, r["label"] == 1),
                        "class_col": "label", "class_values": {True: 1, False: 0}},
    "offensive_tweet": {"kind": "yes_no", "module": "benchapp/offensive_tweet.py", "function": "is_offensive",
                        "dataset": "cardiffnlp/tweet_eval", "config": "offensive", "split": "train",
                        "row": lambda r: ({"tweet": clip(r["text"])}, r["label"] == 1),
                        "class_col": "label", "class_values": {True: 1, False: 0}},
    # ---------------------------------------------------------------- labels
    "news_topic": {"kind": "label", "module": "benchapp/news_topic.py", "function": "news_topic",
                   "dataset": "fancyzhx/ag_news", "config": "default", "split": "train",
                   "row": lambda r: ({"article": clip(r["text"])}, ["world", "sports", "business", "sci_tech"][r["label"]]),
                   "class_col": "label", "class_values": {n: i for i, n in enumerate(["world", "sports", "business", "sci_tech"])}},
    "emotion": {"kind": "label", "module": "benchapp/emotion.py", "function": "detect_emotion",
                "dataset": "dair-ai/emotion", "config": "split", "split": "train",
                "row": lambda r: ({"text": clip(r["text"])},
                                  ["sadness", "joy", "love", "anger", "fear", "surprise"][r["label"]]),
                "class_col": "label",
                "class_values": {n: i for i, n in enumerate(["sadness", "joy", "love", "anger", "fear", "surprise"])}},
    "question_type": {"kind": "label", "module": "benchapp/question_type.py", "function": "question_type",
                      "dataset": "SetFit/TREC-QC", "config": "default", "split": "train",
                      "row": lambda r: ({"question": clip(r["text"])},
                                        {"ABBR": "abbreviation", "DESC": "description", "ENTY": "entity",
                                         "HUM": "human", "LOC": "location", "NUM": "numeric"}[r["label_coarse_original"]]),
                      "class_col": "label_coarse_original",
                      "class_values": {"abbreviation": "ABBR", "description": "DESC", "entity": "ENTY",
                                       "human": "HUM", "location": "LOC", "numeric": "NUM"}},
    "fin_sentiment": {"kind": "label", "module": "benchapp/fin_sentiment.py", "function": "market_sentiment",
                      "dataset": "zeroshot/twitter-financial-news-sentiment", "config": "default", "split": "train",
                      "row": lambda r: ({"tweet": clip(r["text"])}, ["bearish", "bullish", "neutral"][r["label"]]),
                      "class_col": "label", "class_values": {"bearish": 0, "bullish": 1, "neutral": 2}},
    "support_category": {"kind": "label", "module": "benchapp/support_category.py", "function": "support_category",
                         "dataset": "bitext/Bitext-customer-support-llm-chatbot-training-dataset", "config": "default",
                         "split": "train",
                         "row": lambda r: ({"message": clip(r["instruction"])}, r["category"].lower()),
                         "class_col": "category",
                         "class_values": {c.lower(): c for c in ["ACCOUNT", "CANCEL", "CONTACT", "DELIVERY", "FEEDBACK",
                                                                 "INVOICE", "ORDER", "PAYMENT", "REFUND", "SHIPPING",
                                                                 "SUBSCRIPTION"]}},
    "ticket_queue": {"kind": "label", "module": "benchapp/ticket_queue.py", "function": "route_ticket",
                     "dataset": "Tobi-Bueck/customer-support-tickets", "config": "default", "split": "train",
                     "row": lambda r: ({"subject": clip(r.get("subject") or "", 300), "body": clip(r["body"])},
                                       r["queue"].lower().replace(" and ", "_and_").replace(" ", "_").replace("-", "_")),
                     "class_col": "queue", "extra_where": "\"language\"='en'",
                     "class_values": {q.lower().replace(" and ", "_and_").replace(" ", "_").replace("-", "_"): q for q in
                                      ["Technical Support", "Customer Service", "Billing and Payments",
                                       "Product Support", "IT Support", "Returns and Exchanges", "Sales and Pre-Sales",
                                       "Human Resources", "Service Outages and Maintenance", "General Inquiry"]}},
    "banking_intent": {"kind": "label", "module": "benchapp/banking_intent.py", "function": "banking_intent",
                       "dataset": "PolyAI/banking77", "config": "default", "split": "train",
                       "row": None,  # filled in below from the dataset's label names
                       "class_col": "label", "class_values": None},
    # ---------------------------------------------------------------- extraction
    "invoice_fields": {"kind": "extract", "module": "benchapp/invoice_fields.py", "function": "read_invoice",
                       "dataset": "mychen76/invoices-and-receipts_ocr_v1", "config": "default", "split": "train",
                       "row": _invoice, "pool": 1400},
    "contact_fields": {"kind": "extract", "module": "benchapp/contact_fields.py", "function": "extract_contact",
                       "dataset": "ai4privacy/pii-masking-200k", "config": "default", "split": "train",
                       "where": "\"language\"='en'", "row": _contact},
    # ---------------------------------------------------------------- ranking
    "askubuntu_dups": {"kind": "rank", "module": "benchapp/askubuntu_dups.py", "function": "find_duplicate_questions",
                       "dataset": "mteb/askubuntudupquestions-reranking", "config": "default", "split": "test",
                       "rank": True},
    "stackoverflow_dups": {"kind": "rank", "module": "benchapp/stackoverflow_dups.py",
                           "function": "find_similar_questions",
                           "dataset": "mteb/stackoverflowdupquestions-reranking", "config": "default", "split": "test",
                           "rank": True},
    "scidocs_related": {"kind": "rank", "module": "benchapp/scidocs_related.py", "function": "related_papers",
                        "dataset": "mteb/scidocs-reranking", "config": "default", "split": "test", "rank": True},
}

BANKING_NAMES: list[str] = []  # set by fetch.py from the dataset's ClassLabel names


def banking_setup(names: list[str]) -> None:
    clean = [n.lower().rstrip("?") for n in names]
    BANKING_NAMES[:] = clean
    TASKS["banking_intent"]["row"] = lambda r: ({"query": clip(r["text"])}, clean[r["label"]])
    TASKS["banking_intent"]["class_values"] = {n: i for i, n in enumerate(clean)}
