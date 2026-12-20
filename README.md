# Tailorcut

<!-- mcp-name: io.github.himxsh/tailorcut -->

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

## Install

```bash
uvx tailorcut scan .      # run without installing (Python)
npx tailorcut scan .      # same, from npm (needs uv)
pip install tailorcut     # or install the `tailorcut` command
```

`scan` is offline and needs no keys. `run` needs `SIE_API_KEY` in the environment or a `.env`.

## Use from Claude Code / Cursor

`tailorcut mcp` is an MCP server (stdio) with four tools: `scan_repo`, `explain_site` and `preview_rewrite` only parse files and are free; `run_gate` shadow-tests one call site on SIE, runs that function, and costs credits.

```bash
claude mcp add tailorcut -- uvx tailorcut mcp
# for run_gate: claude mcp add tailorcut -e SIE_API_KEY=... -- uvx tailorcut mcp
```

Cursor (`.cursor/mcp.json` or `~/.cursor/mcp.json`):

```json
{
  "mcpServers": {
    "tailorcut": {
      "command": "uvx",
      "args": ["tailorcut", "mcp"]
    }
  }
}
```

For `run_gate`, add `"env": { "SIE_API_KEY": "<your key>" }` next to `args`.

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

### GitHub Action

Run Tailorcut in your own CI, with your own secrets: your code and keys never leave your workflow run. Copy [`examples/workflows/tailorcut.yml`](https://github.com/himxsh/tailorcut/blob/main/examples/workflows/tailorcut.yml) to `.github/workflows/` and add a `SIE_API_KEY` repository secret:

```yaml
on:
  workflow_dispatch:
  schedule:
    - cron: "0 6 * * 1"
permissions:
  contents: write
  pull-requests: write
jobs:
  tailorcut:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: himxsh/tailorcut@v1
        with:
          mode: pr                      # scan | gate | pr
          sie-api-key: ${{ secrets.SIE_API_KEY }}
          # extra-deps: "-r requirements.txt"   # so your functions import
```

`scan` lists call sites and needs no keys. `gate` shadow-tests and gates each convertible site on SIE. `pr` also commits every rewrite that passed to `tailorcut/convert-<short-sha>` and opens one pull request with the evidence. Other inputs: `paths`, `rules`, `samples`, `base-branch`, `github-token`. Outputs: `sites-found`, `convertible`, `migrated`, `pr-url`. A report goes to the job summary; the step fails only on real errors, never because nothing converted.

### Run the website

```bash
uv run tailorcut serve --port 8000    # then open http://127.0.0.1:8000/
```

Paste a public `https://github.com/<owner>/<repo>` URL. The server shallow-clones it into a temp dir (60 s timeout, capped at 200 MB / 5000 `.py` files), parses the Python files with the offline scanner, and deletes the clone. Nothing from the repository is executed, imported or installed; git hooks and symlinks are disabled. No SIE key is needed. Results are cached in memory by repo and commit, and at most two scans run at once. API: `POST /api/scan {"repo": "..."}`.

## How it works

```mermaid
flowchart LR
  A[Scan llm calls<br/> using ast] --> B[Classify<br/>by reply usage] --> C[Samples<br/>known answers<br/>, using glm to create synthetic data or using public data] --> D[Run original<br/>before outputs]
  D --> E[Convert<br/>DeepSeek writes spec] --> F{Gate<br/>tune half}
  F -- fail --> G[Agent<br/>DeepSeek + tools] --> F
  F -- pass --> H{Held-out half}
  H -- pass --> I[PR bundle]
  H -- fail --> K{Cascade<br/>label, yes/no}
  K -- pass --> I
  K -- fail --> J[Left alone,<br/>with reason]
```

- **Finds calls in any style.** OpenAI, Anthropic and LiteLLM SDK calls, LangChain chains (`prompt | llm | parser`, `llm.invoke`), raw HTTP posts to chat endpoints, and the callers of wrapper functions such as `ask(prompt)`, each classified by what that caller does with the reply. Raw HTTP and JSON-parser chains are reported but not rewritten yet. When the gate replays a call, only OpenAI-SDK calls (LangChain's `ChatOpenAI` included) are redirected to SIE and metered; `ChatAnthropic` and Anthropic SDK calls are not metered by the runner yet.
- **Classifies by usage, not wording.** It follows the reply through the function: compared to a set of labels, parsed as JSON and read by key, iterated as a list. That decides between label, yes/no, extract and rank. Generations and embeddings are left alone.
- **Samples have known answers.** They're written *for* a given answer, or taken from your own data, so neither model grades its own work.
- **Rewrites only the call.** The helper in `_tailorcut/sie_client.py` returns an SDK-shaped reply, so existing parsing and fallbacks keep working.
- **Decides on data it never saw.** Conversion and threshold tuning use the tune half only. The held-out half must clear the kind's threshold (95% for labels and yes/no, 90% for extraction fields, 80% top-k overlap for ranking) and lose at most 1 point of accuracy. It must also clear it with room to spare for the sample size: the 90% Wilson lower bound must itself reach the threshold, so 97% on 70 rows is not a pass (the earlier 3-point tolerance let 4 wrong accepts through in 33 live decisions). Python computes the scores, not a model.
- **Falls back to a cascade.** When a full swap fails on labels or yes/no, the specialist answers only the inputs it is sure about, and the original LLM call (kept in the code as `fallback=lambda: ...`) answers the rest. The confidence cutoff is picked on the tune half with a 2-point margin, and the held-out half must pass the same gate with the real cascade running.
- **Escalates with tools.** When the first attempts fail, a DeepSeek V4.1 Flash agent gets the disagreements and tools (`run_gate`, `read_call_site`, `search_catalog`, `try_fallback_model`).

| Kind | Moves to (on SIE) |
|---|---|
| label, yes/no | `fastino/GLiNER2.5-Decide` |
| extract | `fastino/gliner2-large-v1` |
| rank | `Qwen/Qwen3-Reranker-4B` |
| embed | reported, not rewritten (needs re-indexing) |
| generate | left alone |

Every model, threshold and budget is set in [`rules.yaml`](https://github.com/himxsh/tailorcut/blob/main/rules.yaml).

## Results

Two demo apps, 11 call sites, 160 samples per site. All scores are on the held-out half. Full tables: `eval/run_eval.py --summarise-only` rebuilds `eval/results.md` from the raw runs in `eval/out/`.

- **Detection:** 11/11 call sites found and correctly classified. Three were correctly left alone: two generations and one embedding.
- **The FAQ ranker migrates in every mode**, with 96% fewer credits and no loss of accuracy.
- **The gate holds.** Most other sites land at 90–93% against a 95% gate and are left alone. The fraud-risk check was designed to fail, and scores well below the gate in every mode.
- **Real data is harder.** On 160 real SMS messages (local notes in `eval/real_data.md`), the spam swap scored 87.4% against 94.5% on synthetic samples, and was rejected.

**Larger validation** (local notes in `eval/VALIDATION_RESULTS.md`): 15 tasks on public Hugging Face datasets, 66 gate decisions, each re-checked on a pool of up to 1,000 unseen rows. The gate's call held up in 58 of 66, with 2 false accepts and 4 false rejects, and 5 chunks passed. Full swaps rarely reach 95% agreement. Letting the specialist answer only its confident cases would cover 55–91% of traffic on 6 of 11 classification tasks. In 68 public repos, only 6% of real LLM calls are convertible tasks.

**What changed after it.** Replaying the saved records 200 times with random tune/held-out splits (160 samples a site):

| | Accepted | Wrong accepts | LLM calls saved |
|---|---:|---:|---:|
| Full swap, old gate | 7.5% | 23.6% of accepts | 5.8% |
| Cascade + sample-size bound (now the default) | 47.4% | 3.0% of accepts | 26.4% |

At 320 samples a site the cascade's wrong accepts fall to 1.1%. The scanner now sees 76% of grep-found LLM calls in the 68 repos (was 51%), raw HTTP and LangChain included. It flags 9 sites as convertible, and 7 of those are real decision calls (graders, judges, a reranker); before the precision fixes it flagged 25, mostly wrong. These numbers are offline replays; the live check below replaced them.

**Live check at 1,000 samples.** The replays above were checked against the real thing: 11 classification tasks on public datasets, run live on SIE at 1,000 samples each, with the tightened gate (no tolerance, at most a 1-point accuracy drop). Each decision was then re-checked on about 800 rows the gate never saw. Raw runs: `eval/bench/out/live_1000/`.

| Task | Gate decision | Agreement on 800 fresh rows | Accuracy before → after | Held up? |
|---|---|---:|---:|---|
| news_topic | full swap, 50% fewer credits | 96.0% | 89.8% → 89.1% | yes |
| sms_spam | cascade, specialist answers 96%, 71% fewer credits | 97.2% | 96.7% → 96.1% | yes |
| email_spam | cascade, specialist answers 65%, 14% fewer credits | 98.3% | 97.8% → 96.5% | borderline: 1.3-point drop vs a 1-point limit |
| review_positive | rejected | 95.9% | 97.1% → 93.9% | yes |
| support_category | rejected | 92.1% | 83.8% → 79.3% | yes |
| fin_sentiment | rejected | 86.9% | 86.5% → 82.0% | yes |
| toxic, offensive_tweet, emotion, question_type, ticket_queue | rejected | 51–90% | | yes |

- **10 of 11 decisions held up**, against 4 wrong accepts in 33 decisions (12%) at 160 samples. The two worst earlier false accepts, support_category and fin_sentiment, are now rejected.
- **24% of calls** across the 11 tasks moved to a specialist, with the original call kept as the fallback.
- **The held-out half now predicts fresh data**: at 1,000 samples the gate's scores land within about 4 points of the fresh-row scores; at 160 the gap reached 11 points.
- Cost: about $2.50 in SIE credits. Not covered: `stackoverflow_dups` (ranking) was cut off mid-run, and `banking_intent` has 77 labels, over the specialist's 64-option limit, so it is held before any spend.

| Conversion strategy | Run 1: migrated / gate metric / credits spent converting | Run 2: migrated / gate metric / credits spent converting |
|---|---|---|
| **DeepSeek first** (default) | 3 / 91.3% / 10,053 | 1 / 90.6% / 9,688 |
| GLM-5.3-Flash first | 1 / 90.0% / 15,869 | 2 / 87.7% / 13,764 |
| Naive (option names copied from code) | 2 / 80.1% / 0 | 2 / 80.1% / 0 |

Writing the conversion is worth about 10 points over the naive baseline. DeepSeek-first had the best mean score and the lowest spend in both runs. Migration counts out of 8 are noisy: the spam site sits on the 95% line and flips between runs. Conversion memory made no measurable difference. In run 1, SIE's gliner2 returned intermittent errors, which counted as failures (raw runs in `eval/out/`). The runs cost about $2.70 and $0.78 in SIE credits.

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
src/tailorcut/      scan, classify, samples, shadow, convert, escalate, rewrite, pr, report, cli, ci
action.yml          the GitHub Action (runs `tailorcut ci`); example workflow in examples/workflows/
demo_apps/          helpdesk_app and invoice_app: one call site of each kind, plus a hard one
eval/               expected kinds, eval runner, results, raw runs, real-data run
tests/              offline tests
rules.yaml          models, thresholds, budget
```

## Related work

- **Runtime routers** (Martian, NotDiamond, Darwin Router) pick a model per request. Tailorcut changes the code once, only where the change is proven.
- **Superlinked's migration guides** ([OpenAI → SIE](https://superlinked.com/docs/migrate/openai), [OpenAI Decisions → SIE](https://superlinked.com/docs/migrate/openai-decisions)): Tailorcut automates them.
- **[SPELL](https://arxiv.org/pdf/2602.01107):** LLM-written API migrations checked by tests.

Design notes: `PLAN.md` (local notes).

## License

Tailorcut is **source-available** under the [Functional Source License, Version 1.1, ALv2 Future License](https://github.com/himxsh/tailorcut/blob/main/LICENSE) (FSL-1.1-ALv2).

- **You may** use, run, copy and modify it for any purpose except a competing one, including inside your company to cut your own LLM costs.
- **You may not** use it to offer a product or service that competes with Tailorcut, such as reselling it, hosting it as a paid service, or shipping a rival fork.
- **Two years after each release**, that version becomes available under the Apache License 2.0.
- The helper file Tailorcut adds to your code (`sie_client.py`) is **MIT-licensed**, so the pull requests it opens are yours to merge and ship.

Version 0.1.0 was released under Apache-2.0; versions from 0.2.0 on are FSL-1.1-ALv2. For a commercial license or other terms, open an issue or contact the author through GitHub. Contributions are accepted under the same license, and by submitting one you agree that the author may also license it under these and other terms.
