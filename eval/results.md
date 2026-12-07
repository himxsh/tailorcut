# Tailorcut evaluation

Demo apps: helpdesk_app, invoice_app. 160 synthetic samples per call site, labelled by construction; half tune, half held-out. Every number below is on the held-out half.

## Finding and classifying call sites

11/11 call sites found and given the expected kind.

## Migration, against baselines

| Mode | Sites gated | Migrated | Gate metric, mean over gated sites | Accuracy on known answers, before → after (mean) | Credits saved on migrated calls | Attempts per site | Credits spent converting |
|---|---|---|---|---|---|---|---|
| full | 8 | 1 | 90.0% | 94.1% → 88.9% | 95.8% | 4.2 | 15,869 |
| naive | 8 | 2 | 80.1% | 94.1% → 79.5% | 92.0% | 1.0 | 0 |
| escalation_only | 8 | 3 | 91.3% | 94.1% → 89.6% | 89.2% | 4.1 | 10,053 |
| no_memory | 8 | 1 | 90.4% | 94.1% → 90.6% | 95.3% | 4.1 | 14,412 |

## Per call site

| Call site | Kind | full | naive | escalation_only | no_memory |
|---|---|---|---|---|---|
| `helpdesk/faq.py:9 embed_texts` | embed | skipped | skipped | skipped | skipped |
| `helpdesk/faq.py:15 rank_faqs` | rank | migrated 84.6% (acc 100.0%→100.0%) | migrated 84.6% (acc 100.0%→98.2%) | migrated 86.3% (acc 100.0%→100.0%) | migrated 84.7% (acc 100.0%→100.0%) |
| `helpdesk/orders.py:9 extract_order_details` | extract | rejected 91.9% (acc 96.7%→92.0%) | rejected 64.2% (acc 96.7%→63.8%) | rejected 91.6% (acc 96.7%→91.7%) | rejected 90.9% (acc 96.7%→91.3%) |
| `helpdesk/replies.py:7 draft_reply` | generate | skipped | skipped | skipped | skipped |
| `helpdesk/spam.py:7 is_spam` | yes_no | rejected 91.8% (acc 97.3%→94.5%) | migrated 93.2% (acc 97.3%→95.9%) | migrated 93.2% (acc 97.3%→95.9%) | rejected 90.4% (acc 97.3%→93.2%) |
| `helpdesk/triage.py:10 triage_ticket` | label | rejected 92.0% (acc 94.7%→89.3%) | rejected 86.7% (acc 94.7%→84.0%) | rejected 90.7% (acc 94.7%→90.7%) | rejected 86.7% (acc 94.7%→89.3%) |
| `invoices/disputes.py:7 draft_dispute` | generate | skipped | skipped | skipped | skipped |
| `invoices/expenses.py:14 categorize_expense` | label | rejected 90.5% (acc 100.0%→90.5%) | rejected 75.7% (acc 100.0%→75.7%) | rejected 91.9% (acc 100.0%→91.9%) | rejected 93.2% (acc 100.0%→93.2%) |
| `invoices/inbox.py:7 is_payment_reminder` | yes_no | rejected 91.8% (acc 100.0%→91.8%) | rejected 87.1% (acc 100.0%→87.1%) | rejected 95.3% (acc 100.0%→95.3%) | rejected 95.3% (acc 100.0%→95.3%) |
| `invoices/parse.py:8 parse_invoice` | extract | rejected 95.7% (acc 98.3%→95.4%) | rejected 79.3% (acc 98.3%→79.3%) | migrated 97.1% (acc 98.3%→96.6%) | rejected 95.1% (acc 98.3%→95.1%) |
| `invoices/risk.py:9 fraud_risk` | label | rejected 68.3% (acc 65.9%→57.3%) | rejected 47.6% (acc 65.9%→52.4%) | rejected 70.7% (acc 65.9%→54.9%) | rejected 57.3% (acc 65.9%→67.1%) |

Cells: result, raw held-out agreement with the original, and accuracy on known answers before → after.
The gate uses agreement where a disagreement counts only if the specialist also missed the known answer, and allows at most a 2-point accuracy drop (rules.yaml).
