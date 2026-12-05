# helpdesk_app (demo)

A small support-desk backend that sends every AI job to a frontier model. Tailorcut's job is to
move the ones that don't need one. It has one call site of each kind:

| File | Function | What it asks the LLM | Expected kind | Tailorcut should |
|---|---|---|---|---|
| `helpdesk/triage.py` | `triage_ticket` | pick a team for a ticket | label | migrate to GLiNER2.5-Decide |
| `helpdesk/spam.py` | `is_spam` | is this message spam? (Anthropic SDK) | yes_no | migrate to GLiNER2.5-Decide |
| `helpdesk/orders.py` | `extract_order_details` | pull order fields out as JSON | extract | migrate to gliner2 |
| `helpdesk/faq.py` | `rank_faqs` | return the most relevant FAQ ids | rank | migrate to Qwen3-Reranker |
| `helpdesk/faq.py` | `embed_texts` | embeddings for FAQ search | embed | migrate to Qwen3-Embedding (re-index) |
| `helpdesk/replies.py` | `draft_reply` | write a reply to the customer | generate | leave alone |

The SDK clients are created lazily in `helpdesk/llm.py`, so the tests run offline with fakes.
