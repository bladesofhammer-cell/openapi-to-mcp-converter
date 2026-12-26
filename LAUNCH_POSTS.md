# Launch Post Drafts — OpenAPI to MCP Converter

> Drafts only — review and post manually if/when you want traffic.

## 1. Hacker News (`Show HN`)
**Title:** `Show HN: OpenAPI-to-MCP Converter with Token-Budget Pruning (Zero LLM, Free API)`

**Body:**
I got tired of bloated OpenAPI specs blowing up agent context windows and breaking MCP validators on unresolved `$ref`s, `allOf` merges, and `nullable: true`.

Built a small deterministic converter (FastAPI + zero-dep stdio MCP server):
- Resolves local `$ref` pointers with cycle protection
- Flattens `allOf` and normalizes `nullable`
- Emits `x-mcp-binding` so runtimes know whether an arg belongs in `path`, `query`, `header`, or `body`
- Compacts and prunes toolsets to stay under a `max_total_tokens` budget
- Validates any MCP tool list with a 0–100 score

No LLM calls at runtime, no server-side URL fetching (zero SSRF), and includes `/llms.txt` + `/.well-known/agent.json`.

Repo: `<GITHUB_URL>`
Live API: `<RENDER_URL>/docs`

## 2. Reddit (`r/MCP` / `r/LocalLLaMA` / `r/SideProject`)
**Title:** `I built a deterministic OpenAPI -> MCP converter that prunes schemas to fit your token budget`

Share a short demo comparing `estimated_tokens_before` vs `estimated_tokens_after` on a real spec, link the GitHub repo + free RapidAPI tier, and ask which OpenAPI quirks break people's MCP servers most often.
