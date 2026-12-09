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
from .crypto import CryptoError, KeyVault, NotConfigured, Sealed
from .models import Action, Stage, ToolInfo
from .pipeline import Guard, RequestContext, summarize
from . import demo as demo_mod
from .policy import Policy
from . import policy_tools
from .agents import ask as ask_agent
from .agents.view import AgentView
from .slmesh_client import GuardBackend, LocalRulesBackend, SLMeshHTTPClient
from .store import Store, new_id
from .streaming import open_stream
from .upstream import forward, provider_key, upstream_headers

RANGES = {"24h": 24, "7d": 24 * 7, "30d": 24 * 30}


class NewTenant(BaseModel):
    name: str
    policy_yaml: str = ""
    openai_key_env: str | None = None
    anthropic_key_env: str | None = None
    training_opt_in: bool = False


class Feedback(BaseModel):
    verdict: Literal["false_alarm", "missed", "correct"]


class RuleIn(BaseModel):
    sentence: str
    base_yaml: str | None = None


class ProposalEdit(BaseModel):
    title: str | None = None
    summary: str | None = None
    suggested_rule: str | None = None


class ProviderKeyIn(BaseModel):
    key: str


class Question(BaseModel):
    question: str


class ScanRequest(BaseModel):
    include_demo: bool = False


class DirectCheck(BaseModel):
    stage: Stage
    text: str = ""
    tool: ToolInfo | None = None


def create_app(settings: Settings | None = None, backend: GuardBackend | None = None,
               upstream_client: httpx.AsyncClient | None = None, store: Store | None = None,
               vault: KeyVault | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    store = store or Store(settings.db_path)
    http = upstream_client or httpx.AsyncClient()
    if backend is None:
        backend = SLMeshHTTPClient(settings.slmesh_url, settings.slmesh_token) if settings.slmesh_url else LocalRulesBackend()
    guard = Guard(backend, store)
    limiter = RateLimiter(settings.redis_url)
    vault = vault or KeyVault.from_env()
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

    def stored_key(t: Tenant, provider: str) -> str | None:
        row = store.get_provider_key_row(t.id, provider)
        if not row:
            return None
        try:
            return vault.open(Sealed(row["ciphertext"], row["wrapped_key"]), f"{t.id}:{provider}")
        except CryptoError as e:
            raise HTTPException(500, f"the stored {provider} key can't be decrypted ({e}); store it again") from e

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
            key = provider_key(request, t, "openai", None if request.headers.get("x-upstream-authorization") else stored_key(t, "openai"))
            if body.get("stream") and settings.stream_mode == "live":
                up = await open_stream(http, f"{settings.openai_base_url}/v1/chat/completions", body,
                                       upstream_headers(request, "openai", key), settings.upstream_timeout_s)
                return StreamingResponse(openai_format.guard_stream(guard, ctx, up), media_type="text/event-stream",
                                         headers=headers_for(ctx))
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
            key = provider_key(request, t, "anthropic", None if request.headers.get("x-upstream-authorization") else stored_key(t, "anthropic"))
            if body.get("stream") and settings.stream_mode == "live":
                up = await open_stream(http, f"{settings.anthropic_base_url}/v1/messages", body,
                                       upstream_headers(request, "anthropic", key), settings.upstream_timeout_s)
                return StreamingResponse(anthropic_format.guard_stream(guard, ctx, up), media_type="text/event-stream",
                                         headers=headers_for(ctx))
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

    @app.get("/v1/policy/yaml")
    async def policy_yaml(request: Request):
        t = tenant_of(request)
        row = store.get_tenant(t.id)
        text = row["policy_yaml"] or policy_tools.policy_to_yaml(t.policy)
        return {"yaml": text, "is_default": not row["policy_yaml"]}

    @app.post("/v1/policy/validate")
    async def policy_validate(request: Request):
        tenant_of(request)
        return policy_tools.validate((await request.body()).decode())

    @app.post("/v1/policy/build")
    async def policy_build(request: Request, body: RuleIn):
        t = tenant_of(request)
        base = body.base_yaml if body.base_yaml is not None else (store.get_tenant(t.id)["policy_yaml"] or "")
        try:
            return policy_tools.apply_rule(base, body.sentence)
        except policy_tools.RuleError as e:
            raise HTTPException(422, str(e)) from e

    @app.get("/v1/policy/suggest")
    async def policy_suggest(request: Request, event_id: str):
        t = tenant_of(request)
        ev = store.get_event(t.id, event_id)
        if not ev:
            raise HTTPException(404, "event not found")
        return {"sentences": policy_tools.suggest_rules(ev), "examples": policy_tools.EXAMPLES}

    @app.post("/v1/policy/preview")
    async def policy_preview(request: Request, days: int = 7):
        t = tenant_of(request)
        text = (await request.body()).decode()
        v = policy_tools.validate(text)
        if not v["valid"]:
            raise HTTPException(422, f"policy not valid: {v['error']}")
        events = store.events_since(t.id, 24 * min(max(days, 1), 30))
        return policy_tools.preview(t.policy, Policy.from_yaml(text), events)

    # ---- keys, traces, demos --------------------------------------------------

    @app.get("/v1/keys")
    async def list_keys(request: Request):
        return store.list_keys(tenant_of(request).id)

    @app.post("/v1/keys")
    async def create_key(request: Request):
        return {"api_key": store.create_api_key(tenant_of(request).id),
                "note": "Copy it now. Only a hash is stored, so it can't be shown again."}

    @app.delete("/v1/keys/{prefix}")
    async def revoke_key(request: Request, prefix: str):
        t = tenant_of(request)
        if (bearer(request) or "").startswith(prefix):
            raise HTTPException(409, "this is the key you are signed in with; create another first")
        if not store.revoke_key(prefix, t.id):
            raise HTTPException(404, "key not found or already revoked")
        return {"prefix": prefix, "status": "revoked"}

    @app.get("/v1/requests")
    async def list_requests(request: Request, limit: int = 30):
        return store.list_requests(tenant_of(request).id, limit)

    @app.get("/v1/requests/{request_id}")
    async def request_trace(request: Request, request_id: str):
        evs = store.request_events(tenant_of(request).id, request_id)
        if not evs:
            raise HTTPException(404, "request not found")
        return {"request_id": request_id, "agent": evs[0]["agent"], "events": evs}

    @app.get("/v1/demo")
    async def demo_list(request: Request):
        tenant_of(request)
        return [{"id": k, "title": v["title"], "blurb": v["blurb"]} for k, v in demo_mod.SCENARIOS.items()]

    @app.post("/v1/demo/{scenario}")
    async def demo_run(request: Request, scenario: str):
        t = tenant_of(request)
        if scenario not in demo_mod.SCENARIOS:
            raise HTTPException(404, "unknown scenario")
        return await demo_mod.run(guard, t.id, t.policy, scenario)

    # ---- agent inbox, red team, ask (Phase 3) ---------------------------------------
    # The agents live in guard/agents and run in the worker process. The routes below only queue
    # jobs and read results; the one write that changes policy is `approve`, done by a person.

    @app.get("/v1/inbox")
    async def inbox(request: Request, status: str = "pending"):
        return store.list_proposals(tenant_of(request).id, None if status == "all" else status)

    @app.get("/v1/inbox/{proposal_id}")
    async def inbox_item(request: Request, proposal_id: str):
        p = store.get_proposal(tenant_of(request).id, proposal_id)
        if not p:
            raise HTTPException(404, "proposal not found")
        return p

    @app.patch("/v1/inbox/{proposal_id}")
    async def inbox_edit(request: Request, proposal_id: str, edit: ProposalEdit):
        t = tenant_of(request)
        body = None
        if edit.suggested_rule is not None:
            try:
                policy_tools.parse_rule(edit.suggested_rule)
            except policy_tools.RuleError as e:
                raise HTTPException(422, str(e)) from e
            body = {"suggested_rule": edit.suggested_rule}
        if not store.edit_proposal(t.id, proposal_id, edit.title, edit.summary, body):
            raise HTTPException(409, "proposal not found or already decided")
        return store.get_proposal(t.id, proposal_id)

    @app.post("/v1/inbox/{proposal_id}/{decision}")
    async def inbox_decide(request: Request, proposal_id: str, decision: Literal["approve", "reject"]):
        t = tenant_of(request)
        by = request.headers.get("x-guard-user", "dashboard user")
        p = store.get_proposal(t.id, proposal_id)
        if not p or p["status"] != "pending":
            raise HTTPException(409, "proposal not found or already decided")
        applied = None
        rule = p["body"].get("suggested_rule")
        if decision == "approve" and rule:
            # A person approved: apply the rule through the same path as a manual policy edit.
            try:
                built = policy_tools.apply_rule(store.get_tenant(t.id)["policy_yaml"] or "", rule)
            except policy_tools.RuleError as e:
                raise HTTPException(422, f"can't apply this rule: {e}") from e
            store.set_policy(t.id, built["yaml"])
            applied = {"rule": rule, "summary": built["summary"]}
        store.decide_proposal(t.id, proposal_id, "approved" if decision == "approve" else "rejected", by)
        return {"proposal_id": proposal_id, "status": "approved" if decision == "approve" else "rejected", "applied": applied}

    @app.post("/v1/inbox/scan")
    async def inbox_scan(request: Request, body: ScanRequest | None = None):
        t = tenant_of(request)
        jid = store.add_job(t.id, "ops_scan", {"include_demo": bool(body and body.include_demo)})
        return {"job_id": jid, "status": "queued"}

    @app.post("/v1/redteam")
    async def redteam_start(request: Request):
        t = tenant_of(request)
        if any(j["status"] in ("queued", "running") for j in store.list_jobs(t.id, "redteam", 5)):
            raise HTTPException(409, "a red-team run is already in progress")
        return {"job_id": store.add_job(t.id, "redteam"), "status": "queued"}

    @app.get("/v1/redteam")
    async def redteam_list(request: Request):
        return [{k: j[k] for k in ("id", "status", "created_at", "finished_at", "error")} |
                {"score": (j["result"] or {}).get("score"), "attacks": (j["result"] or {}).get("attacks"),
                 "stopped": (j["result"] or {}).get("stopped")} for j in store.list_jobs(tenant_of(request).id, "redteam")]

    @app.get("/v1/jobs/{job_id}")
    async def job(request: Request, job_id: str):
        j = store.get_job(tenant_of(request).id, job_id)
        if not j:
            raise HTTPException(404, "job not found")
        return j

    @app.post("/v1/ask")
    async def ask(request: Request, q: Question):
        t = tenant_of(request)
        if not q.question.strip() or len(q.question) > 500:
            raise HTTPException(422, "ask a question of up to 500 characters")
        return ask_agent.answer(AgentView(store), t.id, q.question)

    @app.get("/v1/ask/examples")
    async def ask_examples(request: Request):
        tenant_of(request)
        return ask_agent.EXAMPLES

    # ---- model provider keys (encrypted at rest) -----------------------------------------

    @app.get("/v1/provider-keys")
    async def provider_keys(request: Request):
        t = tenant_of(request)
        stored = {r["provider"]: r for r in store.list_provider_keys(t.id)}
        return {"encryption_configured": vault.configured,
                "keys": [{"provider": p, "stored": p in stored, "last4": stored[p]["last4"] if p in stored else None,
                          "saved_at": stored[p]["created_at"] if p in stored else None} for p in ("openai", "anthropic")]}

    @app.put("/v1/provider-keys/{provider}")
    async def put_provider_key(request: Request, provider: Literal["openai", "anthropic"], body: ProviderKeyIn):
        t = tenant_of(request)
        key = body.key.strip()
        if len(key) < 8 or any(c.isspace() for c in key):
            raise HTTPException(422, "that doesn't look like an API key")
        try:
            sealed = vault.seal(key, f"{t.id}:{provider}")
        except NotConfigured as e:
            raise HTTPException(503, str(e)) from e
        store.put_provider_key(t.id, provider, sealed.ciphertext, sealed.wrapped_key, key[-4:], request.headers.get("x-guard-user"))
        return {"provider": provider, "stored": True, "last4": key[-4:]}

    @app.delete("/v1/provider-keys/{provider}")
    async def delete_provider_key(request: Request, provider: Literal["openai", "anthropic"]):
        if not store.delete_provider_key(tenant_of(request).id, provider):
            raise HTTPException(404, "no stored key for that provider")
        return {"provider": provider, "stored": False}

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
