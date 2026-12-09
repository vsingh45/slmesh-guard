"""Forward checked requests to the real model provider with the customer's own key."""
from __future__ import annotations

import os

import httpx
from fastapi import HTTPException, Request

from .auth import Tenant

_PASS_HEADERS = {"anthropic-version", "anthropic-beta", "openai-organization", "openai-project"}


def provider_key(request: Request, tenant: Tenant, provider: str, stored: str | None = None) -> str:
    """Which key to call the provider with, in order: the request's X-Upstream-Authorization header,
    the tenant's encrypted stored key, then the tenant's environment variable (legacy)."""
    given = request.headers.get("x-upstream-authorization", "")
    if given:
        return given[7:].strip() if given.lower().startswith("bearer ") else given.strip()
    if stored:
        return stored
    env_name = tenant.openai_key_env if provider == "openai" else tenant.anthropic_key_env
    key = os.environ.get(env_name or "", "")
    if not key:
        raise HTTPException(400, f"no {provider} key: store one in Setup, or send X-Upstream-Authorization")
    return key


def upstream_headers(request: Request, provider: str, key: str) -> dict[str, str]:
    headers = {k: v for k, v in request.headers.items() if k.lower() in _PASS_HEADERS}
    if provider == "openai":
        headers["authorization"] = f"Bearer {key}"
    else:
        headers["x-api-key"] = key
        headers.setdefault("anthropic-version", "2023-06-01")
    return headers


async def forward(client: httpx.AsyncClient, request: Request, url: str, body: dict, provider: str, key: str,
                  timeout: float) -> dict:
    headers = {k: v for k, v in request.headers.items() if k.lower() in _PASS_HEADERS}
    if provider == "openai":
        headers["authorization"] = f"Bearer {key}"
    else:
        headers["x-api-key"] = key
        headers.setdefault("anthropic-version", "2023-06-01")
    upstream_body = {**body, "stream": False}
    try:
        r = await client.post(url, json=upstream_body, headers=headers, timeout=timeout)
    except httpx.HTTPError as e:
        raise HTTPException(502, f"upstream error: {e}") from e
    if r.status_code >= 400:
        raise HTTPException(r.status_code, r.json() if r.headers.get("content-type", "").startswith("application/json") else r.text)
    return r.json()
