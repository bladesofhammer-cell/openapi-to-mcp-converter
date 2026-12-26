# OpenAPI to MCP Converter

Convert **OpenAPI 3.0 / 3.1** and **Swagger 2.0** specs (JSON or YAML) into validated, **token-budget-pruned** Model Context Protocol (MCP) tool definitions.

- **\$0 runtime cost:** Zero LLM calls, zero database, zero upstream network requests (no SSRF risk).
- **Fixes real-world spec quirks:** Resolves local `\$ref` pointers with cycle protection, flattens `allOf`, converts `nullable: true`, sanitizes/deduplicates MCP tool names, and preserves `path`/`query`/`header`/`body` origins via `x-mcp-binding`.
- **Token-budget pruning:** Compact descriptions, strip verbose examples/titles, filter by tags/methods/paths, cap `max_tools`, or enforce a hard `max_total_tokens` ceiling.
- **Dual delivery:** REST API (FastAPI + optional `x402` USDC gating) **and** a zero-dependency stdio MCP server (`mcp_server.py`).

## API Endpoints

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/v1/convert` | Convert OpenAPI/Swagger JSON or YAML to MCP tool schemas |
| `POST` | `/v1/validate` | Validate MCP tool schemas and return a 0–100 compatibility score |
| `POST` | `/v1/analyze` | Audit a spec for MCP readiness and token-savings potential |
| `GET` | `/v1/metrics` | Request counts and cumulative estimated tokens saved |
| `GET` | `/v1/health` | Health check (`/health` also available) |
| `GET` | `/llms.txt` | Machine-readable guide for AI agents |
| `GET` | `/.well-known/agent.json` | A2A agent discovery card |

## Quick Example

```bash
curl -X POST http://localhost:8000/v1/convert \
  -H "Content-Type: application/json" \
  -d '{
    "spec": { ... },
    "options": { "compact": true, "max_total_tokens": 1200, "tags": ["pets"] }
  }'
```

## Use as a Local MCP Server (stdio)

Add to your MCP client config (Claude Desktop, Cursor, etc.):

```json
{
  "mcpServers": {
    "openapi-to-mcp-converter": {
      "command": "python",
      "args": ["mcp_server.py"]
    }
  }
}
```

Tools exposed: `convert_openapi_to_mcp`, `validate_mcp_tools`, `analyze_openapi_spec`.

## Run Locally & Test

```bash
pip install -r requirements.txt
python -m unittest discover -s . -v
uvicorn api:app --host 0.0.0.0 --port 8000
```

## Deploy Free (\$0/mo)

Push to GitHub and deploy via `render.yaml` (`plan: free`, Docker runtime, health check `/health`), then import the generated `openapi.json` into RapidAPI (`BASIC` free tier) or enable `X402_ENABLED=true` for per-call USDC micropayments.

---

## Discovery & Ecosystem Links

- **Unified Hub (19 deterministic tools):** https://bladesofhammer-cell.github.io/
- **Hosted API Docs:** https://openapi-to-mcp-converter.onrender.com/docs
- **Glama MCP Server:** https://glama.ai/mcp/servers/bladesofhammer-cell/openapi-to-mcp-converter
- **RapidAPI (Free 100/mo):** https://rapidapi.com/bladesofhammercell/api/openapi-to-mcp-converter
- **A2A v1.0 Agent Card:** https://openapi-to-mcp-converter.onrender.com/.well-known/agent-card.json
- **a2acards.com Listing Request:** https://github.com/stliu/a2acards/issues/170
- **Agent Trust Pulse (6h uptime & token savings):** https://bladesofhammer-cell.github.io/benchmark/

---

## A2A v1.0 Protocol Endpoints (`HTTP+JSON`)

- `GET /.well-known/agent-card.json` — A2A v1.0 Agent Card
- `GET /.well-known/agent.json` — Legacy A2A v0.3 Agent Card
- `POST /message:send` — Stateless A2A `SendMessage` dispatcher backed by the deterministic `/v1/*` handlers
- `GET /tasks/{id}` — Returns A2A `TaskNotFoundError` (`-32001`, HTTP `404`) because this agent is stateless
