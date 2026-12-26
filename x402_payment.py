"""Lightweight x402 payment middleware for the OpenAPI to MCP Converter API.

Disabled by default (X402_ENABLED=false). Discovery endpoints (/llms.txt,
/robots.txt, /.well-known/agent.json, /health, /v1/health, /docs, /openapi.json)
always remain public.
"""

from __future__ import annotations

import hmac
import os
from typing import Any, Awaitable, Callable, Optional

import httpx
from fastapi import Request
from fastapi.responses import JSONResponse

PAYMENT_HEADER = "X-PAYMENT"
PAYMENT_QUERY_PARAM = "x402_token"
PROTECTED_PREFIX = "/v1/"
PUBLIC_PATHS = {
    "/health",
    "/v1/health",
    "/docs",
    "/redoc",
    "/openapi.json",
    "/llms.txt",
    "/robots.txt",
    "/.well-known/agent.json",
    "/.well-known/agent-card.json",
    "/docs/oauth2-redirect",
    "/favicon.ico",
}


def _env_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


def is_x402_enabled() -> bool:
    return _env_bool("X402_ENABLED", False)


def _is_public_path(path: str) -> bool:
    if path in PUBLIC_PATHS:
        return True
    return path.startswith("/docs/") or path.startswith("/redoc/")


def _extract_token(request: Request) -> Optional[str]:
    token = request.headers.get(PAYMENT_HEADER)
    if token:
        return token.strip()
    token = request.query_params.get(PAYMENT_QUERY_PARAM)
    if token:
        return token.strip()
    return None


def _payment_requirements(request: Request) -> dict[str, Any]:
    asset = os.getenv("X402_ASSET", "USDC")
    return {
        "scheme": "exact",
        "network": os.getenv("X402_NETWORK", "base-sepolia"),
        "maxAmountRequired": os.getenv("X402_PRICE", "1000"),
        "resource": str(request.url),
        "description": "OpenAPI to MCP Converter API call",
        "mimeType": "application/json",
        "payTo": os.getenv("X402_PAY_TO", ""),
        "maxTimeoutSeconds": _env_int("X402_TIMEOUT", 60),
        "asset": asset,
        "extra": {"name": asset, "version": "2"},
    }


def payment_required_response(request: Request) -> JSONResponse:
    return JSONResponse(
        status_code=402,
        content={
            "error": "payment_required",
            "message": "Payment required to access this resource.",
            "x402Version": 1,
            "accepts": [_payment_requirements(request)],
        },
        headers={"WWW-Authenticate": "X402"},
    )


async def _validate_with_provider(token: str, request: Request) -> bool:
    provider_url = os.getenv("X402_PROVIDER_URL", "").strip()
    if not provider_url:
        return False
    url = (
        provider_url
        if provider_url.rstrip("/").endswith("/verify")
        else provider_url.rstrip("/") + "/verify"
    )
    headers = {"Content-Type": "application/json"}
    api_key = os.getenv("X402_PROVIDER_API_KEY", "").strip()
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    payload = {
        "token": token,
        "payment_token": token,
        "resource": str(request.url),
        "method": request.method,
        "network": os.getenv("X402_NETWORK", "base-sepolia"),
        "amount": os.getenv("X402_PRICE", "1000"),
    }
    timeout = _env_float("X402_PROVIDER_TIMEOUT", 2.0)
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(url, json=payload, headers=headers)
    except (httpx.HTTPError, ValueError):
        return False

    if resp.status_code != 200:
        return False
    try:
        data = resp.json()
    except ValueError:
        return False
    if not isinstance(data, dict):
        return False

    for key in ("valid", "isValid", "verified", "success"):
        value = data.get(key)
        if value is True or str(value).lower() in {"true", "1", "yes"}:
            return True
    return str(data.get("status", "")).lower() in {"valid", "verified", "success", "ok"}


async def validate_payment_token(token: str, request: Request) -> bool:
    if not token:
        return False
    if os.getenv("X402_PROVIDER_URL", "").strip():
        return await _validate_with_provider(token, request)
    expected = os.getenv("X402_TEST_TOKEN", "")
    if expected:
        return hmac.compare_digest(token, expected)
    return False


async def x402_middleware(
    request: Request,
    call_next: Callable[[Request], Awaitable[Any]],
) -> Any:
    if not is_x402_enabled():
        return await call_next(request)
    if request.method == "OPTIONS" or _is_public_path(request.url.path):
        return await call_next(request)
    if not request.url.path.startswith(PROTECTED_PREFIX):
        return await call_next(request)
    token = _extract_token(request)
    if token and await validate_payment_token(token, request):
        return await call_next(request)
    return payment_required_response(request)
