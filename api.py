"""FastAPI service exposing deterministic OpenAPI-to-MCP conversion, validation, and analysis."""

from __future__ import annotations

import os
from collections import Counter
from typing import Any, Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field

from converter import analyze_openapi_spec, convert_openapi_to_mcp, validate_mcp_tools
from x402_payment import is_x402_enabled, x402_middleware

SERVICE_NAME = "openapi-to-mcp-converter"
SERVICE_VERSION = "1.0.0"

app = FastAPI(
    title="OpenAPI to MCP Converter API",
    version=SERVICE_VERSION,
    description=(
        "Deterministic REST API that converts OpenAPI 3.0/3.1 and Swagger 2.0 specs "
        "(JSON or YAML) into validated, token-budget-pruned MCP tool schemas. "
        "Zero LLM calls, zero upstream network requests, built for developers and AI agents."
    ),
)

app.middleware("http")(x402_middleware)

_metrics: dict[str, Any] = {
    "total_requests": 0,
    "conversions": 0,
    "validations": 0,
    "analyses": 0,
    "tokens_saved_total": 0,
    "endpoint_counts": Counter(),
}


def _track(endpoint: str) -> None:
    _metrics["total_requests"] += 1
    _metrics["endpoint_counts"][endpoint] += 1


def _public_base_url(request: Request) -> str:
    configured = os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/")
    if configured:
        return configured
    return str(request.base_url).rstrip("/")


class ConvertOptions(BaseModel):
    compact: bool = Field(default=False, description="Strip verbose examples/titles and truncate descriptions to save tokens.")
    max_description_chars: int = Field(default=160, ge=20, le=1000, description="Max description length when compact=true.")
    max_tools: Optional[int] = Field(default=None, ge=0, le=500, description="Maximum number of tools to return.")
    max_total_tokens: Optional[int] = Field(default=None, ge=50, le=200000, description="Drop trailing tools to stay under this token budget.")
    tags: list[str] = Field(default_factory=list, description="Include only operations matching any of these tags.")
    methods: list[str] = Field(default_factory=list, description="Include only operations matching HTTP methods (e.g. get, post).")
    include_paths: list[str] = Field(default_factory=list, description="Include only paths containing one of these substrings.")
    exclude_paths: list[str] = Field(default_factory=list, description="Exclude paths containing any of these substrings.")
    include_bindings: bool = Field(default=True, description="Include x-mcp-binding metadata mapping args to path/query/header/body.")
    prefix: str = Field(default="", max_length=24, description="Optional prefix prepended to generated MCP tool names.")


class ConvertRequest(BaseModel):
    spec: Any = Field(..., description="OpenAPI 3.x or Swagger 2.0 spec as a JSON object, JSON string, or YAML string.")
    format: str = Field(default="auto", description="Input format: auto, json, or yaml.")
    options: ConvertOptions = Field(default_factory=ConvertOptions)


class AnalyzeRequest(BaseModel):
    spec: Any = Field(..., description="OpenAPI 3.x or Swagger 2.0 spec as a JSON object, JSON string, or YAML string.")
    format: str = Field(default="auto", description="Input format: auto, json, or yaml.")


class ValidateRequest(BaseModel):
    tools: Any = Field(..., description="List of MCP tool objects, or an object with a 'tools' list.")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": SERVICE_NAME, "version": SERVICE_VERSION}


@app.get("/v1/health")
def v1_health() -> dict[str, str]:
    return {"status": "ok", "service": SERVICE_NAME, "version": SERVICE_VERSION}


@app.get("/v1/metrics")
def v1_metrics() -> dict[str, Any]:
    return {
        "total_requests": _metrics["total_requests"],
        "conversions": _metrics["conversions"],
        "validations": _metrics["validations"],
        "analyses": _metrics["analyses"],
        "tokens_saved_total": _metrics["tokens_saved_total"],
        "endpoint_counts": dict(_metrics["endpoint_counts"]),
    }


@app.post("/v1/convert")
def v1_convert(payload: ConvertRequest) -> dict[str, Any]:
    _track("/v1/convert")
    try:
        result = convert_openapi_to_mcp(
            payload.spec,
            fmt=payload.format,
            options=payload.options.model_dump(),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    _metrics["conversions"] += 1
    before = result["stats"]["estimated_tokens_before"]
    after = result["stats"]["estimated_tokens_after"]
    if before > after:
        _metrics["tokens_saved_total"] += before - after
    return result


@app.post("/v1/validate")
def v1_validate(payload: ValidateRequest) -> dict[str, Any]:
    _track("/v1/validate")
    try:
        result = validate_mcp_tools(payload.tools)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _metrics["validations"] += 1
    return result


@app.post("/v1/analyze")
def v1_analyze(payload: AnalyzeRequest) -> dict[str, Any]:
    _track("/v1/analyze")
    try:
        result = analyze_openapi_spec(payload.spec, fmt=payload.format)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _metrics["analyses"] += 1
    return result


def _self_skills(base: str) -> list:
    return [
        {
            "id": "convert-openapi-to-mcp",
            "name": "Convert OpenAPI to MCP Tools",
            "description": "Resolves $ref/allOf, normalizes nullable types, emits x-mcp-binding metadata, and prunes schemas to fit a token budget.",
            "tags": ["openapi", "swagger", "mcp", "schema-conversion", "token-optimization"],
            "endpoint": f"{base}/v1/convert",
            "method": "POST",
        },
        {
            "id": "validate-mcp-tools",
            "name": "Validate MCP Tool Schemas",
            "description": "Checks tool names, inputSchema structure, required fields, unresolved $ref leftovers, and token bloat.",
            "tags": ["mcp", "validation", "json-schema", "lint"],
            "endpoint": f"{base}/v1/validate",
            "method": "POST",
        },
        {
            "id": "analyze-openapi-spec",
            "name": "Analyze OpenAPI for MCP Readiness",
            "description": "Reports endpoint count, auth schemes, unresolved refs, and estimated token savings from compact pruning.",
            "tags": ["openapi", "audit", "tokens"],
            "endpoint": f"{base}/v1/analyze",
            "method": "POST",
        },
    ]


@app.get("/llms.txt", response_class=PlainTextResponse)
def llms_txt(request: Request) -> str:
    base = _public_base_url(request)
    return (
        "# OpenAPI to MCP Converter API\n\n"
        "> Deterministic REST API & MCP server that converts OpenAPI 3.0/3.1 and Swagger 2.0 specs\n"
        "> into validated, token-budget-pruned MCP tool schemas. Zero LLM calls, zero SSRF.\n\n"
        "## Endpoints\n"
        f"- POST {base}/v1/convert — Convert OpenAPI/Swagger JSON or YAML to MCP tools (supports compact pruning, tag/method filters, max_tools, max_total_tokens).\n"
        f"- POST {base}/v1/validate — Validate MCP tool schemas and return a 0-100 compatibility score.\n"
        f"- POST {base}/v1/analyze — Audit an OpenAPI spec for MCP readiness and token-savings potential.\n"
        f"- GET  {base}/v1/metrics — Usage and cumulative tokens-saved stats.\n"
        f"- GET  {base}/v1/health — Service health check.\n\n"
        "## Machine-Readable Discovery\n"
        f"- OpenAPI Spec: {base}/openapi.json\n"
        f"- A2A Agent Card: {base}/.well-known/agent.json\n"
        f"- A2A v1.0 Agent Card: {base}/.well-known/agent-card.json\n"
        f"- Interactive Docs: {base}/docs\n\n"
        "## Capabilities\n"
        "- Resolves local $ref pointers safely with cycle protection\n"
        "- Flattens OpenAPI allOf merges and normalizes nullable fields\n"
        "- Emits x-mcp-binding metadata for path/query/header/body dispatch\n"
        "- Estimates token footprint before and after compaction\n"
    )


@app.get("/robots.txt", response_class=PlainTextResponse)
def robots_txt(request: Request) -> str:
    base = _public_base_url(request)
    return (
        "User-agent: *\n"
        "Allow: /\n"
        "Allow: /llms.txt\n"
        "Allow: /.well-known/agent.json\n"
        "Allow: /.well-known/agent-card.json\n"
        "Allow: /openapi.json\n"
        "Allow: /docs\n\n"
        f"# LLM & Agent Guide: {base}/llms.txt\n"
        f"# Agent Card: {base}/.well-known/agent.json\n"
        f"# A2A v1.0 Agent Card: {base}/.well-known/agent-card.json\n"
    )


@app.get("/.well-known/agent.json")
def agent_card(request: Request) -> JSONResponse:
    base = _public_base_url(request)
    card = {
        "name": "OpenAPI to MCP Converter",
        "description": (
            "Converts OpenAPI 3.0/3.1 and Swagger 2.0 specs (JSON/YAML) into validated, "
            "token-budget-pruned Model Context Protocol (MCP) tool definitions."
        ),
        "url": base,
        "version": SERVICE_VERSION,
        "documentationUrl": f"{base}/docs",
        "openapiUrl": f"{base}/openapi.json",
        "llmsTxtUrl": f"{base}/llms.txt",
        "capabilities": {
            "streaming": False,
            "pushNotifications": False,
            "stateTransitionHistory": False,
        },
        "authentication": {
            "schemes": ["x402"] if is_x402_enabled() else ["none"],
        },
        "defaultInputModes": ["application/json"],
        "defaultOutputModes": ["application/json"],
        "skills": _self_skills(base),
    }
    return JSONResponse(content=card)


@app.get("/.well-known/agent-card.json")
def agent_card_v1(request: Request) -> JSONResponse:
    base = _public_base_url(request)
    card = {
        "name": "OpenAPI to MCP Converter",
        "description": (
            "Converts OpenAPI 3.0/3.1 and Swagger 2.0 specs (JSON/YAML) into validated, "
            "token-budget-pruned Model Context Protocol (MCP) tool definitions."
        ),
        "version": SERVICE_VERSION,
        "supportedInterfaces": [
            {"url": base, "protocolBinding": "HTTP+JSON", "protocolVersion": "1.0"}
        ],
        "documentationUrl": f"{base}/docs",
        "openapiUrl": f"{base}/openapi.json",
        "llmsTxtUrl": f"{base}/llms.txt",
        "capabilities": {
            "streaming": False,
            "pushNotifications": False,
            "stateTransitionHistory": False,
        },
        "defaultInputModes": ["application/json"],
        "defaultOutputModes": ["application/json"],
        "securitySchemes": (
            {"x402": {"type": "apiKey", "in": "header", "name": "X-PAYMENT"}}
            if is_x402_enabled()
            else {}
        ),
        "skills": _self_skills(base),
    }
    return JSONResponse(content=card)


# --- A2A v1.0 HTTP+JSON Binding ---
from fastapi import Body
from a2a_protocol import (
    a2a_error_response,
    build_a2a_message_response,
    extract_a2a_input,
    task_not_found_response,
)


@app.post("/message:send")
def a2a_message_send(body: dict[str, Any] = Body(...)) -> Any:
    """A2A v1.0 HTTP+JSON SendMessage endpoint backed by OpenAPI-to-MCP conversion/validation/analysis."""
    try:
        skill, data, _raw_text, context_id = extract_a2a_input(body)
    except ValueError as exc:
        return a2a_error_response(400, -32602, str(exc))

    try:
        if skill == "validate-mcp-tools" or ("tools" in data and "spec" not in data):
            res = validate_mcp_tools(data.get("tools", data))
            _track("/message:send")
            _metrics["validations"] += 1
            return build_a2a_message_response(res, f"Validated MCP tools (score={res.get('score')}).", context_id=context_id)
        if skill == "analyze-openapi-spec":
            if "spec" not in data:
                return a2a_error_response(400, -32602, "analyze-openapi-spec requires 'spec'.")
            res = analyze_openapi_spec(data["spec"], fmt=str(data.get("format", "auto")))
            _track("/message:send")
            _metrics["analyses"] += 1
            return build_a2a_message_response(res, "Analyzed OpenAPI spec for MCP readiness.", context_id=context_id)
        if "spec" in data:
            res = convert_openapi_to_mcp(data["spec"], fmt=str(data.get("format", "auto")), options=data.get("options") or {})
            _track("/message:send")
            _metrics["conversions"] += 1
            return build_a2a_message_response(res, f"Converted OpenAPI spec to {len(res.get('tools', []))} MCP tool(s).", context_id=context_id)
        return a2a_error_response(400, -32602, "Provide 'spec' (convert/analyze) or 'tools' (validate).")
    except ValueError as exc:
        return a2a_error_response(400, -32602, str(exc))


@app.get("/tasks/{task_id}")
def a2a_get_task(task_id: str) -> Any:
    """A2A v1.0 GetTask endpoint (stateless agent returns TaskNotFound -32001)."""
    return task_not_found_response(task_id)
