# Tailorcut

**Moves your app's big-model LLM calls onto small specialist models, and ships only the swaps it can prove.**

Most LLM calls in production aren't open-ended reasoning. They pick a label, answer yes or no, pull out fields or rank a list, and they pay big-model prices to do it. Tailorcut finds those calls, rewrites each one to run on a small model served by [SIE](https://superlinked.com/docs), and opens one pull request per call site with:

- **Evidence:** agreement with the original model on held-out inputs, accuracy on known answers, and cost before and after.
- **A regression test** that replays the recorded inputs and fails if the swap drifts.

If a swap can't clear the gate, the code is left alone and the report says why.

## Example

`rank_faqs()` asked a chat model to rank FAQ entries. Tailorcut replaced only the call expression:

```diff
- resp = llm.openai_client().chat.completions.create(model=llm.MODEL, messages=[...])
+ resp = sie_client.rank(question, faqs, k=k,
+     instruction="An FAQ entry is relevant if it directly answers or addresses the user's question.",
+     model="Qwen/Qwen3-Reranker-4B")
  ids = json.loads(resp.choices[0].message.content)   # unchanged: same reply shape
```

| | Before | After |
|---|---|---|
| Credits per call | 59.7 | 2.5 (**96% less**) |
| Cost per 1M calls | $597 | $25 |
| Accuracy on known answers | 100% | 100% |

## Quick start

```bash
uv sync
cp .env.example .env                                      # add your SIE key 
uv run python selfcheck.py                                # checks setup; costs well under $0.01
uv run tailorcut scan demo_apps/helpdesk_app              # offline: list call sites and their kinds
uv run tailorcut run demo_apps/helpdesk_app --samples 40  # live: convert, gate, build PR bundles
uv run tailorcut report demo_apps/helpdesk_app            # summary table + HTML report
```

`run` writes everything to `<app>/.tailorcut/`, including a PR bundle per migrated site (`patch.diff`, PR body, evidence, regression test). Your code changes only with `--apply` (write to the working tree) or `--open-prs` (one branch and PR per site via `gh`).

One SIE key runs everything: the agent, the sample generator, the models the calls move to, and the demo apps' original model. Tailorcut checks the balance before every stage and stops below `budget.stop_below_usd` in `rules.yaml`.

## How it works

```mermaid
flowchart LR
  A[Scan<br/>ast] --> B[Classify<br/>by reply usage] --> C[Samples<br/>known answers] --> D[Run original<br/>before outputs]
  D --> E[Convert<br/>DeepSeek writes spec] --> F{Gate<br/>tune half}
  F -- fail --> G[Agent<br/>DeepSeek + tools] --> F
  F -- pass --> H{Held-out half}
  H -- pass --> I[PR bundle]
  H -- fail --> J[Left alone,<br/>with reason]
```

- **Classifies by usage, not wording.** It follows the reply through the function: compared to a set of labels, parsed as JSON and read by key, iterated as a list. That decides between label, yes/no, extract and rank. Generations and embeddings are left alone.
- **Samples have known answers.** They're written *for* a given answer, or taken from your own data, so neither model grades its own work.
- **Rewrites only the call.** The helper in `_tailorcut/sie_client.py` returns an SDK-shaped reply, so existing parsing and fallbacks keep working.
- **Decides on data it never saw.** Conversion and threshold tuning use the tune half only. The held-out half must clear the kind's threshold (95% for labels and yes/no, 90% for extraction fields, 80% top-k overlap for ranking) and lose at most 2 points of accuracy. Python computes the scores, not a model.
- **Escalates with tools.** When the first attempts fail, a DeepSeek V4.1 Flash agent gets the disagreements and tools (`run_gate`, `read_call_site`, `search_catalog`, `try_fallback_model`).

| Kind | Moves to (on SIE) |
|---|---|
| label, yes/no | `fastino/GLiNER2.5-Decide` |
| extract | `fastino/gliner2-large-v1` |
| rank | `Qwen/Qwen3-Reranker-4B` |
| embed | reported, not rewritten (needs re-indexing) |
| generate | left alone |

Every model, threshold and budget is set in [`rules.yaml`](rules.yaml).

## Results

Two demo apps, 11 call sites, 160 samples per site. All scores are on the held-out half. Full tables: [`eval/results.md`](eval/results.md).

- **Detection:** 11/11 call sites found and correctly classified. Three were correctly left alone: two generations and one embedding.
- **The FAQ ranker migrates in every mode**, with 96% fewer credits and no loss of accuracy.
- **The gate holds.** Most other sites land at 90–93% against a 95% gate and are left alone. The fraud-risk check was designed to fail, and scores well below the gate in every mode.
- **Real data is harder.** On 160 real SMS messages ([`eval/real_data.md`](eval/real_data.md)), the spam swap scored 87.4% against 94.5% on synthetic samples, and was rejected.

| Conversion strategy | Run 1: migrated / gate metric / credits spent converting | Run 2: migrated / gate metric / credits spent converting |
|---|---|---|
| **DeepSeek first** (default) | 3 / 91.3% / 10,053 | 1 / 90.6% / 9,688 |
| GLM-5.3-Flash first | 1 / 90.0% / 15,869 | 2 / 87.7% / 13,764 |
| Naive (option names copied from code) | 2 / 80.1% / 0 | 2 / 80.1% / 0 |

Writing the conversion is worth about 10 points over the naive baseline. DeepSeek-first had the best mean score and the lowest spend in both runs. Migration counts out of 8 are noisy: the spam site sits on the 95% line and flips between runs. Conversion memory made no measurable difference. In run 1, SIE's gliner2 returned intermittent errors, which counted as failures ([`eval/out/run1-gliner2-outage/`](eval/out/run1-gliner2-outage/)). The runs cost about $2.70 and $0.78 in SIE credits.

## Verify the results

Without an SIE key:

```bash
uv run python selfcheck.py --offline                      # rules, scanner, offline tests
uv run tailorcut scan demo_apps/helpdesk_app              # compare with eval/expected.yaml
uv run python eval/run_eval.py --summarise-only           # rebuild eval/results.md from the raw runs
```

Each raw run in `eval/out/*.json` stores every held-out sample, with its input, known answer, and the original and migrated outputs (`sites[].held_out_gate.records`), so every score can be recomputed by hand.

With an SIE key, `uv run python eval/run_eval.py --samples 160` reruns the full evaluation.

## Project layout

```
src/tailorcut/      scan, classify, samples, shadow, convert, escalate, rewrite, pr, report, cli
demo_apps/          helpdesk_app and invoice_app: one call site of each kind, plus a hard one
eval/               expected kinds, eval runner, results, raw runs, real-data run
tests/              offline tests
rules.yaml          models, thresholds, budget
```

## Related work

- **Runtime routers** (Martian, NotDiamond, Darwin Router) pick a model per request. Tailorcut changes the code once, only where the change is proven.
- **Superlinked's migration guides** ([OpenAI → SIE](https://superlinked.com/docs/migrate/openai), [OpenAI Decisions → SIE](https://superlinked.com/docs/migrate/openai-decisions)): Tailorcut automates them.
- **[SPELL](https://arxiv.org/pdf/2602.01107):** LLM-written API migrations checked by tests.

Design notes: [`PLAN.md`](PLAN.md).
