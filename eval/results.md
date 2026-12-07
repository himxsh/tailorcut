# Tailorcut evaluation

Demo apps: helpdesk_app, invoice_app. 160 synthetic samples per call site, labelled by construction; half tune, half held-out. Every number below is on the held-out half.

## Finding and classifying call sites

11/11 call sites found and given the expected kind.

## Migration, against baselines

| Mode | Sites gated | Migrated | Gate metric, mean over gated sites | Accuracy on known answers, before → after (mean) | Credits saved on migrated calls | Attempts per site | Credits spent converting |
|---|---|---|---|---|---|---|---|
| full | 8 | 1 | 90.6% | 94.1% → 89.1% | 95.9% | 4.0 | 9,688 |
| glm_first | 8 | 2 | 87.7% | 94.1% → 86.6% | 88.4% | 4.2 | 13,764 |
| naive | 8 | 2 | 80.1% | 94.1% → 79.5% | 92.0% | 1.0 | 0 |
| no_memory | 8 | 2 | 88.8% | 94.1% → 88.1% | 89.1% | 4.2 | 10,839 |

## Per call site

| Call site | Kind | full | glm_first | naive | no_memory |
|---|---|---|---|---|---|
| `helpdesk/faq.py:9 embed_texts` | embed | skipped | skipped | skipped | skipped |
| `helpdesk/faq.py:15 rank_faqs` | rank | migrated 85.7% (acc 100.0%→100.0%) | migrated 84.6% (acc 100.0%→100.0%) | migrated 84.6% (acc 100.0%→98.2%) | migrated 86.3% (acc 100.0%→100.0%) |
| `helpdesk/orders.py:9 extract_order_details` | extract | rejected 91.6% (acc 96.7%→92.8%) | rejected 75.7% (acc 96.7%→75.4%) | rejected 64.2% (acc 96.7%→63.8%) | rejected 91.9% (acc 96.7%→92.0%) |
| `helpdesk/replies.py:7 draft_reply` | generate | skipped | skipped | skipped | skipped |
| `helpdesk/spam.py:7 is_spam` | yes_no | rejected 91.8% (acc 97.3%→94.5%) | migrated 93.2% (acc 97.3%→95.9%) | migrated 93.2% (acc 97.3%→95.9%) | migrated 95.9% (acc 97.3%→98.6%) |
| `helpdesk/triage.py:10 triage_ticket` | label | rejected 92.0% (acc 94.7%→92.0%) | rejected 86.7% (acc 94.7%→84.0%) | rejected 86.7% (acc 94.7%→84.0%) | rejected 86.7% (acc 94.7%→89.3%) |
| `invoices/disputes.py:7 draft_dispute` | generate | skipped | skipped | skipped | skipped |
| `invoices/expenses.py:14 categorize_expense` | label | rejected 90.5% (acc 100.0%→90.5%) | rejected 93.2% (acc 100.0%→93.2%) | rejected 75.7% (acc 100.0%→75.7%) | rejected 90.5% (acc 100.0%→90.5%) |
| `invoices/inbox.py:7 is_payment_reminder` | yes_no | rejected 91.8% (acc 100.0%→91.8%) | rejected 95.3% (acc 100.0%→95.3%) | rejected 87.1% (acc 100.0%→87.1%) | rejected 88.2% (acc 100.0%→88.2%) |
| `invoices/parse.py:8 parse_invoice` | extract | rejected 96.0% (acc 98.3%→96.0%) | rejected 96.3% (acc 98.3%→96.3%) | rejected 79.3% (acc 98.3%→79.3%) | rejected 94.5% (acc 98.3%→94.5%) |
| `invoices/risk.py:9 fraud_risk` | label | rejected 70.7% (acc 65.9%→54.9%) | rejected 67.1% (acc 65.9%→52.4%) | rejected 47.6% (acc 65.9%→52.4%) | rejected 63.4% (acc 65.9%→51.2%) |

Cells: result, raw held-out agreement with the original, and accuracy on known answers before → after.
The gate uses agreement where a disagreement counts only if the specialist also missed the known answer, and allows at most a 2-point accuracy drop (rules.yaml).
