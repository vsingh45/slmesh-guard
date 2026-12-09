"""API keys and per-tenant rate limits."""
from __future__ import annotations

import hmac
import logging
import threading
import time
from dataclasses import dataclass

from fastapi import HTTPException, Request

from .policy import Policy
from .store import Store

ROLE_RANK = {"agent": 0, "viewer": 1, "reviewer": 2, "owner": 3}
SESSION_COOKIE = "sg_session"


@dataclass
class Tenant:
    id: str
    name: str
    policy: Policy
    openai_key_env: str | None
    anthropic_key_env: str | None
    role: str = "agent"          # agent (API key: proxy only) | viewer | reviewer | owner
    actor: str = "unknown"       # who is acting, for the audit log: user:<email> or api-key:<prefix>
    user_id: str | None = None


def bearer(request: Request) -> str | None:
    h = request.headers.get("authorization", "")
    if h.lower().startswith("bearer "):
        return h[7:].strip()
    return request.headers.get("x-api-key")  # Anthropic SDKs send the key here


def load_tenant(store: Store, request: Request, api_key_role: str = "agent") -> Tenant:
    """Who is calling and as what. An API key is for agents (role `agent`, or `owner` if the deployment opts
    into the old v0.x behaviour). A dashboard session (cookie or `gs_` bearer token) carries the user's role in
    that workspace, read fresh on every call so a demotion applies at once."""
    token, from_cookie = bearer(request), False
    row: dict | None
    if not token:
        token, from_cookie = request.cookies.get(SESSION_COOKIE), True
    if not token:
        raise HTTPException(401, "missing guard API key or session")
    if token.startswith("gs_"):
        if from_cookie and request.method not in ("GET", "HEAD") and request.headers.get("x-requested-with") != "guard-dashboard":
            raise HTTPException(403, "missing X-Requested-With header")  # CSRF guard for cookie sessions
        sess = store.session(token)
        if not sess:
            raise HTTPException(401, "session expired or invalid; sign in again")
        row = store.get_tenant(sess["tenant_id"])
        if row is None:
            raise HTTPException(401, "workspace no longer exists")
        role, actor, uid = sess["role"], f"user:{sess['email']}", sess["user_id"]
    else:
        row = store.tenant_for_key(token)
        if not row:
            raise HTTPException(401, "unknown or revoked guard API key")
        role, actor, uid = api_key_role, f"api-key:{token[:10]}", None
    assert row is not None
    policy = Policy.from_yaml(row["policy_yaml"]) if row["policy_yaml"] else Policy()
    return Tenant(row["id"], row["name"], policy, row["openai_key_env"], row["anthropic_key_env"], role, actor, uid)


def require_role(t: Tenant, minimum: str) -> None:
    if ROLE_RANK.get(t.role, -1) < ROLE_RANK[minimum]:
        need = {"viewer": "any signed-in user", "reviewer": "a reviewer or owner", "owner": "a workspace owner"}.get(minimum, minimum)
        raise HTTPException(403, f"this needs {need}; you are signed in as {t.role if t.role != 'agent' else 'an API key'}")


def require_admin(request: Request, admin_token: str | None) -> None:
    given = bearer(request) or ""
    if not admin_token or not hmac.compare_digest(given, admin_token):
        raise HTTPException(403, "admin token required")


log = logging.getLogger("guard.ratelimit")

_BUCKET_LUA = """
local t = redis.call('HMGET', KEYS[1], 'tokens', 'ts')
local cap, rate, now = tonumber(ARGV[1]), tonumber(ARGV[2]), tonumber(ARGV[3])
local tokens, ts = tonumber(t[1]), tonumber(t[2])
if tokens == nil then tokens = cap; ts = now end
tokens = math.min(cap, tokens + (now - ts) * rate)
local ok = 0
if tokens >= 1 then tokens = tokens - 1; ok = 1 end
redis.call('HSET', KEYS[1], 'tokens', tokens, 'ts', now)
redis.call('PEXPIRE', KEYS[1], 120000)
return ok
"""


class RateLimiter:
    """Token bucket per tenant. With a Redis URL the bucket is shared by every gateway replica;
    without one (or if Redis is unreachable) each process keeps its own, so Redis trouble never takes the gateway down."""

    def __init__(self, redis_url: str | None = None, client=None) -> None:  # noqa: ANN001
        self._buckets: dict[str, tuple[float, float]] = {}
        self._lock = threading.Lock()  # allow() runs in worker threads
        self._redis = client
        if client is None and redis_url:
            import redis
            self._redis = redis.Redis.from_url(redis_url, socket_timeout=0.2, socket_connect_timeout=0.2)
        self._script = self._redis.register_script(_BUCKET_LUA) if self._redis is not None and hasattr(self._redis, "register_script") else None

    def allow(self, tenant_id: str, rpm: int) -> bool:
        if self._script is not None:
            try:
                return bool(self._script(keys=[f"guard:rl:{tenant_id}"], args=[rpm, rpm / 60000.0, int(time.time() * 1000)]))
            except Exception as e:  # noqa: BLE001 - fall back rather than fail requests
                log.warning("redis rate limiter unavailable, using in-process bucket: %s", e)
        return self._local(tenant_id, rpm)

    def _local(self, tenant_id: str, rpm: int) -> bool:
        with self._lock:
            return self._take(tenant_id, rpm)

    def _take(self, tenant_id: str, rpm: int) -> bool:
        cap = float(rpm)
        tokens, last = self._buckets.get(tenant_id, (cap, time.monotonic()))
        now = time.monotonic()
        tokens = min(cap, tokens + (now - last) * cap / 60.0)
        if tokens < 1:
            self._buckets[tenant_id] = (tokens, now)
            return False
        self._buckets[tenant_id] = (tokens - 1, now)
        return True
