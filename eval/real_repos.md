# Step 21: real repos (himxsh only)

Date: 7 Dec 2026. Targets cloned (depth 1) into `../tailorcut-targets/<repo>`.

## Repos checked
himxsh has 40 public repos; Python ones considered: tailorcut (this project, excluded), AECR-Net (vision research), Cascade, Sentinel, AnnaMind, cura, cascade-shop, Aegis-Treasury, SIH_2025 (forks excluded). Content search (`gh search code --owner himxsh openai`, plus local grep for openai/anthropic/chat.completions/messages.create) found LLM usage in only four: cura, Cascade, Sentinel, AnnaMind.

## Scan results
| Repo | Call sites found | Kind | Verdict |
|---|---|---|---|
| cura | `backend/app/llm/adapter.py:81 _run_openai()` (OpenAI SDK `chat.completions.create`, multimodal, free text returned) | generate (conf 0.90) | leave alone (correct: open-ended text, may carry images) |
| Cascade | 0 | n/a | Calls `/chat/completions` through raw `urllib` (cascade/agent.py), not an SDK. The scanner only recognises OpenAI/Anthropic SDK calls, so it is invisible to it. Real site would be a strict-JSON-schema rewrite (generate/extract-like). |
| Sentinel | 0 | n/a | Only a Bedrock model id in config; no SDK call in Python source. |
| AnnaMind | 0 | n/a | Only the strings "openai.com"/"anthropic.com" in an entity-domain table. |
| cascade-shop, Aegis-Treasury, SIH_2025, AECR-Net | no OpenAI/Anthropic SDK use found | n/a | n/a |

Also noted: cura's adapter is a shared wrapper (`complete(messages, images=None)`) called from `app/extract.py` (an extraction prompt, possibly convertible) and `app/tools.py`. Because the SDK call is inside the wrapper, the scanner sees one generic call site and cannot see the extract caller's prompt/schema. A wrapper-following scan would be needed to find it.

## Gate results
None. No convertible site (label/yes_no/extract/rank) was detected, so `tailorcut run` was not executed, no samples were generated, and no PR was opened.

## Credits
0 spent. SIE balance before and after: $16.96 (1,695,881 credits).

## Honest notes
- The user's own repos are mostly TypeScript or hackathon agents whose LLM use is free-text generation, so there was no real-world migration to demonstrate.
- Scanner blind spots found (not fixed; not minimal, left as future work): (1) raw HTTP chat-completions calls (Cascade), (2) calls hidden behind a project-local LLM wrapper (cura `complete()` with `extract.py` caller).
- No src changes made. Scan artifacts were written to `<repo>/.tailorcut/scan.json` in each target clone (outside the tailorcut repo).
- `tailorcut-targets/helpdesk_app_dataset` exists there but is not mine and was not used.
