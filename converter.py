"""Deterministic OpenAPI 3.x / Swagger 2.0 to MCP tool schema converter.

Zero runtime network calls and zero LLM calls. Safely parses JSON or YAML
(using yaml.safe_load when PyYAML is available), resolves local $ref pointers
with cycle protection, flattens allOf schemas, fixes common MCP schema errors,
and supports token-budget pruning.
"""

from __future__ import annotations

import copy
import json
import re
from typing import Any, Optional

try:
    import yaml  # type: ignore
except ImportError:  # pragma: no cover - optional fallback for pure stdlib usage
    yaml = None

HTTP_METHODS = ("get", "post", "put", "patch", "delete", "head", "options")
MCP_TOOL_NAME_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
MAX_REF_DEPTH = 12
MAX_SPEC_CHARS = 2_000_000  # 2 MB guard against oversized inputs


def estimate_tokens(obj: Any) -> int:
    """Estimate LLM prompt tokens deterministically using a ~4 chars/token heuristic."""
    text = obj if isinstance(obj, str) else json.dumps(obj, separators=(",", ":"), ensure_ascii=False)
    return max(1, (len(text) + 3) // 4) if text else 0


def parse_spec(raw_spec: Any, fmt: str = "auto") -> dict[str, Any]:
    """Parse an OpenAPI/Swagger spec from a dict, JSON string, or YAML string."""
    if isinstance(raw_spec, dict):
        return raw_spec
    if not isinstance(raw_spec, str):
        raise ValueError("spec must be an object, JSON string, or YAML string.")
    if len(raw_spec) > MAX_SPEC_CHARS:
        raise ValueError(f"spec exceeds maximum allowed size ({MAX_SPEC_CHARS} characters).")

    text = raw_spec.strip()
    if not text:
        raise ValueError("spec string is empty.")

    fmt_norm = (fmt or "auto").strip().lower()
    if fmt_norm not in {"auto", "json", "yaml", "yml"}:
        raise ValueError(f"Unsupported format '{fmt}'. Use auto, json, or yaml.")

    if fmt_norm == "json" or (fmt_norm == "auto" and text.startswith("{")):
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            if fmt_norm == "json":
                raise ValueError(f"Invalid JSON spec: {exc}") from exc
            data = None
        else:
            if not isinstance(data, dict):
                raise ValueError("Parsed OpenAPI spec must be a JSON/YAML object.")
            return data

    if yaml is None:
        raise ValueError("YAML input requires PyYAML to be installed.")

    try:
        data = yaml.safe_load(text)
    except Exception as exc:  # pragma: no cover - PyYAML error subtype varies
        raise ValueError(f"Invalid YAML spec: {exc}") from exc

    if not isinstance(data, dict):
        raise ValueError("Parsed OpenAPI spec must be a JSON/YAML object.")
    return data


def detect_spec_version(spec: dict[str, Any]) -> str:
    """Detect OpenAPI 3.x or Swagger 2.0 version string."""
    if "openapi" in spec:
        return str(spec["openapi"])
    if "swagger" in spec:
        return f"swagger-{spec['swagger']}"
    raise ValueError("Spec is missing required 'openapi' or 'swagger' version field.")


def _extract_base_url(spec: dict[str, Any]) -> str:
    servers = spec.get("servers")
    if isinstance(servers, list) and servers:
        first = servers[0]
        if isinstance(first, dict) and isinstance(first.get("url"), str):
            url = first["url"]
            variables = first.get("variables")
            if isinstance(variables, dict):
                for var_name, meta in variables.items():
                    if isinstance(meta, dict) and "default" in meta:
                        url = url.replace("{" + str(var_name) + "}", str(meta["default"]))
            return url
    host = spec.get("host")
    if isinstance(host, str) and host.strip():
        schemes = spec.get("schemes")
        scheme = schemes[0] if isinstance(schemes, list) and schemes else "https"
        base_path = str(spec.get("basePath") or "").rstrip("/")
        return f"{scheme}://{host.strip()}{base_path}"
    return ""


def _extract_auth_schemes(spec: dict[str, Any]) -> list[dict[str, Any]]:
    schemes_map: dict[str, Any] = {}
    components = spec.get("components")
    if isinstance(components, dict) and isinstance(components.get("securitySchemes"), dict):
        schemes_map = components["securitySchemes"]
    elif isinstance(spec.get("securityDefinitions"), dict):
        schemes_map = spec["securityDefinitions"]

    results: list[dict[str, Any]] = []
    for name, raw in schemes_map.items():
        if not isinstance(raw, dict):
            continue
        item: dict[str, Any] = {
            "name": str(name),
            "type": str(raw.get("type", "unknown")),
        }
        if raw.get("scheme"):
            item["scheme"] = str(raw["scheme"])
        if raw.get("in"):
            item["in"] = str(raw["in"])
        if raw.get("name"):
            item["param_name"] = str(raw["name"])
        if raw.get("bearerFormat"):
            item["bearer_format"] = str(raw["bearerFormat"])
        results.append(item)
    return results


def _lookup_json_pointer(root: dict[str, Any], ref: str) -> Any:
    """Resolve a local JSON pointer ref like '#/components/schemas/Pet'."""
    if not ref.startswith("#/"):
        return None
    parts = ref[2:].split("/")
    current: Any = root
    for raw_part in parts:
        part = raw_part.replace("~1", "/").replace("~0", "~")
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list):
            try:
                current = current[int(part)]
            except (ValueError, IndexError):
                return None
        else:
            return None
    return current


def _resolve_refs(
    node: Any,
    root: dict[str, Any],
    warnings: list[str],
    seen: Optional[set[str]] = None,
    depth: int = 0,
) -> Any:
    """Recursively resolve local $ref pointers with cycle and depth protection."""
    if depth > MAX_REF_DEPTH:
        warnings.append("Max $ref resolution depth reached; truncated nested schema.")
        return {"type": "object"}

    if isinstance(node, list):
        return [_resolve_refs(item, root, warnings, seen, depth + 1) for item in node]

    if not isinstance(node, dict):
        return node

    seen_set = set(seen) if seen else set()
    ref = node.get("$ref")
    if isinstance(ref, str):
        if not ref.startswith("#/"):
            warnings.append(f"Skipped external $ref '{ref}' (offline converter does not fetch URLs).")
            cleaned = {k: v for k, v in node.items() if k != "$ref"}
            return cleaned or {"type": "object", "description": f"Unresolved external ref: {ref}"}
        if ref in seen_set:
            warnings.append(f"Detected circular $ref '{ref}'; replaced with generic object.")
            return {"type": "object", "description": f"Circular reference to {ref.split('/')[-1]}"}

        target = _lookup_json_pointer(root, ref)
        if target is None:
            warnings.append(f"Unresolved local $ref '{ref}'.")
            return {"type": "object", "description": f"Unresolved ref: {ref}"}

        next_seen = seen_set | {ref}
        resolved = _resolve_refs(copy.deepcopy(target), root, warnings, next_seen, depth + 1)
        # Preserve sibling overrides (OpenAPI 3.1 style)
        siblings = {k: v for k, v in node.items() if k != "$ref"}
        if isinstance(resolved, dict) and siblings:
            merged = dict(resolved)
            for k, v in siblings.items():
                merged[k] = _resolve_refs(v, root, warnings, seen_set, depth + 1)
            return merged
        return resolved

    return {k: _resolve_refs(v, root, warnings, seen_set, depth + 1) for k, v in node.items()}


def _flatten_all_of(schema: Any) -> Any:
    """Flatten OpenAPI allOf combinations into a single merged JSON Schema object."""
    if isinstance(schema, list):
        return [_flatten_all_of(item) for item in schema]
    if not isinstance(schema, dict):
        return schema

    working = {k: _flatten_all_of(v) for k, v in schema.items() if k != "allOf"}
    if "allOf" in schema and isinstance(schema["allOf"], list):
        merged_props: dict[str, Any] = dict(working.get("properties", {})) if isinstance(working.get("properties"), dict) else {}
        merged_req: list[str] = list(working.get("required", [])) if isinstance(working.get("required"), list) else []
        for sub in schema["allOf"]:
            sub_flat = _flatten_all_of(sub)
            if not isinstance(sub_flat, dict):
                continue
            if "type" not in working and "type" in sub_flat:
                working["type"] = sub_flat["type"]
            if "description" not in working and "description" in sub_flat:
                working["description"] = sub_flat["description"]
            if isinstance(sub_flat.get("properties"), dict):
                for pk, pv in sub_flat["properties"].items():
                    merged_props[pk] = pv
            if isinstance(sub_flat.get("required"), list):
                for req in sub_flat["required"]:
                    if req not in merged_req:
                        merged_req.append(req)
            for k, v in sub_flat.items():
                if k not in {"properties", "required", "type", "description"} and k not in working:
                    working[k] = v
        if merged_props:
            working["type"] = working.get("type", "object")
            working["properties"] = merged_props
        if merged_req:
            working["required"] = merged_req

    return working


def _truncate_text(text: str, max_chars: int) -> str:
    clean = " ".join(str(text).split())
    if max_chars <= 0 or len(clean) <= max_chars:
        return clean
    if max_chars <= 3:
        return clean[:max_chars]
    return clean[: max_chars - 3].rstrip() + "..."


def _normalize_schema(
    schema: Any,
    compact: bool = False,
    max_description_chars: int = 160,
) -> dict[str, Any]:
    """Normalize OpenAPI 3.0/3.1 schema quirks into MCP-compatible JSON Schema."""
    if not isinstance(schema, dict):
        return {"type": "string"}

    out: dict[str, Any] = {}
    nullable = bool(schema.get("nullable"))

    skip_keys = {"nullable", "xml", "deprecated", "readOnly", "writeOnly", "discriminator"}
    if compact:
        skip_keys |= {"example", "examples", "title", "externalDocs"}

    for key, val in schema.items():
        if key in skip_keys:
            continue
        if key == "description":
            desc = _truncate_text(val, max_description_chars if compact else 0)
            if desc:
                out["description"] = desc
        elif key == "properties" and isinstance(val, dict):
            out["properties"] = {
                str(pk): _normalize_schema(pv, compact=compact, max_description_chars=max_description_chars)
                for pk, pv in val.items()
            }
        elif key == "items":
            out["items"] = _normalize_schema(val, compact=compact, max_description_chars=max_description_chars)
        elif key in {"oneOf", "anyOf"} and isinstance(val, list):
            out[key] = [
                _normalize_schema(item, compact=compact, max_description_chars=max_description_chars)
                for item in val
            ]
        elif key == "additionalProperties" and isinstance(val, dict):
            out[key] = _normalize_schema(val, compact=compact, max_description_chars=max_description_chars)
        else:
            out[key] = val

    if "type" not in out:
        if "properties" in out:
            out["type"] = "object"
        elif "items" in out:
            out["type"] = "array"
        elif "oneOf" not in out and "anyOf" not in out:
            out["type"] = "string"

    if nullable and "type" in out:
        t = out["type"]
        if isinstance(t, str) and t != "null":
            out["type"] = [t, "null"]
        elif isinstance(t, list) and "null" not in t:
            out["type"] = t + ["null"]

    # Ensure required only references properties that actually exist when properties are present
    if isinstance(out.get("properties"), dict) and isinstance(out.get("required"), list):
        props_keys = set(out["properties"].keys())
        out["required"] = [str(r) for r in out["required"] if str(r) in props_keys]
        if not out["required"]:
            out.pop("required", None)

    return out


def _sanitize_tool_name(raw_name: str, prefix: str = "") -> str:
    base = f"{prefix}_{raw_name}" if prefix else raw_name
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "_", base).strip("_-")
    if not cleaned:
        cleaned = "tool"
    if cleaned[0].isdigit():
        cleaned = f"op_{cleaned}"
    return cleaned[:64]


def _make_unique_name(base: str, used: set[str]) -> str:
    if base not in used:
        used.add(base)
        return base
    counter = 2
    while True:
        suffix = f"_{counter}"
        candidate = base[: 64 - len(suffix)] + suffix
        if candidate not in used:
            used.add(candidate)
            return candidate
        counter += 1


def _build_operation_name(method: str, path: str, operation: dict[str, Any], prefix: str = "") -> str:
    op_id = operation.get("operationId")
    if isinstance(op_id, str) and op_id.strip():
        return _sanitize_tool_name(op_id.strip(), prefix=prefix)
    path_slug = re.sub(r"[{}]+", "", path).strip("/")
    raw = f"{method}_{path_slug}" if path_slug else method
    return _sanitize_tool_name(raw, prefix=prefix)


def _extract_request_body_schema(
    operation: dict[str, Any],
    root: dict[str, Any],
    warnings: list[str],
    compact: bool,
    max_description_chars: int,
) -> tuple[Optional[dict[str, Any]], bool]:
    req_body = operation.get("requestBody")
    if not isinstance(req_body, dict):
        return None, False

    resolved = _resolve_refs(req_body, root, warnings)
    if not isinstance(resolved, dict):
        return None, False

    is_required = bool(resolved.get("required"))
    content = resolved.get("content")
    if not isinstance(content, dict):
        return None, is_required

    preferred = None
    for media_type in ("application/json", "application/*+json", "application/x-www-form-urlencoded", "multipart/form-data"):
        if media_type in content:
            preferred = content[media_type]
            break
    if preferred is None and content:
        preferred = next(iter(content.values()))

    if not isinstance(preferred, dict) or not isinstance(preferred.get("schema"), dict):
        return None, is_required

    schema = _flatten_all_of(_resolve_refs(preferred["schema"], root, warnings))
    normalized = _normalize_schema(schema, compact=compact, max_description_chars=max_description_chars)
    return normalized, is_required


def _matches_path_filter(path: str, includes: list[str], excludes: list[str]) -> bool:
    if includes and not any(inc in path for inc in includes):
        return False
    if excludes and any(exc in path for exc in excludes):
        return False
    return True


def _build_tool_for_operation(
    path: str,
    method: str,
    operation: dict[str, Any],
    path_params: list[Any],
    root: dict[str, Any],
    used_names: set[str],
    warnings: list[str],
    options: dict[str, Any],
) -> dict[str, Any]:
    compact = bool(options.get("compact", False))
    max_desc = int(options.get("max_description_chars", 160))
    include_bindings = bool(options.get("include_bindings", True))
    prefix = str(options.get("prefix") or "").strip()

    raw_name = _build_operation_name(method, path, operation, prefix=prefix)
    tool_name = _make_unique_name(raw_name, used_names)

    summary = str(operation.get("summary") or "").strip()
    description = str(operation.get("description") or "").strip()
    if summary and description and not compact and description.lower() != summary.lower():
        full_desc = f"{summary} — {description}"
    else:
        full_desc = summary or description or f"{method.upper()} {path}"
    full_desc = _truncate_text(full_desc, max_desc if compact else 400)

    # Merge path-level and operation-level parameters (operation overrides same name+in)
    merged_params: dict[tuple[str, str], dict[str, Any]] = {}
    for param in list(path_params) + list(operation.get("parameters") or []):
        resolved_param = _resolve_refs(param, root, warnings)
        if not isinstance(resolved_param, dict):
            continue
        pname = resolved_param.get("name")
        pin = resolved_param.get("in")
        if not pname or not pin:
            continue
        merged_params[(str(pin), str(pname))] = resolved_param

    properties: dict[str, Any] = {}
    required: list[str] = []
    bindings: dict[str, dict[str, str]] = {}

    for (pin, pname), param in merged_params.items():
        if pin == "body":
            # Swagger 2.0 body parameter
            schema = _flatten_all_of(_resolve_refs(param.get("schema") or {"type": "object"}, root, warnings))
            norm = _normalize_schema(schema, compact=compact, max_description_chars=max_desc)
            if norm.get("type") == "object" and isinstance(norm.get("properties"), dict):
                for bpk, bpv in norm["properties"].items():
                    properties[bpk] = bpv
                    bindings[bpk] = {"in": "body", "name": bpk}
                for req_key in norm.get("required") or []:
                    if req_key not in required:
                        required.append(req_key)
            else:
                properties[pname] = norm
                bindings[pname] = {"in": "body", "name": pname}
                if param.get("required") and pname not in required:
                    required.append(pname)
            continue

        if pin not in {"path", "query", "header", "cookie"}:
            continue

        raw_schema = param.get("schema")
        if isinstance(raw_schema, dict):
            schema = _flatten_all_of(_resolve_refs(raw_schema, root, warnings))
        else:
            # Swagger 2.0 inline parameter typing
            schema = {k: param[k] for k in ("type", "format", "enum", "items", "default", "minimum", "maximum") if k in param}
        norm = _normalize_schema(schema, compact=compact, max_description_chars=max_desc)
        if param.get("description") and "description" not in norm:
            norm["description"] = _truncate_text(param["description"], max_desc if compact else 240)

        prop_name = pname
        if prop_name in properties:
            prop_name = f"{pin}_{pname}"
        properties[prop_name] = norm
        bindings[prop_name] = {"in": pin, "name": pname}
        if (pin == "path" or param.get("required")) and prop_name not in required:
            required.append(prop_name)

    # OpenAPI 3.x requestBody
    body_schema, body_required = _extract_request_body_schema(
        operation, root, warnings, compact=compact, max_description_chars=max_desc
    )
    if body_schema is not None:
        if body_schema.get("type") == "object" and isinstance(body_schema.get("properties"), dict) and not any(
            k in properties for k in body_schema["properties"]
        ):
            for bpk, bpv in body_schema["properties"].items():
                properties[bpk] = bpv
                bindings[bpk] = {"in": "body", "name": bpk}
            if body_required or body_schema.get("required"):
                for req_key in body_schema.get("required") or []:
                    if req_key not in required:
                        required.append(req_key)
        else:
            body_key = "body" if "body" not in properties else "request_body"
            properties[body_key] = body_schema
            bindings[body_key] = {"in": "body", "name": "$root"}
            if body_required and body_key not in required:
                required.append(body_key)

    input_schema: dict[str, Any] = {
        "type": "object",
        "properties": properties,
    }
    if required:
        input_schema["required"] = required

    tool: dict[str, Any] = {
        "name": tool_name,
        "description": full_desc,
        "inputSchema": input_schema,
    }
    if include_bindings:
        binding_meta: dict[str, Any] = {
            "method": method.upper(),
            "path": path,
            "parameters": bindings,
        }
        if operation.get("tags"):
            binding_meta["tags"] = [str(t) for t in operation["tags"]]
        tool["x-mcp-binding"] = binding_meta

    return tool


def convert_openapi_to_mcp(
    raw_spec: Any,
    fmt: str = "auto",
    options: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Convert an OpenAPI 3.x or Swagger 2.0 specification into MCP tool definitions."""
    spec = parse_spec(raw_spec, fmt=fmt)
    spec_version = detect_spec_version(spec)
    paths = spec.get("paths")
    if not isinstance(paths, dict) or not paths:
        raise ValueError("Spec contains no valid 'paths' object.")

    opts = dict(options or {})
    compact = bool(opts.get("compact", False))
    methods_filter = {str(m).strip().lower() for m in (opts.get("methods") or []) if str(m).strip()}
    tags_filter = {str(t).strip().lower() for t in (opts.get("tags") or []) if str(t).strip()}
    include_paths = [str(p) for p in (opts.get("include_paths") or []) if str(p)]
    exclude_paths = [str(p) for p in (opts.get("exclude_paths") or []) if str(p)]
    max_tools = opts.get("max_tools")
    max_total_tokens = opts.get("max_total_tokens")

    warnings: list[str] = []
    used_names: set[str] = set()
    all_tools: list[dict[str, Any]] = []
    raw_tools_for_baseline: list[dict[str, Any]] = []

    baseline_opts = dict(opts, compact=False, include_bindings=bool(opts.get("include_bindings", True)))

    for path, path_item in paths.items():
        if not isinstance(path_item, dict):
            continue
        if not _matches_path_filter(str(path), include_paths, exclude_paths):
            continue
        path_params = path_item.get("parameters") or []
        for method in HTTP_METHODS:
            op = path_item.get(method)
            if not isinstance(op, dict):
                continue
            if methods_filter and method not in methods_filter:
                continue
            if tags_filter:
                op_tags = {str(t).strip().lower() for t in (op.get("tags") or [])}
                if not (op_tags & tags_filter):
                    continue

            tool = _build_tool_for_operation(
                path=str(path),
                method=method,
                operation=op,
                path_params=path_params,
                root=spec,
                used_names=used_names,
                warnings=warnings,
                options=opts,
            )
            all_tools.append(tool)

            if compact:
                raw_tools_for_baseline.append(
                    _build_tool_for_operation(
                        path=str(path),
                        method=method,
                        operation=op,
                        path_params=path_params,
                        root=spec,
                        used_names=set(),
                        warnings=[],
                        options=baseline_opts,
                    )
                )

    unpruned_count = len(all_tools)
    pruned_reasons: list[str] = []
    selected_tools = list(all_tools)

    if isinstance(max_tools, int) and max_tools >= 0 and len(selected_tools) > max_tools:
        dropped = len(selected_tools) - max_tools
        selected_tools = selected_tools[:max_tools]
        pruned_reasons.append(f"Dropped {dropped} tool(s) to honor max_tools={max_tools}.")

    if isinstance(max_total_tokens, int) and max_total_tokens > 0:
        kept: list[dict[str, Any]] = []
        running = 0
        dropped_tokens = 0
        for tool in selected_tools:
            t_cost = estimate_tokens(tool)
            if running + t_cost <= max_total_tokens:
                kept.append(tool)
                running += t_cost
            else:
                dropped_tokens += 1
        if dropped_tokens:
            pruned_reasons.append(
                f"Dropped {dropped_tokens} tool(s) to stay within max_total_tokens={max_total_tokens}."
            )
        selected_tools = kept

    warnings.extend(pruned_reasons)
    # Deduplicate warnings while preserving order
    unique_warnings = list(dict.fromkeys(warnings))

    raw_tokens = estimate_tokens(raw_tools_for_baseline) if compact else estimate_tokens(all_tools)
    output_tokens = estimate_tokens(selected_tools)
    savings_pct = round(((raw_tokens - output_tokens) / raw_tokens) * 100, 1) if raw_tokens > 0 else 0.0

    info = spec.get("info") if isinstance(spec.get("info"), dict) else {}
    return {
        "spec_title": str(info.get("title") or "Untitled API"),
        "spec_version": spec_version,
        "base_url": _extract_base_url(spec),
        "auth_schemes": _extract_auth_schemes(spec),
        "tools": selected_tools,
        "stats": {
            "total_operations_matched": unpruned_count,
            "tools_returned": len(selected_tools),
            "tools_pruned": unpruned_count - len(selected_tools),
            "estimated_tokens_before": raw_tokens,
            "estimated_tokens_after": output_tokens,
            "token_savings_pct": max(0.0, savings_pct),
            "compact": compact,
        },
        "warnings": unique_warnings,
    }


def _find_unresolved_refs(node: Any, path: str = "$") -> list[str]:
    found: list[str] = []
    if isinstance(node, dict):
        if "$ref" in node:
            found.append(f"{path}.$ref={node['$ref']}")
        for k, v in node.items():
            found.extend(_find_unresolved_refs(v, f"{path}.{k}"))
    elif isinstance(node, list):
        for idx, item in enumerate(node):
            found.extend(_find_unresolved_refs(item, f"{path}[{idx}]"))
    return found


def validate_mcp_tools(tools: Any) -> dict[str, Any]:
    """Validate a list of MCP tool definitions and return a deterministic health score."""
    if isinstance(tools, dict) and isinstance(tools.get("tools"), list):
        tool_list = tools["tools"]
    elif isinstance(tools, list):
        tool_list = tools
    else:
        raise ValueError("Expected a list of MCP tools or an object containing a 'tools' list.")

    errors: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    seen_names: set[str] = set()

    for idx, tool in enumerate(tool_list):
        if not isinstance(tool, dict):
            errors.append({"tool": f"index[{idx}]", "issue": "Tool entry must be an object."})
            continue

        name = tool.get("name")
        label = str(name) if name is not None else f"index[{idx}]"

        if not isinstance(name, str) or not MCP_TOOL_NAME_RE.match(name):
            errors.append({
                "tool": label,
                "issue": "Tool name must match ^[a-zA-Z0-9_-]{1,64}$ for MCP compatibility.",
            })
        elif name in seen_names:
            errors.append({"tool": name, "issue": f"Duplicate tool name '{name}'."})
        else:
            seen_names.add(name)

        desc = tool.get("description")
        if not isinstance(desc, str) or not desc.strip():
            warnings.append({"tool": label, "issue": "Missing description; LLMs choose tools less reliably."})
        elif len(desc) > 500:
            warnings.append({"tool": label, "issue": f"Description is {len(desc)} chars; consider compacting."})

        schema = tool.get("inputSchema")
        if not isinstance(schema, dict):
            errors.append({"tool": label, "issue": "Missing or non-object 'inputSchema'."})
            continue

        if schema.get("type") != "object":
            errors.append({"tool": label, "issue": "inputSchema.type must be 'object'."})

        props = schema.get("properties")
        if props is not None and not isinstance(props, dict):
            errors.append({"tool": label, "issue": "inputSchema.properties must be an object."})
            props = {}
        props = props or {}

        req = schema.get("required")
        if req is not None:
            if not isinstance(req, list):
                errors.append({"tool": label, "issue": "inputSchema.required must be an array."})
            else:
                for key in req:
                    if key not in props:
                        errors.append({
                            "tool": label,
                            "issue": f"required field '{key}' is not defined in inputSchema.properties.",
                        })

        unresolved = _find_unresolved_refs(schema)
        if unresolved:
            errors.append({
                "tool": label,
                "issue": f"Unresolved $ref pointer(s) found: {', '.join(unresolved[:3])}",
            })

        tool_tokens = estimate_tokens(tool)
        if tool_tokens > 800:
            warnings.append({
                "tool": label,
                "issue": f"Large tool schema (~{tool_tokens} tokens); consider compact pruning.",
            })

    total_tokens = estimate_tokens(tool_list)
    if total_tokens > 8000:
        warnings.append({
            "tool": "*",
            "issue": f"Combined toolset is ~{total_tokens} tokens; consider filtering by tag or max_tools.",
        })

    score = max(0, 100 - len(errors) * 20 - len(warnings) * 5)
    return {
        "valid": len(errors) == 0,
        "score": score,
        "errors": errors,
        "warnings": warnings,
        "stats": {
            "tool_count": len(tool_list),
            "unique_names": len(seen_names),
            "estimated_total_tokens": total_tokens,
            "error_count": len(errors),
            "warning_count": len(warnings),
        },
    }


def analyze_openapi_spec(raw_spec: Any, fmt: str = "auto") -> dict[str, Any]:
    """Analyze an OpenAPI/Swagger spec for MCP readiness and token savings potential."""
    full_result = convert_openapi_to_mcp(raw_spec, fmt=fmt, options={"compact": False})
    compact_result = convert_openapi_to_mcp(raw_spec, fmt=fmt, options={"compact": True, "include_bindings": False})
    validation = validate_mcp_tools(full_result["tools"])

    tokens_full = full_result["stats"]["estimated_tokens_after"]
    tokens_compact = compact_result["stats"]["estimated_tokens_after"]
    savings_pct = round(((tokens_full - tokens_compact) / tokens_full) * 100, 1) if tokens_full > 0 else 0.0

    spec = parse_spec(raw_spec, fmt=fmt)
    raw_refs = _find_unresolved_refs(spec.get("paths") or {})

    recommendations: list[str] = []
    if savings_pct >= 15:
        recommendations.append(f"Enable compact=true to save ~{savings_pct}% prompt tokens.")
    if len(full_result["tools"]) > 15:
        recommendations.append("Filter by tags or set max_tools=10..15 so agents pick tools accurately.")
    if raw_refs:
        recommendations.append(f"Converter automatically resolves {len(raw_refs)} $ref pointer(s) inside paths.")
    if not full_result["auth_schemes"]:
        recommendations.append("No securitySchemes declared; confirm whether endpoints require API keys.")

    return {
        "spec_title": full_result["spec_title"],
        "spec_version": full_result["spec_version"],
        "base_url": full_result["base_url"],
        "auth_schemes": full_result["auth_schemes"],
        "operation_count": len(full_result["tools"]),
        "refs_in_paths": len(raw_refs),
        "estimated_tokens_full": tokens_full,
        "estimated_tokens_compact": tokens_compact,
        "potential_token_savings_pct": max(0.0, savings_pct),
        "mcp_validation_score": validation["score"],
        "mcp_valid": validation["valid"],
        "warnings": full_result["warnings"],
        "recommendations": recommendations,
    }
