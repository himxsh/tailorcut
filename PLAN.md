# Tailorcut: detailed build plan

**Infer-a-thon with Superlinked · Track 2: Agentic Engineering**

> Tailorcut reads your codebase, finds every place that sends a frontier LLM a job a small specialist model can do, rewrites the call to run on SIE, and opens one PR per call site with evidence: agreement with the old model on real inputs, cost before and after, and a regression test that keeps the swap honest. If it can't prove a swap, it leaves the code alone and says why.

---

## 0. Everything runs on SIE

**Tailorcut runs entirely on SIE.** The agent, the models it migrates to, and the "before" model in the demo apps are all served by SIE Serverless; no other model provider is used. Pitch line: *the agent and the models it migrates to both run on SIE.* Every model below was checked with a live call (§13).

| Role | Model on SIE |
|---|---|
| The "before" model the demo apps call | **DeepSeek V4.1 Flash** (763B params, 1M-token window), called through SIE's OpenAI-compatible endpoint |
| Rewrite step, first try | **GLM-5.3-Flash** (131k window, tool calling; 5 credits for a short call) |
| Rewrite step, escalation | **DeepSeek V4.1 Flash** |
| Migration targets | GLiNER2.5-Decide, gliner2, Qwen3-Reranker-4B, Qwen3-Embedding-4B (fallback: DeBERTa-v3 zero-shot) |
| Main quality evidence | **Accuracy against real labels** from public datasets, plus agreement with the "before" model |
| "What this costs on a hosted frontier model" | **Estimated** from token counts × public list prices, labelled as an estimate |

---

## 1. The problem

Most production LLM calls aren't open-ended reasoning. They're:

- "Classify this ticket as billing / bug / feature / account"
- "Extract vendor, total, due date as JSON"
- "Is this message spam? yes or no"
- "Return the 5 most relevant results"
- embeddings

Teams send all of these to GPT-5 or Claude because it was the fastest way to ship. Small specialist models (classifiers, extractors, rerankers, embedders) do these jobs at a small fraction of the cost and latency. Nobody migrates, because **nobody can prove the swap won't quietly break something.**

Superlinked's own site says it: *"Most AI tasks no longer need a frontier model."* Their docs include hand-written migration guides (OpenAI → SIE, OpenAI Decisions → SIE). **Tailorcut is those guides turned into an agent that does the migration and proves it.**

---

## 2. Positioning

### vs. Darwin Router (winner, Superlinked × Qwen hackathon, Aug 2026)
| | Darwin Router | Tailorcut |
|---|---|---|
| When it runs | While the app runs, on every request | During development, once per call site |
| What it swaps | One chat model for another | A chat LLM for a **different kind of model** (classifier, extractor, reranker, embedder) |
| What it produces | A routing decision | **A code change (PR)** with evidence and a regression test |
| How quality is checked | qwen-max as a blind judge | Measured agreement in Python + the existing tests; no LLM judge |
| Cost after deployment | Every request pays for routing; hard ones still hit the big model | Migrated call sites never touch a frontier model again |

**The two work together:** Tailorcut removes what can be removed. The call sites that really need open-ended generation are the ones a runtime router should handle. Say this in the pitch.

### vs. the cookbook's `route_coding_tasks_to_open_models_first`
That recipe routes *coding tasks* to cheaper models. Tailorcut migrates *the app's own inference calls*. It builds on the same ideas: `rules.yaml`, Python as the judge, a big-model-only baseline for comparison.

### Prior art checked (Dec 2026)
No tool found that rewrites an app's LLM call sites to specialist models behind a shadow-evaluation gate. Nearby work:
- NVIDIA's method for moving agents to small models (log calls, cluster them, assign specialists): a method, not a code-migration tool.
- Runtime routers (Martian, NotDiamond): they only choose per request.
- SPELL (LLM-written API migration scripts, checked by tests): migrates code libraries, not LLM calls.

Cite these in the README.

---

## 3. What Tailorcut rewrites

Five kinds of call site. Each has a target SIE model and a way to measure agreement.

| Kind | Typical prompt | SIE target | SIE call | Agreement metric |
|---|---|---|---|---|
| **Pick a label** | "Classify as A/B/C/D, reply with the label" | `fastino/GLiNER2.5-Decide` | `extract` with an `output_schema` choice | Label agreement % (and accuracy on real labels where we have them) |
| **Extract fields** | "Extract X, Y, Z as JSON" | `fastino/gliner2-large-v1` | `extract` with an object `output_schema` | Per-field normalised exact match, plus macro F1 |
| **Yes/no** | "Is this spam? yes/no" | `GLiNER2.5-Decide` predicate | `extract` (predicate) | Agreement at a tuned threshold (tuned on one half of the samples, measured on the other) |
| **Rank** | "Return the 5 most relevant IDs" | `Qwen/Qwen3-Reranker-4B` | `score` | Overlap@k and nDCG@k against the LLM's ranking |
| **Embed** | `embeddings.create(...)` | `Qwen/Qwen3-Embedding-4B` | `encode` | Recall@k on a retrieval sample; **needs a re-index**, so the PR includes a re-index script |

**Left alone, on purpose:** open-ended generation (emails, summaries, chat replies), tool-calling agent loops, prompts that depend on long conversation history. These are reported as "needs a generative model; consider a runtime router."

### Example rewrite: label classification
Before:
```python
resp = openai.chat.completions.create(
    model="gpt-5",
    messages=[{"role": "user", "content":
        f"Classify this ticket as one of: billing, bug, feature_request, account. "
        f"Reply with only the label.\n\nTicket: {ticket.body}"}],
)
category = resp.choices[0].message.content.strip().lower()
```
After:
```python
reply = sie.extract(
    "fastino/GLiNER2.5-Decide",
    Item(text=ticket.body),
    output_schema={"category": {
        "type": "choice",
        "instructions": "Which team should handle this support ticket?",
        "criteria": {
            "billing": "charges, refunds, invoices, payment methods",
            "bug": "something in the product is broken or erroring",
            "feature_request": "asks for something the product doesn't do",
            "account": "login, password, profile, access",
        },
    }},
)
category = top_choice(reply["data"]["category"])
```

### What each PR contains
```
<call site file>                          ← the rewritten call
app/_tailorcut/sie_client.py              ← shared client with cold-start retries (added once per repo)
tests/tailorcut/test_<site>_shadow.py     ← regression test: samples + recorded "before" outputs,
                                            asserts agreement ≥ threshold
tailorcut/evidence/<site>.md              ← agreement, disagreements, cost and latency before/after
```

---

## 4. Architecture

```
repo ──► [1 Scan] ──► [2 Classify] ──► [3 Match model] ──► [4 Rewrite] ──► [5 Shadow eval gate] ──► PR + evidence
         AST          GLiNER2.5-        Qwen3-Embedding     small model        Python decides          │
         patterns     Decide            + Reranker over     first, DeepSeek    (no LLM judge)          ▼
                      (+ rules)         the SIE catalog     on retry           ◄── retry/escalate   [6 Memory]
```

The scan and the gate are **workflow** steps (Python, the same every time). The rewrite is the **agent** step: the steps aren't fixed, but code checks the result. That's the cookbook's "steps unknown, result checked" case.

### Stage 1: Scan (Python)
- Parse with `ast`. Find calls to `openai...chat.completions.create`, `openai...responses.create`, `openai...embeddings.create`, `anthropic...messages.create`, and LangChain `ChatOpenAI` / `ChatAnthropic` `.invoke`.
- For each call site, record:
  - the prompt template, with f-string pieces resolved where possible
  - `response_format` / JSON mode
  - the model
  - **how the output is used**: data-flow over the next ~30 lines and the callers. Is it `.strip().lower()`, compared against a set of string literals, passed to `json.loads` and indexed by keys, sliced as a list of IDs?
- Usage evidence counts for more than the prompt text. Code that compares the output against `{"billing","bug",...}` is a label-picking site, whatever the prompt says.

### Stage 2: Classify the call site (SIE + rules)
- Rules first: output compared to literals → label; `json.loads` + key access → extraction; `== "yes"` → yes/no; `embeddings.create` → embed.
- **`GLiNER2.5-Decide`** for the rest, with a short choice of clearly different options: `label | extract | yes_no | rank | generate`. The cookbook found Decide weak at "what kind of coding task is this", but strong on short, clearly different labels, which is what this question is.
- Low confidence → `generate` (leave the call alone). The safe default is not to migrate.

### Stage 3: Match an SIE model (SIE)
- The SIE model catalog (job, model id, capabilities, price, benchmark) is embedded once with **`Qwen3-Embedding-4B`**. The call site's description is embedded and the candidates are reranked with **`Qwen3-Reranker-4B`**.
- Hard constraints in `rules.yaml`: available on Serverless, the input fits the model's window, the language is supported.
- Output: a first-choice model and a fallback (e.g. Decide → `deberta-v3-large-zeroshot` for labels).

### Stage 4: Rewrite (GLM-5.3-Flash first, then DeepSeek V4.1 Flash)
- **Conversion:** prompt → Decide `criteria`, or gliner2 field `description`s, or reranker instruction. This is the real intelligence: writing one-line criteria for each label from the prompt plus examples of each label from the samples.
- **Rule learned in the live checks:** never give Decide options literally named `yes` / `no`. It got obvious spam wrong that way, and even scored a genuine invoice message as more spam-like. With descriptive names (`spam` / `not_spam`) it got all 4 test messages right. Yes/no questions are rewritten as two named categories, and the code maps them back to a bool.
- **First try:** `zai-org/GLM-5.3-Flash:relay` on SIE, with `response_format` json_schema. It outputs the conversion as structured JSON, and Python renders the code change from templates.
- **Escalate** to `deepseek-ai/DeepSeek-V4.1-Flash-1017` when the gate fails. It gets a tool loop: `read_file`, `write_file` (only inside the call-site file and `_tailorcut/`), `run_tests`, `run_shadow_eval`, `search_catalog`. It sees **which samples disagreed** and can refine the criteria or field descriptions, or switch to the fallback model.
- Budgets: 2 first-try attempts, 3 escalation attempts. Then give up and record why.

### Stage 5: Shadow-eval gate (Python decides)
For each call site:
1. **Samples:** see §5. 100–200 per site, split into a **tune** half and a **held-out** half.
2. **"Before" outputs:** run the original prompt once on all samples and cache them. In the demo apps that is the app's own call to DeepSeek V4.1 Flash on SIE. For real repos written against OpenAI or Anthropic, Tailorcut replays the same prompt on DeepSeek V4.1 Flash on SIE as the stand-in, and says so in the evidence file. Capped per site to keep costs down.
3. **SIE outputs:** run the rewritten call.
4. **Accept only if all of these hold:**
   - agreement on the held-out half ≥ the threshold for that kind of call (`rules.yaml`: label 95%, extraction field match 90%, yes/no 95%, rank overlap@5 0.8, embed recall@10 0.9)
   - where real labels exist: specialist accuracy ≥ "before" accuracy − 2 points (**we also report when the specialist beats the big model**)
   - the repo's existing tests still pass
   - the rewritten code type-checks and doesn't change the call site's return type
5. Thresholds (e.g. a yes/no probability cut-off) are tuned **only on the tune half**. No leakage.

### Stage 6: Memory
Each accepted conversion is stored: `(kind, prompt embedding, labels/fields, criteria written, model, agreement)`. The next call site, or the next repo, retrieves similar accepted conversions as few-shot examples for stage 4. Rejected conversions are stored with the reason. Show this as "attempts needed per accepted migration" going down across the evaluation run.

---

## 5. Sample inputs (the main risk)

In order of preference:
1. **Logged production inputs** (`--samples path.jsonl`), if the user has them. The best evidence.
2. **A public dataset matched to the task**, picked by retrieving over a small registry of datasets:
   - labels: Banking77, AG News, a customer-support ticket dataset
   - extraction: SROIE / CORD receipts
   - yes/no: SMS Spam Collection
   - rank: BEIR / MS MARCO subsets
3. **Synthetic inputs generated by DeepSeek V4.1 Flash on SIE** from the prompt. Always labelled **synthetic** in the evidence file and never used alone for the headline numbers.

Public datasets come with **real labels**, so we can show the case judges care about: *"the big model was right 91% of the time; Decide was right 90%; they agreed 94%; it costs 1/40th as much."*

---

## 6. Evaluation

### Repos to migrate
- **Two demo apps we build** (realistic, small, with tests):
  - `helpdesk-app`: ticket triage (label), spam filter (yes/no), FAQ search (rank + embed), reply drafting (generate; **should be left alone**)
  - `invoice-app`: field extraction from invoice text (extract), vendor categorisation (label), anomaly note (generate; left alone)
- **1–2 real open-source repos** that call an LLM for classification or extraction (find candidates with GitHub code search). Their prompts are replayed on DeepSeek V4.1 Flash on SIE as the "before" model. Results on real code count for a lot with judges.

### Metrics
| Metric | Definition |
|---|---|
| **Correct decisions** | Of all call sites: migrated-and-passed, plus correctly left alone. Compared with labels we write down **before** running |
| Agreement / accuracy | Per migrated site, on held-out samples, compared with the "before" model and with real labels |
| **Cost reduction** | "Before" model $/1k calls vs specialist model $/1k calls on SIE, per site and for the whole app; plus the estimated saving against hosted frontier list prices |
| Latency | p50/p95 before vs after |
| Agent cost | What Tailorcut spent per migration, in SIE credits |
| Escalation rate | % of conversions done by GLM-5.3-Flash vs needing DeepSeek V4.1 Flash |
| Wrong migrations | Sites migrated that our labels say shouldn't be (target: 0) |

### Baselines and comparisons
1. **Naive swap:** replace the model name with Qwen3.8-27B on SIE and keep the chat prompt. Shows why converting to a specialist model matters (cost and accuracy).
2. **Escalation-model-only rewrite:** DeepSeek V4.1 Flash does every conversion. Shows what trying the cheaper GLM-5.3-Flash first saves.
3. **No memory:** shows memory reducing the attempts needed.

Headline we want: *"On 2 apps (N call sites), Tailorcut migrated K with ≥95% agreement, left M alone correctly, and cut the apps' inference cost by X%. Every PR comes with its own regression test."*

---

## 7. Demo (3 minutes)

1. `tailorcut scan helpdesk-app`: a table of call sites with their kind and proposed model; "reply drafting → left alone" is visible.
2. `tailorcut run`: live for one site, showing the prompt converted to Decide criteria, the shadow eval going green, the PR diff.
3. A site that **fails** the gate: show the evidence ("78% agreement; confuses bug and account on login errors"), so it stays unmigrated. Honest outcomes build trust.
4. The scoreboard: cost before/after for the whole app, comparisons with the baselines.
5. Close: "Darwin Router picks a chat model per request. Tailorcut removes the chat model where it isn't needed, with the proof attached."

UI: a CLI with rich tables, plus a static HTML report (evidence pages + scoreboard). Add a small web dashboard only if time allows.

---

## 8. Tech stack

- Python 3.12, `uv`, laid out like the cookbook (`rules.yaml`, offline `selfcheck.py`, `runs/<timestamp>/` outputs)
- `sie_sdk` (`SIEClient(api_key=..., base_url=...)`; `extract`, `score`, `encode`), with cold-start retries as in the cookbook's `sie_calls.py`
- The `openai` Python package pointed at SIE's OpenAI-compatible `/v1/chat/completions` (GLM-5.3-Flash and DeepSeek V4.1 Flash, json_schema output, tool calling). It's only the client library; every request goes to SIE.
- `libcst` for code rewrites that keep formatting and comments (better than regenerating whole files); `ast` for scanning
- `gh` CLI / PyGithub to open PRs; one branch per call site
- SQLite + numpy for memory and cached "before" outputs

```
tailorcut/
  rules.yaml                 # thresholds, models, budgets, prices
  tailorcut/
    scan.py                  # AST scan + usage analysis → CallSite
    classify.py              # rules + Decide → kind
    catalog.py               # SIE catalog index, embed + rerank match
    convert.py               # prompt → criteria / fields / instruction (GLM-5.3-Flash, then DeepSeek)
    rewrite.py               # libcst code transforms per kind
    samples.py               # logs / dataset registry / synthetic
    shadow.py                # "before" cache, specialist run, metrics, gate
    escalate.py              # DeepSeek V4.1 Flash tool loop
    memory.py                # accepted / rejected conversions
    pr.py                    # branch, evidence md, regression test, PR
    cli.py                   # scan | run | report
  templates/                 # SIE client helper, shadow test template, evidence template
  demo_apps/
    helpdesk-app/
    invoice-app/
  eval/
    expected.yaml            # labels per call site, written before runs
    run_eval.py              # Tailorcut + baselines → results.jsonl
    report.py                # scoreboard + HTML
  selfcheck.py               # offline checks with stand-in replies, no API calls
```

---

## 9. Build order

The whole thing is built in one pass, in this order. Each step builds on the ones above it and ends with tests that run offline (stand-in SIE replies) plus, where it calls models, one live run on SIE. No step is "done" until its done-when line holds.

### ✅ Already built
| # | Step | Files | Done when |
|---|---|---|---|
| 1 | Project setup | `pyproject.toml`, `rules.yaml`, `.env.example`, `.gitignore` | `uv sync` works; `.env` is git-ignored |
| 2 | Scanner | `src/tailorcut/scan.py` | Finds OpenAI/Anthropic chat, responses and embeddings calls; follows the reply through the function (text ops, comparisons against literal sets and module constants, `json.loads` + keys, list use, `.embedding`, returns) |
| 3 | Classifier | `src/tailorcut/classify.py` | label / yes_no / extract / rank / embed / generate from usage evidence; prompt-only hints never reach the migrate threshold |
| 4 | `tailorcut scan` CLI | `src/tailorcut/cli.py` | Table + `.tailorcut/scan.json`; all 6 helpdesk sites classified as written in `eval/expected.yaml` |
| 5 | Live SIE checks | PLAN.md §13 | One real call per model; response shapes and limits recorded |

### ⏳ To build
| # | Step | Files | What it does | Done when |
|---|---|---|---|---|
| 6 | SIE client layer | `src/tailorcut/sie.py` | One `SIEClient` + one OpenAI-compatible client pointed at SIE; cold-start retries; reads `credits_debited` from every reply and adds them up per call site; JSON-safe results | Every later step calls models only through this; a run prints total credits and $ |
| 7 | Demo app on SIE | `demo_apps/helpdesk_app/helpdesk/llm.py`, `spam.py` | The app's "before" calls go to DeepSeek V4.1 Flash on SIE. `spam.py` moves from the Anthropic SDK to the OpenAI SDK pointed at SIE (the Anthropic SDK can't reach SIE); scanner tests keep covering Anthropic calls via snippets | `helpdesk` runs live with only `SIE_API_KEY`; offline tests still pass |
| 8 | Second demo app | `demo_apps/invoice_app/` | Invoice text → fields (extract), vendor category (label), anomaly note (generate, left alone) | Scanned correctly; added to `eval/expected.yaml` |
| 9 | Sample sets | `src/tailorcut/samples.py`, `eval/datasets/` | Loads samples per call site: `--samples file.jsonl` → a public dataset matched to the task (support tickets with categories, SMS spam, receipts with fields, an FAQ/retrieval set) → synthetic inputs from DeepSeek, marked synthetic. Splits each set 50/50 into tune / held-out with a fixed seed | Each helpdesk site has 100–200 samples with real labels where the dataset has them |
| 10 | "Before" runner | `src/tailorcut/shadow.py` | Runs the original prompt on the "before" model (the app's own call, or a replay of the prompt on DeepSeek V4.1 Flash for repos written against other providers) and caches outputs in SQLite keyed by site + sample | Re-runs hit the cache; credits for the before pass are recorded |
| 11 | Catalog matching | `src/tailorcut/catalog.py` | Embeds the SIE model catalog (from `GET /v1/models` + `rules.yaml` notes) with Qwen3-Embedding-4B; ranks candidates for a call site with Qwen3-Reranker-4B; applies hard limits (on Serverless, fits the window) | Picks Decide / gliner2 / reranker / embedder for the 5 migratable helpdesk sites, and a fallback for each |
| 12 | Conversion | `src/tailorcut/convert.py` | GLM-5.3-Flash turns the old prompt + labelled examples into the new model's request: Decide `criteria` (one line per label; descriptive option names, never yes/no), gliner2 field descriptions, reranker query instruction. Output is strict json_schema | Produces a valid conversion for every migratable demo site |
| 13 | Gate | `src/tailorcut/shadow.py` | Runs the converted call on all samples; tunes any threshold on the tune half only; scores the held-out half: label/yes-no agreement and accuracy, per-field normalised match (dates, amounts, case, whitespace), overlap@5 and nDCG@5, recall@10; checks `rules.yaml` gates | Pass/fail with numbers per site; a failing site lists the samples it got wrong |
| 14 | Escalation loop | `src/tailorcut/escalate.py` | When the gate fails: DeepSeek V4.1 Flash gets the failures and tools (`read_call_site`, `run_gate`, `search_catalog`, `try_fallback_model`) and refines the conversion. 2 first-model attempts, then 3 escalation attempts, then give up with the reason | The spam site recovers from a bad first conversion in a test; a hopeless site is left alone with a clear reason |
| 15 | Code rewrite | `src/tailorcut/rewrite.py`, `templates/` | libcst transforms per kind: replace the call, keep the variable the rest of the function uses, keep the return type (label string, bool, dict of fields, list of ids, list of vectors); adds `_tailorcut/sie_client.py` once per repo | Rewritten demo app passes its own tests with SIE replies faked |
| 16 | Evidence + regression test | `src/tailorcut/pr.py`, `templates/` | Writes `tailorcut/evidence/<site>.md` (gate numbers, wrong cases, credits and latency before/after, estimated saving vs hosted list prices) and `tests/tailorcut/test_<site>_shadow.py` (recorded samples, asserts agreement ≥ threshold) | Both files generated for every migrated site |
| 17 | Branches and PRs | `src/tailorcut/pr.py` | One branch + PR per migrated site via `gh`; PR body = the evidence file; `--dry-run` writes everything locally without pushing | Dry run on the demo apps produces the full set; live run opens PRs on a fork |
| 18 | Memory | `src/tailorcut/memory.py` | Stores accepted and rejected conversions with their embeddings; `convert.py` pulls the nearest accepted ones as examples | Second pass over a similar site needs fewer attempts (measured) |
| 19 | `tailorcut run` / `report` | `src/tailorcut/cli.py`, `eval/report.py` | `run` = scan → match → convert → gate → escalate → rewrite → evidence → PR. `report` = static HTML scoreboard + evidence pages | One command migrates a repo end to end |
| 20 | Evaluation | `eval/run_eval.py` | Runs Tailorcut + the naive-swap baseline + escalation-model-only + no-memory on both demo apps and 1–2 real repos; compares decisions with `eval/expected.yaml` | `results.jsonl` + the scoreboard with every metric in §6 |
| 21 | Real repos | `eval/repos.yaml` | 1–2 open-source repos that use an LLM for classification or extraction, found with GitHub code search, migrated on our forks | Evidence + PRs on the forks |
| 22 | Self-check and docs | `selfcheck.py`, `README.md` | Offline end-to-end check with stand-in replies; README with results, how to run, related work, honest failure analysis | `uv run selfcheck.py` and `uv run pytest` green |

If something has to be cut: embeddings first (re-indexing is fiddly), then real-repo PRs (demo apps only), then memory. **Never cut the gate or the cost numbers.**

---

## 10. What needs a person

Claude builds and runs everything above. These need you:
- **Confirm the submission deadline and format** in the WhatsApp group (the Luma page's dates don't agree with each other).
- **Watch the SIE credit balance** in the console before the full evaluation run.
- **Record the 3-minute demo video** (§7) and **submit**.
- **Approve anything that touches someone else's repo**: PRs go to our own forks only unless you say otherwise.

---

## 11. Risks and mitigations

| Risk | Mitigation |
|---|---|
| No realistic sample inputs | Public datasets with real labels; synthetic data clearly marked; `--samples` for logged inputs |
| The "before" model itself is wrong, so "agreement" is a misleading target | Report accuracy on real labels next to agreement; highlight cases where the specialist model is right and the big model was wrong |
| SIE models are weaker at rewriting code than the best hosted models, so more sites fail the gate | That's an honest result: those sites are left alone with the reason recorded; memory and better prompts raise the pass rate over the run |
| Decide's probabilities need calibrating | Tune thresholds on the tune half, report on the held-out half |
| Data-flow analysis of output usage is hard in general | Cover common patterns; anything ambiguous goes to `generate` (not migrated). False negatives are fine; false positives aren't |
| Cost of "before" calls for baselines | Cap samples per site; cache outputs; all on SIE credits, which are cheap (the live model checks cost under $0.01) |
| SIE cold starts during the demo | Warm the models before demoing; recorded backup run |
| Judges think "this is Darwin Router again" | First 30 seconds of the pitch: code migration vs runtime routing (§2) |

---

## 12. Judging criteria → what we show

| They asked for | Tailorcut shows |
|---|---|
| Agent quality and reasoning | Reads code and data flow; turns prompts into model-specific schemas; escalation with logged reasons; knows when *not* to act |
| SIE used meaningfully | SIE runs the agent (Decide, Embedding, Reranker, Qwen3.8-27B) **and** is the migration target (Decide, gliner2, Reranker, Embedding) |
| Not an LLM wrapper | AST scan, libcst rewrites, a Python-decided shadow-eval gate, committed regression tests |
| Originality | No existing tool migrates LLM call sites to specialist models behind a measured gate |
| Something that works | Real PRs on real repos with cost and accuracy numbers |

---

## 13. Live model checks (7 Dec 2026, one real call per model on SIE Serverless)

- [x] Key works; `GET https://api.superlinked.com/v1/models` lists 55 models.
- [x] Chat models with tool calling, all returned a correct `read_file` tool call:

  | Model | Window | Structured output | First call | Credits (≈300-token prompt) |
  |---|---|---|---|---|
  | `zai-org/GLM-5.3-Flash:relay` | 131k | json_schema | 1.3 s | 5 |
  | `deepseek-ai/DeepSeek-V4.1-Flash-1017` | 1M | json_schema | 1.6 s | 16 |
  | `Qwen/Qwen3.8-27B-FP8` | 8k | json_schema, regex | 1.0 s | 16 |
  | `Qwen/Qwen3.8-27B-FP8:h100-256k-batch-no-spec` | 256k | json_schema, regex | **118 s (cold start)** | 78 |

  GLM-5.3-Flash now works on Serverless; the cookbook got "unavailable" on 8 Nov.
- [x] **Decide** (`extract` + `output_schema`) answers `data.<name> = {"type": "choice", "choice", "probabilities": {...}, "confidence"}`. 2 credits for a short ticket. Allowed question types: `choice`, `score`, and one listed as `noul`. **There is no `predicate` type**, so yes/no becomes a `choice` (see the rule in Stage 4).
- [x] **gliner2** with an object `output_schema` → `data = {"order_id": "A-1001", ...}`. 1 credit. Values come back as written in the text ("30 Nov 2026", "$49.99"), so the gate must normalise dates and amounts before comparing.
- [x] **Reranker** `score` → `scores: [{item_id, score, rank}]`, sorted. 1 credit for 3 pairs. Ranked "Reset your password" first for "I can't log in" (0.77 vs < 0.001).
- [x] **Embedding** `encode` → a list of `{"dense": <2560-dim vector>, ...}`.
- [x] **Fallback classifier** `MoritzLaurer/deberta-v3-large-zeroshot-v2.0` (`extract` with `labels=`) works and got the spam test right.
- [ ] Per-key rate limits for generation (check the console before batch runs).
- [ ] Credit balance after the checks (the whole set used well under 1,000 credits, i.e. under $0.01).
