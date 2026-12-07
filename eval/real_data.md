# Tailorcut on real labelled data

One call site, `helpdesk/spam.py::is_spam`, run on 160 real SMS messages instead of synthetic samples.

## Dataset
- Name: SMS Spam Collection, Hugging Face `ucirvine/sms_spam` (config `plain_text`, split `train`, 5,574 messages, 13% spam).
- URL: https://huggingface.co/datasets/ucirvine/sms_spam (UCI ML Repository, Almeida and Hidalgo). Licence: CC BY 4.0 per the dataset card (not re-verified offline).
- Downloaded with `samples.fetch_hf_rows` (datasets-server API), first 2,000 rows only (280 spam). Raw rows: `eval/data/sms_spam/raw_rows_0_2000.json`; the 160 built samples: `eval/data/sms_spam/samples_160.json`. Treated as untrusted data: only read as JSON.

## How the samples were built
Deduplicated by text, then 80 spam and 80 ham drawn with `random.Random(1234)`, shuffled, gold = `label == 1` (bool, as `is_spam` returns). Written to `tailorcut-targets/helpdesk_app_dataset/.tailorcut/samples/helpdesk_spam__is_spam.jsonl` (a copy of demo_apps/helpdesk_app; demo_apps untouched). Source tagged `provided`. The pipeline split them 65 tune / 95 held-out. Command: `python -m tailorcut.cli run <copy> --site is_spam --samples 160` (conversion memory pointed at a scratch file so the shared memory was not touched).

Only the spam site was run. No second site: `triage_ticket` (billing / bug / feature_request / account) has no public dataset whose labels map cleanly (customer-support-ticket sets use queue names, GitHub-issue sets lack billing/account), and `categorize_expense` is already marked as having none in `eval/datasets.yaml`. I did not force a bad mapping.

## Result vs synthetic samples (held-out half)

| | Synthetic (eval/out/helpdesk_app-full.json) | Real SMS (this run) |
|---|---|---|
| held-out n | 73 | 95 |
| Before-model accuracy on gold | 97.3% | 95.8% |
| Raw agreement before vs after | 91.8% | 84.2% |
| Gate agreement (forgiving where specialist matched gold) | 94.5% | 87.4% |
| Accuracy after (GLiNER2.5-Decide) | 94.5% | 86.3% |
| Credits/call before to after | ~12.5 to ~2.2 (tune half) | 11.9 to 2.2 (81% less) |
| Outcome | rejected (just under the 95% gate) | rejected (clearly) |
| Credits spent converting (convert + escalate) | 3,867 (run total 11,017 incl. verification) | 1,250 (run total 4,611, about $0.05) |

Attempts: 5 on both (2 first-try, 3 escalation); tune-half agreement on real data ranged 82% to 89%.

## Notes
- Synthetic samples made the swap look closer to passing than it is: the gate missed by 0.5 points there, by 7.6 points on real messages. The conclusion (rejected) agrees, so the gate protected the code either way; the real-data gap is simply larger and more informative.
- The before model (DeepSeek V4.1 Flash) scored 95.8% on real labels, so "before" is not the problem; the 2.2 credits/call specialist loses about 9.5 points of accuracy. Failures are dataset quirks: premium-rate/prize quiz texts ("2 answer txt ur ANSWER to 83600"), short flirty or odd ham messages, WAP/service texts. The escalation agent's own lesson says the same.
- Caveats: one dataset, one seed, held-out n=95 (about 3 points of noise); SMS Spam labels are old UK-style SMS spam, so "spam" is narrower than the LLM prompt's meaning.
- Nothing migrated, so there is no PR bundle or regression test for this site.
