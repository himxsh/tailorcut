<p align="center">
  <img src="https://raw.githubusercontent.com/himxsh/tailorcut/main/assets/logo.png" width="160">
</p>

<h1 align="center">Tailorcut</h1>

<p align="center">🏆 <strong>Winner of Infer-a-thon 2026</strong></p>

<!-- mcp-name: io.github.himxsh/tailorcut -->

**Moves your app's big-model LLM calls onto small specialist models, and ships only the swaps it can prove.**

Many LLM calls only pick a label, answer yes or no, pull out fields or rank a list, yet pay big-model prices. Tailorcut finds those calls in Python code, rewrites them to run on small models served by [Superlinked SIE](https://superlinked.com/docs), and tests each swap against your original call. If a swap doesn't pass, your code is left alone and the report says why.

```diff
- resp = llm.openai_client().chat.completions.create(model=llm.MODEL, messages=[...])
+ resp = sie_client.rank(question, faqs, k=k,
+     instruction="An FAQ entry is relevant if it directly answers or addresses the user's question.",
+     model="Qwen/Qwen3-Reranker-4B")
  ids = json.loads(resp.choices[0].message.content)   # unchanged: same reply shape
```

On the demo helpdesk app, this swap cut the cost per call by **96%** with no loss of accuracy.

## Quick start

```bash
uvx tailorcut scan .                  # list LLM calls and what each could move to (offline, no keys)
uvx tailorcut run . --samples 160     # convert and test them (needs SIE_API_KEY, spends credits)
uvx tailorcut report .                # summary table and HTML report
```

Also available as `pip install tailorcut` or `npx tailorcut` (needs uv).

`run` writes a patch, evidence and a regression test for each passing swap to `.tailorcut/`. Your code changes only if you add `--apply` (edit the working tree) or `--open-prs` (one pull request per call, via `gh`).

## Claude Code and Cursor

```bash
claude mcp add tailorcut -- uvx tailorcut mcp
```

For Cursor, add this to `.cursor/mcp.json`:

```json
{ "mcpServers": { "tailorcut": { "command": "uvx", "args": ["tailorcut", "mcp"] } } }
```

`scan_repo`, `explain_site` and `preview_rewrite` are free and never run your code. `run_gate` runs the real test, so it needs `SIE_API_KEY` and spends credits.

## GitHub Action

```yaml
- uses: actions/checkout@v4
- uses: himxsh/tailorcut@v1
  with:
    mode: pr          # scan | gate | pr
    sie-api-key: ${{ secrets.SIE_API_KEY }}
```

See the [full workflow](https://github.com/himxsh/tailorcut/blob/main/examples/workflows/tailorcut.yml) for permissions and scheduling, and [`action.yml`](https://github.com/himxsh/tailorcut/blob/main/action.yml) for every input.

## How it works

```mermaid
flowchart TB
  subgraph prep[" "]
    direction LR
    A["<b>Find</b><br/>LLM calls in your<br/>Python code"] --> B["<b>Sort</b><br/>each call, by how<br/>its reply is used"]
    B --> C["<b>Build a test</b><br/>your data, or generated<br/>with known answers"] --> D["<b>Record</b><br/>what the original<br/>call returns"]
  end
  subgraph decide[" "]
    direction LR
    E["<b>Write the swap</b><br/>instructions for the<br/>specialist model"] --> F["<b>Practice test</b><br/>on one half<br/>of the inputs"]
    F -- fail --> G["<b>Agent fixes it</b><br/>up to 5 tries<br/>in total"]
    G -- retry --> F
    F --> H["<b>Final test</b><br/>best version, on<br/>the hidden half"]
    H -- pass --> I["<b>Swap ships</b><br/>patch, evidence and<br/>regression test"]
    H -- fail --> K["<b>Try a partial swap</b><br/>specialist takes only<br/>what it is sure about"]
    K -- pass --> I
    K -- fail --> J["<b>Left alone</b><br/>the report<br/>says why"]
  end
  prep --> decide
  classDef step fill:#f3f6f4,stroke:#c3cec7,color:#17211c
  classDef test fill:#22352c,stroke:#5d7568,color:#ffffff
  classDef good fill:#e3f1e9,stroke:#2f6b4f,color:#17211c
  classDef stop fill:#faeae6,stroke:#b3402a,color:#17211c
  class A,B,C,D,E,G step
  class F,H,K test
  class I good
  class J stop
  style prep fill:none,stroke:none
  style decide fill:none,stroke:none
```

1. **Find and sort.** Parses your code and works out each call's job from how the reply is used, not from the prompt's wording.
2. **Build a test.** Uses your data, or generates inputs with known answers, and records what your original call returns.
3. **Swap and practise.** An agent writes the specialist's instructions and retries on one half of the inputs.
4. **Decide.** The other half, never seen before, must pass the gate:
   - no errors
   - enough agreement with the original: 95% for labels and yes/no, 90% for extracted fields, 80% top-5 overlap for ranking
   - still above that bar after allowing for sample size
   - at most 1 point of accuracy lost

If a label or yes/no swap fails, Tailorcut tries a partial one: the specialist answers only when it is confident, and your original call handles the rest.

| Job | Moves to |
|---|---|
| Label, yes/no | `fastino/GLiNER2.5-Decide` |
| Extract fields | `fastino/gliner2-large-v1` |
| Rank | `Qwen/Qwen3-Reranker-4B` |
| Embeddings, free text | left alone |

Models, thresholds and budget are set in [`rules.yaml`](https://github.com/himxsh/tailorcut/blob/main/rules.yaml).

**Current limits:** Python only. Raw HTTP calls and LangChain JSON-parser chains are reported but not rewritten.

## Results

We ran 11 classification tasks from public datasets at 1,000 inputs each, then re-checked every decision on fresh inputs (about 800 for most tasks). **3 swaps were accepted, 8 were rejected, and 10 of the 11 decisions held up.**

| Accepted swap | Agreement on fresh inputs | Accuracy | Credits saved |
|---|---:|---:|---:|
| News topic | 96.0% | 89.8% → 89.1% | 50% |
| SMS spam (partial) | 97.2% | 96.7% → 96.1% | 71% |
| Email spam (partial) | 98.3% | 97.8% → 96.5% | 14% |

Email spam is the one that didn't hold up: it lost 1.3 points of accuracy against a 1-point limit. Agreement doesn't count a disagreement against the specialist when it matches the known answer. Raw runs are in [`eval/bench/out/live_1000`](https://github.com/himxsh/tailorcut/tree/main/eval/bench/out/live_1000).

## Development

```bash
uv sync
uv run python selfcheck.py --offline          # rules, scanner and offline tests, no key needed
uv run tailorcut scan demo_apps/helpdesk_app
uv run tailorcut serve --port 8000            # the scan website, locally
```

## License

Source-available under [FSL-1.1-ALv2](https://github.com/himxsh/tailorcut/blob/main/LICENSE): free to use, including inside your company, except to build a competing product or service. Each version becomes Apache-2.0 two years after release. The helper file added to your code is MIT-licensed. Version 0.1.0 remains Apache-2.0.

Contributions are accepted under the same license, and by submitting one you agree that the author may also license it under other terms.
