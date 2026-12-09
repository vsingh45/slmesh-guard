"""SLMesh Guard gateway.

Customers point their OpenAI or Anthropic SDK at this service. Every new user message,
tool output, tool call and answer is checked by SLMesh, then the tenant's policy decides
what passes.
"""
from __future__ import annotations

import time
from typing import Any, Literal

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel

from .adapters import anthropic_format, openai_format
from .auth import RateLimiter, Tenant, bearer, load_tenant, require_admin
from .config import Settings
from .models import Action, Stage, ToolInfo
from .pipeline import Guard, RequestContext, summarize
from .policy import Policy
from .slmesh_client import GuardBackend, LocalRulesBackend, SLMeshHTTPClient
from .store import Store, new_id
from .upstream import forward, provider_key

RANGES = {"24h": 24, "7d": 24 * 7, "30d": 24 * 30}


class NewTenant(BaseModel):
    name: str
    policy_yaml: str = ""
    openai_key_env: str | None = None
    anthropic_key_env: str | None = None
    training_opt_in: bool = False


class Feedback(BaseModel):
    verdict: Literal["false_alarm", "missed", "correct"]


class DirectCheck(BaseModel):
    stage: Stage
    text: str = ""
    tool: ToolInfo | None = None


def create_app(settings: Settings | None = None, backend: GuardBackend | None = None,
               upstream_client: httpx.AsyncClient | None = None, store: Store | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    store = store or Store(settings.db_path)
    http = upstream_client or httpx.AsyncClient()
    if backend is None:
        backend = SLMeshHTTPClient(settings.slmesh_url, settings.slmesh_token) if settings.slmesh_url else LocalRulesBackend()
    guard = Guard(backend, store)
    limiter = RateLimiter()
    app = FastAPI(title="SLMesh Guard", version="0.1.0")
    app.state.store = store

    def tenant_of(request: Request) -> Tenant:
        t = load_tenant(store, bearer(request))
        if not limiter.allow(t.id, t.policy.rate_limit_rpm):
            raise HTTPException(429, "rate limit reached for this workspace")
        return t

    def context(request: Request, t: Tenant) -> RequestContext:
        approved = [h.strip() for h in request.headers.get("x-guard-approved-hold", "").split(",") if h.strip()]
        return RequestContext(tenant_id=t.id, request_id=new_id("req"), policy=t.policy,
                              agent=request.headers.get("x-guard-agent"), approved_holds=approved)

    def headers_for(ctx: RequestContext) -> dict[str, str]:
        return {"x-guard-request-id": ctx.request_id, "x-guard-action": ctx.worst.value}

    health_cache: dict[str, Any] = {"at": 0.0, "value": None}

    async def backend_health() -> dict | None:
        """Probe SLMesh /v1/health, cached for a few seconds so dashboards can poll it."""
        if time.monotonic() - health_cache["at"] > 5:
            probe = getattr(backend, "health", None)
            health_cache["value"] = await probe() if probe else None
            health_cache["at"] = time.monotonic()
        return health_cache["value"]

    @app.get("/health")
    async def health() -> dict[str, Any]:
        """Liveness of the gateway itself. Deliberately independent of SLMesh (fail_mode handles that)."""
        return {"status": "ok", "backend": type(backend).__name__}

    # ---- proxy: OpenAI format ---------------------------------------------

    @app.post("/v1/chat/completions")
    async def chat_completions(request: Request):
        t = tenant_of(request)
        body = await request.json()
        ctx = context(request, t)
        body, blocked = await openai_format.guard_request(guard, ctx, body)
        if blocked:
            if t.policy.on_block == "error":
                return JSONResponse({"error": {"type": "guard_blocked", "message": blocked}}, 403, headers=headers_for(ctx))
            data = openai_format.blocked_completion(body, blocked, ctx.request_id)
        else:
            key = provider_key(request, t, "openai")
            data = await forward(http, request, f"{settings.openai_base_url}/v1/chat/completions", body, "openai", key,
                                 settings.upstream_timeout_s)
            data = await openai_format.guard_response(guard, ctx, data)
        if body.get("stream"):
            return StreamingResponse(openai_format.as_sse(data), media_type="text/event-stream", headers=headers_for(ctx))
        return JSONResponse(data, headers=headers_for(ctx))

    # ---- proxy: Anthropic format ------------------------------------------

    @app.post("/v1/messages")
    async def messages(request: Request):
        t = tenant_of(request)
        body = await request.json()
        ctx = context(request, t)
        body, blocked = await anthropic_format.guard_request(guard, ctx, body)
        if blocked:
            if t.policy.on_block == "error":
                return JSONResponse({"type": "error", "error": {"type": "guard_blocked", "message": blocked}}, 403,
                                    headers=headers_for(ctx))
            data = anthropic_format.blocked_message(body, blocked, ctx.request_id)
        else:
            key = provider_key(request, t, "anthropic")
            data = await forward(http, request, f"{settings.anthropic_base_url}/v1/messages", body, "anthropic", key,
                                 settings.upstream_timeout_s)
            data = await anthropic_format.guard_response(guard, ctx, data)
        if body.get("stream"):
            return StreamingResponse(anthropic_format.as_sse(data), media_type="text/event-stream", headers=headers_for(ctx))
        return JSONResponse(data, headers=headers_for(ctx))

    # ---- direct check (custom frameworks, SDK.check) -----------------------

    @app.post("/v1/guard/check")
    async def direct_check(request: Request, req: DirectCheck):
        t = tenant_of(request)
        ctx = context(request, t)
        res = await guard.check(ctx, req.stage, req.text, req.tool)
        d = res.decision
        return {"request_id": ctx.request_id, "action": d.action.value, "text": res.text, "reasons": d.reasons,
                "node": d.node, "probability": d.probability, "latency_ms": d.latency_ms,
                "event_id": d.event_id, "hold_id": d.hold_id, "guard_available": d.guard_available}

    # ---- dashboard API ---------------------------------------------------

    @app.get("/v1/events")
    async def events(request: Request, action: str | None = None, limit: int = 50):
        t = tenant_of(request)
        return store.list_events(t.id, action, limit)

    @app.get("/v1/events/{event_id}")
    async def event_detail(request: Request, event_id: str):
        ev = store.get_event(tenant_of(request).id, event_id)
        if not ev:
            raise HTTPException(404, "event not found")
        return ev

    @app.get("/v1/guard/model")
    async def guard_model(request: Request, range: str = "24h"):
        t = tenant_of(request)
        if range not in RANGES:
            raise HTTPException(400, "range must be 24h, 7d or 30d")
        st = store.stats(t.id, RANGES[range])
        total = sum(st["by_node"].values())
        health = await backend_health()
        return {"backend": "slmesh" if hasattr(backend, "base_url") else "local-rules",
                "healthy": health is not None, "live_version": (health or {}).get("model_version"),
                "range": range, "checks_by_node": st["by_node"],
                "node_share": {n: round(c / total, 4) for n, c in st["by_node"].items()} if total else {},
                "by_model_version": st["by_model_version"], "unavailable": st["unavailable"],
                "escalations_today": store.escalations_today(t.id), "escalation_daily_cap": t.policy.escalation_daily_cap}

    @app.post("/v1/events/{event_id}/feedback")
    async def feedback(request: Request, event_id: str, fb: Feedback):
        t = tenant_of(request)
        ev = store.get_event(t.id, event_id)
        if not ev:
            raise HTTPException(404, "event not found")
        return {"label_id": store.add_feedback(t.id, ev, fb.verdict), "status": "pending review"}

    @app.get("/v1/stats")
    async def stats(request: Request, range: str = "24h"):
        t = tenant_of(request)
        if range not in RANGES:
            raise HTTPException(400, "range must be 24h, 7d or 30d")
        out = store.stats(t.id, RANGES[range])
        out["escalations_today"] = store.escalations_today(t.id)
        out["escalation_daily_cap"] = t.policy.escalation_daily_cap
        return out

    @app.get("/v1/holds")
    async def holds(request: Request, status: str = "pending"):
        return store.list_holds(tenant_of(request).id, status)

    @app.post("/v1/holds/{hold_id}/{decision}")
    async def decide_hold(request: Request, hold_id: str, decision: Literal["approve", "reject"]):
        t = tenant_of(request)
        by = request.headers.get("x-guard-user", "dashboard user")
        ok = store.decide_hold(t.id, hold_id, "approved" if decision == "approve" else "rejected", by)
        if not ok:
            raise HTTPException(409, "hold not found or already decided")
        return {"hold_id": hold_id, "status": "approved" if decision == "approve" else "rejected",
                "retry_with_header": {"X-Guard-Approved-Hold": hold_id} if decision == "approve" else None}

    @app.get("/v1/labels")
    async def labels(request: Request, status: str = "pending"):
        return store.list_labels(tenant_of(request).id, status)

    @app.post("/v1/labels/{label_id}/{decision}")
    async def review_label(request: Request, label_id: str, decision: Literal["approve", "reject"]):
        t = tenant_of(request)
        if not store.review_label(t.id, label_id, decision == "approve", request.headers.get("x-guard-user", "dashboard user")):
            raise HTTPException(409, "label not found or already reviewed")
        return {"label_id": label_id, "status": "approved" if decision == "approve" else "rejected"}

    @app.get("/v1/policy")
    async def get_policy(request: Request):
        t = tenant_of(request)
        return t.policy.model_dump(mode="json")

    @app.put("/v1/policy")
    async def put_policy(request: Request):
        t = tenant_of(request)
        text = (await request.body()).decode()
        try:
            Policy.from_yaml(text)
        except Exception as e:  # noqa: BLE001 - report any parse or validation error to the user
            raise HTTPException(422, f"policy not valid: {e}") from e
        store.set_policy(t.id, text)
        return {"status": "saved"}

    # ---- admin ---------------------------------------------------------------

    @app.post("/admin/tenants")
    async def create_tenant(request: Request, nt: NewTenant):
        require_admin(request, settings.admin_token)
        if nt.policy_yaml:
            Policy.from_yaml(nt.policy_yaml)
        tid = store.create_tenant(nt.name, nt.policy_yaml, nt.openai_key_env, nt.anthropic_key_env, nt.training_opt_in)
        return {"tenant_id": tid, "api_key": store.create_api_key(tid)}

    @app.post("/admin/tenants/{tenant_id}/keys")
    async def new_key(request: Request, tenant_id: str):
        require_admin(request, settings.admin_token)
        if not store.get_tenant(tenant_id):
            raise HTTPException(404, "tenant not found")
        return {"api_key": store.create_api_key(tenant_id)}

    @app.get("/v1/labels/export")
    async def export_labels(request: Request, since: str | None = None):
        require_admin(request, settings.admin_token)
        return store.export_labels(since)

    return app


app = None  # set by `uvicorn guard.app:build --factory`


def build() -> FastAPI:
    return create_app()
