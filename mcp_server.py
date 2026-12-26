"""Zero-dependency stdio MCP server wrapper for OpenAPI to MCP Converter.

Speaks JSON-RPC 2.0 over stdin/stdout so Claude Desktop, Cursor, Antigravity,
and other MCP clients can convert, validate, and analyze OpenAPI specs locally
with zero API costs.
"""

from __future__ import annotations

import json
import sys
from typing import Any, Optional

from converter import analyze_openapi_spec, convert_openapi_to_mcp, validate_mcp_tools

SERVER_NAME = "openapi-to-mcp-converter"
SERVER_VERSION = "1.0.0"
PROTOCOL_VERSION = "2024-11-05"

TOOLS = [
    {
        "name": "convert_openapi_to_mcp",
        "description": "Convert an OpenAPI 3.0/3.1 or Swagger 2.0 spec (JSON/YAML string or object) into validated, token-budget-pruned MCP tool schemas.",
        "inputSchema": {
            "type": "object",
            "required": ["spec"],
            "properties": {
                "spec": {"description": "OpenAPI/Swagger spec as JSON object, JSON string, or YAML string."},
                "format": {"type": "string", "enum": ["auto", "json", "yaml"], "default": "auto"},
                "options": {
                    "type": "object",
                    "properties": {
                        "compact": {"type": "boolean"},
                        "max_description_chars": {"type": "integer"},
                        "max_tools": {"type": "integer"},
                        "max_total_tokens": {"type": "integer"},
                        "tags": {"type": "array", "items": {"type": "string"}},
                        "methods": {"type": "array", "items": {"type": "string"}},
                        "include_bindings": {"type": "boolean"},
                        "prefix": {"type": "string"},
                    },
                },
            },
        },
    },
    {
        "name": "validate_mcp_tools",
        "description": "Validate a list of MCP tool definitions for naming, JSON Schema, required keys, unresolved $ref pointers, and token bloat.",
        "inputSchema": {
            "type": "object",
            "required": ["tools"],
            "properties": {
                "tools": {"description": "Array of MCP tool objects or object containing a 'tools' array."}
            },
        },
    },
    {
        "name": "analyze_openapi_spec",
        "description": "Audit an OpenAPI/Swagger spec for MCP readiness, auth schemes, unresolved $refs, and estimated token savings from compaction.",
        "inputSchema": {
            "type": "object",
            "required": ["spec"],
            "properties": {
                "spec": {"description": "OpenAPI/Swagger spec as JSON object, JSON string, or YAML string."},
                "format": {"type": "string", "enum": ["auto", "json", "yaml"], "default": "auto"},
            },
        },
    },
]


def _call_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    if name == "convert_openapi_to_mcp":
        if "spec" not in arguments:
            raise ValueError("Missing required argument 'spec'.")
        return convert_openapi_to_mcp(
            arguments["spec"],
            fmt=str(arguments.get("format", "auto")),
            options=arguments.get("options") or {},
        )
    if name == "validate_mcp_tools":
        if "tools" not in arguments:
            raise ValueError("Missing required argument 'tools'.")
        return validate_mcp_tools(arguments["tools"])
    if name == "analyze_openapi_spec":
        if "spec" not in arguments:
            raise ValueError("Missing required argument 'spec'.")
        return analyze_openapi_spec(
            arguments["spec"],
            fmt=str(arguments.get("format", "auto")),
        )
    raise ValueError(f"Unknown tool: {name}")


def handle_message(msg: dict[str, Any]) -> Optional[dict[str, Any]]:
    """Handle one JSON-RPC 2.0 MCP message and return a response dict (or None for notifications)."""
    method = msg.get("method")
    msg_id = msg.get("id")
    params = msg.get("params") or {}

    if msg_id is None:
        return None  # Notification (e.g. notifications/initialized)

    try:
        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                },
            }
        if method == "ping":
            return {"jsonrpc": "2.0", "id": msg_id, "result": {}}
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": TOOLS}}
        if method == "tools/call":
            tool_name = str(params.get("name", ""))
            args = params.get("arguments") or {}
            try:
                data = _call_tool(tool_name, args)
                return {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps(data, indent=2)}],
                        "isError": False,
                    },
                }
            except Exception as exc:
                return {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps({"error": str(exc)})}],
                        "isError": True,
                    },
                }
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }
    except Exception as exc:
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "error": {"code": -32603, "message": str(exc)},
        }


def main() -> None:
    for line in sys.stdin:
        raw = line.strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw)
        except json.JSONDecodeError as exc:
            resp = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"Parse error: {exc}"},
            }
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()
            continue

        resp = handle_message(msg)
        if resp is not None:
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
