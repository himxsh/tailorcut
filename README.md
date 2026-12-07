# Tailorcut

**An agent that moves your app's big-model LLM calls onto small specialist models, and proves each move.**

Built for [Infer-a-thon with Superlinked](https://luma.com/f7ef30j2), Track 2: Agentic Engineering.

Most LLM calls in production aren't open-ended reasoning. They pick a label, pull fields out of text, answer yes or no, or rank results. Tailorcut finds those calls in your code, rewrites each one to run on a small model served by [SIE](https://superlinked.com/docs) (GLiNER2.5-Decide, gliner2, Qwen3-Reranker), and packages one pull request per call site with:

- **evidence:** agreement with the old model on held-out inputs, accuracy on inputs with known answers, and credits and latency before and after
- **a regression test** that replays recorded inputs on SIE and fails if the swap drifts

If it can't prove a swap, it leaves the code alone and says why.

**Everything runs on SIE:** the agent's own reasoning (GLM-5.3-Flash, DeepSeek V4.1 Flash), the models it migrates to, and the "before" model in the demo apps. The only key you need is an SIE key.

## Results (both demo apps, 160 samples per call site, live on SIE)

Full numbers: [eval/results.md](eval/results.md). Raw runs: `eval/out/`. Every number is on the held-out half.

- **Finding call sites:** 11/11 found and given the right kind. Three were correctly left alone: two open-ended generations and one embedding.
- **Migrated:** up to 3 of 8 gated call sites, depending on mode. The FAQ ranker moves in every mode: credits per call fall from about 60 to 3 (95% less), with no loss of accuracy on known answers. Spam detection moves to GLiNER2.5-Decide at 93% agreement (48–71% fewer credits). Invoice parsing moved to gliner2 once, at 97% agreement and 90% fewer credits.
- **Rejected, with the reason:** ticket triage and expense categories land at 90–93% when the gate needs 95%. The overdue-reminder check stays within 1–5 points of the gate. The two-text fraud-risk judgement scores 57–71%, and it was put there to fail. Nothing that missed the gate was changed.

| Mode | Migrated (of 8) | Gate metric (mean) | Accuracy on known answers, before → after | Credits spent converting |
|---|---|---|---|---|
| full: GLM-5.3-Flash first, DeepSeek agent on failure, memory | 1 | 90.0% | 94.1% → 88.9% | 15,869 |
| naive: option names copied from the code | 2 | 80.1% | 94.1% → 79.5% | 0 |
| escalation-only: DeepSeek does every attempt | 3 | 91.3% | 94.1% → 89.6% | 10,053 |
| no memory | 1 | 90.4% | 94.1% → 90.6% | 14,412 |

What this shows, honestly:
- **Writing the conversion matters.** Naive conversions average 80% on the gate metric and fall apart on extraction (64% on order fields); written ones average 90–91%.
- **The gate does its job.** Most sites land just under 95%, and Tailorcut leaves them alone rather than shipping a regression. Spam flips between pass and fail across modes at 91–93%, so that site sits right on the threshold.
- **The cheap first model didn't pay off.** In the first run (table above), DeepSeek V4.1 Flash alone migrated 3 sites against 1 for GLM-5.3-Flash first, and spent 37% less converting, because GLM's reasoning tokens cost more. So DeepSeek is now the default first model (`rewrite.first_model` in `rules.yaml`).
- **A second run, with gliner2 healthy, kept the cost result but not the site count.** DeepSeek first again had the best mean gate metric (90.6% vs 87.7%) and the lowest conversion spend (9,688 vs 13,764 credits), but migrated 1 site to GLM-first's 2. The spam check sits right on the 95% line and flips between runs, so migration counts on 8 sites are noisy; mean gate metric and cost are the steadier signals. Full tables: `eval/results.md` (second run) and `eval/out/run1-gliner2-outage/results.md` (first run).
- **Memory made no measurable difference** on 8 sites in either run.
- **SIE's gliner2 models were returning intermittent "internal error, retry" responses during the run.** The gate counts an error as a failure, and that cost the extraction sites.
- **Demo fairness:** an earlier run capped the spam call at 5 and then 50 tokens. DeepSeek spends those on reasoning and replies with nothing, which made the before model look worse than it is. The demo now sets no cap, and the numbers above come from that run.

The first evaluation (four modes, both apps) cost about $2.70 in SIE credits, the second about $0.78. A separate run on 160 real SMS messages (`eval/real_data.md`) rejected the spam swap at 87.4%, against 94.5% on synthetic samples.


## Try it

```bash
uv sync
cp .env.example .env          # add your SIE key (US region)
uv run python selfcheck.py    # rules, scanner, tests, key, balance, models: a few credits
uv run tailorcut scan demo_apps/helpdesk_app            # offline: call sites and what each could become
uv run tailorcut run demo_apps/helpdesk_app --samples 40 # live: convert, gate, package PRs
uv run tailorcut report demo_apps/helpdesk_app          # table + .tailorcut/report/index.html
```

`run` writes everything under `<app>/.tailorcut/`: generated samples, caches, `run.json`, the HTML report, and a PR bundle per migrated site in `prs/<site>/` (`patch.diff`, `title.txt`, `body.md`, and the files). Nothing in the app changes unless you pass `--apply` (write the files into the working tree) or `--open-prs` (one branch, commit and `gh pr create` per site).

Tailorcut checks the SIE balance (`GET /v1/usage`) before every call site and stage, and stops when it falls under `budget.stop_below_usd` in `rules.yaml` ($10 by default).

## How it works

```
scan (ast) → classify (usage evidence) → samples (written for a known answer)
  → run the original function on every sample ("before", cached)
  → convert: DeepSeek V4.1 Flash writes a spec; Python checks it       ┐ tune half only
  → gate the rewritten function in a throwaway copy of the repo       │
  → on failure: DeepSeek agent with tools (run_gate, ...)              ┘
  → held-out half decides → PR bundle: rewrite + helper + evidence + regression test
```

1. **Scan** (`scan.py`). Finds OpenAI and Anthropic chat, responses and embeddings calls with `ast`, then follows the reply through the function: is it compared to a set of labels, parsed as JSON and indexed by key, iterated as a list, checked with `startswith("yes")`?
2. **Classify** (`classify.py`). The kind comes from that usage evidence, not from the prompt wording: label, yes_no, extract, rank, embed, or generate (left alone).
3. **Samples** (`samples.py`). Your own JSONL if you have one. Otherwise GLM-5.3-Flash writes inputs *for a given answer* ("8 tickets whose correct category is billing"), so every sample has a known answer and the before model is not graded on its own work. A seeded hash splits them into a tune half and a held-out half.
4. **Before** (`shadow.py`, `_runner.py`). The app's real function runs on every sample in a subprocess, with credits metered from each SIE reply and outputs cached in SQLite.
5. **Convert** (`convert.py`). DeepSeek V4.1 Flash writes a spec (`rewrite.first_model`; GLM-5.3-Flash was the default until the eval showed it cost more and migrated fewer sites): the expression that holds the input text, the options with one-line criteria (never named yes/no), the fields with formats, or the query and candidates. Python rejects specs that use names not in scope, give replies the code doesn't accept, or go over GLiNER2.5-Decide's 256-token limit on instructions and options.
6. **Rewrite** (`rewrite.py`). Only the call expression changes. It becomes a call to `_tailorcut/sie_client.py`, which returns an object shaped like the SDK's reply, so the code that reads `resp.choices[0].message.content` keeps its parsing, checks and fallbacks.
7. **Gate** (`shadow.py`). The rewritten function runs in a copy of the repo on the tune half. Outputs are compared after normalising case, whitespace, currency signs and date formats. A disagreement only counts against the specialist when it also misses the known answer. For two-way choices, the decision threshold is tuned on the tune half from the probabilities SIE returns.
8. **Escalate** (`escalate.py`). If the two first attempts fail, DeepSeek V4.1 Flash, now as an agent, gets the disagreements and tools: `read_call_site`, `run_gate`, `search_catalog`, `try_fallback_model`, `finish(lesson)`. It has three gate runs.
9. **Decide.** The best conversion runs once on the held-out half, which nothing above has seen. It must clear the threshold for its kind (`rules.yaml`), and accuracy on known answers may drop at most 2 points.
10. **Ship** (`pr.py`). The rewrite, the helper, `tailorcut/evidence/<site>.md`, and `tests/tailorcut/test_<site>_shadow.py` with the recorded held-out samples.
11. **Remember** (`memory.py`). Every gated conversion and every lesson from the agent is kept. The next conversion of the same kind gets the most similar accepted ones as examples.

Embedding call sites are found and reported, not rewritten: switching embedding models means re-indexing every stored vector.

## Layout

```
rules.yaml                 models, thresholds, attempts, budget: every knob in one place
src/tailorcut/             scan, classify, samples, shadow (+_runner), convert, escalate, rewrite,
                           catalog, memory, pr, report, sie, cli; templates/sie_client.py
demo_apps/helpdesk_app     one call site of each kind (support desk)
demo_apps/invoice_app      accounts payable, including a hard two-text label
eval/                      expected.yaml, run_eval.py, results.md, out/ (raw runs), datasets.yaml
tests/                     offline tests: scanner, classifier, rewrite, gate, tuning, runner, PR files, memory
selfcheck.py               uv run python selfcheck.py [--offline]
```

## Related work

- Runtime routers (e.g. Darwin Router, Superlinked × Qwen hackathon winner; Martian; NotDiamond) choose a model per request. Tailorcut changes the code once, and only where it can prove the change.
- Superlinked's [OpenAI → SIE](https://superlinked.com/docs/migrate/openai) and [OpenAI Decisions → SIE](https://superlinked.com/docs/migrate/openai-decisions) migration guides: Tailorcut automates them.
- [SPELL](https://arxiv.org/pdf/2602.01107): LLM-written API migration scripts, checked by tests.

See [PLAN.md](PLAN.md) for the full design and what was built.
