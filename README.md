# Downshift

**An agent that moves your app's frontier-LLM calls onto small specialist models, and proves each move.**

Built for [Infer-a-thon with Superlinked](https://luma.com/f7ef30j2), Track 2: Agentic Engineering.

Most LLM calls in production aren't open-ended reasoning. They pick a label, pull fields out of text, answer yes or no, rank results, or embed. Downshift finds those calls in your code, rewrites them to run on small open models served by [SIE](https://superlinked.com/docs) (GLiNER2.5-Decide, gliner2, Qwen3-Reranker, Qwen3-Embedding), and opens one pull request per call site with:

- **evidence:** agreement with the old model on held-out inputs, accuracy against real labels where available, and cost and latency before and after
- **a regression test** that keeps the swap honest after merge

If it can't prove a swap, it leaves the code alone and explains why.

## Status

Planning. See **[PLAN.md](PLAN.md)** for the full design, evaluation, and build schedule.

## How it works (short)

```
scan (AST) → classify call site (rules + Decide) → match an SIE model (embed + rerank over the catalog)
          → rewrite (small model first, Claude on retry) → shadow-eval gate (Python decides) → PR + evidence
```

## Related work

- Runtime routers (e.g. Darwin Router, Superlinked × Qwen hackathon winner; Martian; NotDiamond) choose a model per request. Downshift changes the code once, and only where it can prove the change.
- Superlinked's [OpenAI → SIE](https://superlinked.com/docs/migrate/openai) and [OpenAI Decisions → SIE](https://superlinked.com/docs/migrate/openai-decisions) migration guides: Downshift automates them.
- [SPELL](https://arxiv.org/pdf/2602.01107): LLM-written API migration scripts, checked by tests.
