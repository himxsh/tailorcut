<p align="center">
  <img src="https://raw.githubusercontent.com/himxsh/tailorcut/main/assets/logo.png" width="160">
</p>

<h1 align="center">Tailorcut</h1>

<p align="center">🏆 <strong>Winner of Infer-a-thon 2026</strong></p>

<!-- mcp-name: io.github.himxsh/tailorcut -->

**Moves your app's big-model LLM calls onto small specialist models, and ships only the swaps it can prove.**

Many LLM calls only pick a label, answer yes or no, pull out fields or rank a list, yet pay big-model prices. Tailorcut finds those calls in Python code, rewrites them to run on small models served by [Superlinked SIE](https://superlinked.com/docs), and tests each swap against your original call. If a swap doesn't pass, your code is left alone and the report says why.

This npm package is a launcher for the Python package [`tailorcut`](https://pypi.org/project/tailorcut/). It needs [uv](https://docs.astral.sh/uv/) (or pipx).

## Quick start

```bash
npx tailorcut scan .                  # list LLM calls and what each could move to (offline, no keys)
npx tailorcut run . --samples 160     # convert and test them (needs SIE_API_KEY, spends credits)
npx tailorcut report .                # summary table and HTML report
```

Your code changes only if you add `--apply` or `--open-prs` to `run`.

## Claude Code and Cursor

```bash
claude mcp add tailorcut -- npx -y tailorcut mcp
```

For Cursor, add this to `.cursor/mcp.json`:

```json
{ "mcpServers": { "tailorcut": { "command": "npx", "args": ["-y", "tailorcut", "mcp"] } } }
```

`scan_repo`, `explain_site` and `preview_rewrite` are free and never run your code. `run_gate` runs the real test, so it needs `SIE_API_KEY` and spends credits.

How it works, results and the GitHub Action: [github.com/himxsh/tailorcut](https://github.com/himxsh/tailorcut)

## License

Source-available under [FSL-1.1-ALv2](https://github.com/himxsh/tailorcut/blob/main/LICENSE): free to use, including inside your company, except to build a competing product or service. Each version becomes Apache-2.0 two years after release.
