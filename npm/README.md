# tailorcut

<!-- mcp-name: io.github.himxsh/tailorcut -->

Find the LLM calls in your Python code that only **label, check, extract or rank**, and move them to small specialist models on [Superlinked SIE](https://superlinked.com), shipping only the swaps a held-out test proves give the same answers.

This npm package is a launcher for the Python package [`tailorcut`](https://pypi.org/project/tailorcut/). It needs [uv](https://docs.astral.sh/uv/) (or pipx).

```bash
npx tailorcut scan .          # list LLM call sites and what each could move to (offline, no keys)
npx tailorcut mcp             # MCP server on stdio
```

## Use as an MCP server

Claude Code:

```bash
claude mcp add tailorcut -- npx -y tailorcut mcp
```

Cursor / any MCP client:

```json
{ "mcpServers": { "tailorcut": { "command": "npx", "args": ["-y", "tailorcut", "mcp"] } } }
```

Tools: `scan_repo`, `explain_site`, `preview_rewrite` (free, parse only) and `run_gate` (needs `SIE_API_KEY`, spends SIE credits).

Full docs: https://github.com/himxsh/tailorcut

## License

Source-available under [FSL-1.1-ALv2](https://github.com/himxsh/tailorcut/blob/main/LICENSE): free to use, including commercially, except to build a competing product or service. Each version becomes Apache-2.0 two years after release.
