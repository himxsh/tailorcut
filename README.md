# Tailorcut

**An agent that moves your app's frontier-LLM calls onto small specialist models, and proves each move.**

Built for [Infer-a-thon with Superlinked](https://luma.com/f7ef30j2), Track 2: Agentic Engineering.

Most LLM calls in production aren't open-ended reasoning. They pick a label, pull fields out of text, answer yes or no, rank results, or embed. Tailorcut finds those calls in your code, rewrites them to run on small open models served by [SIE](https://superlinked.com/docs) (GLiNER2.5-Decide, gliner2, Qwen3-Reranker, Qwen3-Embedding), and opens one pull request per call site with:

- **evidence:** agreement with the old model on held-out inputs, accuracy against real labels where available, and cost and latency before and after
- **a regression test** that keeps the swap honest after merge

If it can't prove a swap, it leaves the code alone and explains why.

**Everything runs on SIE:** the agent's own reasoning (GLM-5.3-Flash, DeepSeek V4.1 Flash), the models it migrates to, and the "before" model in the demo apps. The only key you need is an SIE key.

## Status

Early build. See **[PLAN.md](PLAN.md)** for the full design, evaluation, and build schedule.

| Piece | State |
|---|---|
| Call-site scanner (`scan.py`): finds OpenAI / Anthropic calls and follows how the reply is used | ✅ working, offline |
| Classifier (`classify.py`): label / yes_no / extract / rank / embed / generate, from usage evidence | ✅ working, offline |
| Demo app (`demo_apps/helpdesk_app`): one call site of each kind | ✅ with tests |
| Live checks of every SIE model used (PLAN.md §13) | ✅ done |
| SIE model matching, rewrite, shadow-eval gate, PRs | ⏳ next |

## Try it

```bash
uv sync
uv run tailorcut scan demo_apps/helpdesk_app
uv run pytest
```

`scan` prints a table of call sites with their kind, the SIE model each could move to, and the evidence, and writes `.tailorcut/scan.json`. Copy `.env.example` to `.env` and add your SIE key (US region) for the steps that call models.

## How it works (short)

```
scan (AST) → classify call site (rules + Decide) → match an SIE model (embed + rerank over the catalog)
          → rewrite (GLM-5.3-Flash first, DeepSeek V4.1 Flash on retry) → shadow-eval gate (Python decides) → PR + evidence
```

## Related work

- Runtime routers (e.g. Darwin Router, Superlinked × Qwen hackathon winner; Martian; NotDiamond) choose a model per request. Tailorcut changes the code once, and only where it can prove the change.
- Superlinked's [OpenAI → SIE](https://superlinked.com/docs/migrate/openai) and [OpenAI Decisions → SIE](https://superlinked.com/docs/migrate/openai-decisions) migration guides: Tailorcut automates them.
- [SPELL](https://arxiv.org/pdf/2602.01107): LLM-written API migration scripts, checked by tests.
