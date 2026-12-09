"""API keys and per-tenant rate limits."""
from __future__ import annotations

import hmac
import time
from dataclasses import dataclass

from fastapi import HTTPException, Request

from .policy import Policy
from .store import Store


@dataclass
class Tenant:
    id: str
    name: str
    policy: Policy
    openai_key_env: str | None
    anthropic_key_env: str | None


def bearer(request: Request) -> str | None:
    h = request.headers.get("authorization", "")
    if h.lower().startswith("bearer "):
        return h[7:].strip()
    return request.headers.get("x-api-key")  # Anthropic SDKs send the key here


def load_tenant(store: Store, key: str | None) -> Tenant:
    if not key:
        raise HTTPException(401, "missing guard API key")
    row = store.tenant_for_key(key)
    if not row:
        raise HTTPException(401, "unknown or revoked guard API key")
    policy = Policy.from_yaml(row["policy_yaml"]) if row["policy_yaml"] else Policy()
    return Tenant(row["id"], row["name"], policy, row["openai_key_env"], row["anthropic_key_env"])


def require_admin(request: Request, admin_token: str | None) -> None:
    given = bearer(request) or ""
    if not admin_token or not hmac.compare_digest(given, admin_token):
        raise HTTPException(403, "admin token required")


class RateLimiter:
    """Token bucket per tenant, refilled every second. In-memory: one process per bucket set."""

    def __init__(self) -> None:
        self._buckets: dict[str, tuple[float, float]] = {}

    def allow(self, tenant_id: str, rpm: int) -> bool:
        cap = float(rpm)
        tokens, last = self._buckets.get(tenant_id, (cap, time.monotonic()))
        now = time.monotonic()
        tokens = min(cap, tokens + (now - last) * cap / 60.0)
        if tokens < 1:
            self._buckets[tenant_id] = (tokens, now)
            return False
        self._buckets[tenant_id] = (tokens - 1, now)
        return True
