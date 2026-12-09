"""SLMesh Guard gateway.

Customers point their OpenAI or Anthropic SDK at this service. Every new user message,
tool output, tool call and answer is checked by SLMesh, then the tenant's policy decides
what passes.
"""
from __future__ import annotations

import time
from collections import Counter
from typing import Any, Literal

import httpx
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from . import demo as demo_mod
from . import passwords, policy_tools
from .adapters import anthropic_format, openai_format
from .agents import ask as ask_agent
from .agents import goal as agent_goal
from .agents.view import AgentView
from .auth import SESSION_COOKIE, RateLimiter, Tenant, bearer, load_tenant, require_admin, require_role
from .config import Settings
from .crypto import CryptoError, KeyVault, NotConfigured, Sealed
from .models import Stage, ToolInfo
from .pipeline import Guard, RequestContext
from .policy import Policy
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
    owner_email: str | None = None
    owner_password: str | None = None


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


Role = Literal["viewer", "reviewer", "owner"]


class LoginIn(BaseModel):
    email: str
    password: str
    workspace: str | None = None


class SwitchIn(BaseModel):
    workspace: str


class PasswordIn(BaseModel):
    current: str
    new: str


class MemberIn(BaseModel):
    email: str
    role: Role
    password: str | None = None
    name: str | None = None


class RoleIn(BaseModel):
    role: Role


class DataSettingsIn(BaseModel):
    training_opt_in: bool | None = None
    retention_days: int | None = None


class DeleteDataIn(BaseModel):
    confirm: str                      # must equal the workspace name
    everything: bool = False          # also keys, members, policy and the workspace itself


class AgentSettingsIn(BaseModel):
    enabled: bool | None = None
    provider: Literal["openai", "anthropic"] | None = None
    model: str | None = Field(default=None, max_length=80)
    runs_per_day: int | None = Field(default=None, ge=1, le=500)
    tokens_per_day: int | None = Field(default=None, ge=1000, le=5_000_000)


class GoalIn(BaseModel):
    goal: str = Field(min_length=3, max_length=600)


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
    app.state.vault = vault

    def tenant_of(request: Request, role: str = "owner") -> Tenant:
        """Authenticate and require at least `role`. The default is the strictest, so a new route is locked until opened up."""
        t = load_tenant(store, request, settings.api_key_role)
        require_role(t, role)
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

    def audit(t: Tenant, action: str, target: str | None = None, **detail: Any) -> None:
        store.add_audit(t.id, t.actor, action, target, detail)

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
        t = await run_in_threadpool(tenant_of, request, "agent")
        body = await request.json()
        ctx = context(request, t)
        body, blocked = await openai_format.guard_request(guard, ctx, body)
        if blocked:
            if t.policy.on_block == "error":
                return JSONResponse({"error": {"type": "guard_blocked", "message": blocked}}, 403, headers=headers_for(ctx))
            data = openai_format.blocked_completion(body, blocked, ctx.request_id)
        else:
            key = provider_key(request, t, "openai", None if request.headers.get("x-upstream-authorization") else await run_in_threadpool(stored_key, t, "openai"))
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
        t = await run_in_threadpool(tenant_of, request, "agent")
        body = await request.json()
        ctx = context(request, t)
        body, blocked = await anthropic_format.guard_request(guard, ctx, body)
        if blocked:
            if t.policy.on_block == "error":
                return JSONResponse({"type": "error", "error": {"type": "guard_blocked", "message": blocked}}, 403,
                                    headers=headers_for(ctx))
            data = anthropic_format.blocked_message(body, blocked, ctx.request_id)
        else:
            key = provider_key(request, t, "anthropic", None if request.headers.get("x-upstream-authorization") else await run_in_threadpool(stored_key, t, "anthropic"))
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
        t = tenant_of(request, "agent")
        ctx = context(request, t)
        res = await guard.check(ctx, req.stage, req.text, req.tool)
        d = res.decision
        return {"request_id": ctx.request_id, "action": d.action.value, "text": res.text, "reasons": d.reasons,
                "node": d.node, "probability": d.probability, "latency_ms": d.latency_ms,
                "event_id": d.event_id, "hold_id": d.hold_id, "guard_available": d.guard_available}

    # ---- dashboard API ---------------------------------------------------

    @app.get("/v1/events")
    async def events(request: Request, action: str | None = None, limit: int = 50):
        t = tenant_of(request, "viewer")
        return store.list_events(t.id, action, limit)

    @app.get("/v1/events/{event_id}")
    async def event_detail(request: Request, event_id: str):
        ev = store.get_event(tenant_of(request, "viewer").id, event_id)
        if not ev:
            raise HTTPException(404, "event not found")
        return ev

    @app.get("/v1/guard/model")
    async def guard_model(request: Request, range: str = "24h"):
        t = tenant_of(request, "viewer")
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
        t = tenant_of(request, "reviewer")
        ev = store.get_event(t.id, event_id)
        if not ev:
            raise HTTPException(404, "event not found")
        return {"label_id": store.add_feedback(t.id, ev, fb.verdict), "status": "pending review"}

    @app.get("/v1/stats")
    async def stats(request: Request, range: str = "24h"):
        t = tenant_of(request, "viewer")
        if range not in RANGES:
            raise HTTPException(400, "range must be 24h, 7d or 30d")
        out = store.stats(t.id, RANGES[range])
        out["escalations_today"] = store.escalations_today(t.id)
        out["escalation_daily_cap"] = t.policy.escalation_daily_cap
        return out

    @app.get("/v1/holds")
    async def holds(request: Request, status: str = "pending"):
        return store.list_holds(tenant_of(request, "viewer").id, status)

    @app.post("/v1/holds/{hold_id}/{decision}")
    async def decide_hold(request: Request, hold_id: str, decision: Literal["approve", "reject"]):
        t = tenant_of(request, "reviewer")
        ok = store.decide_hold(t.id, hold_id, "approved" if decision == "approve" else "rejected", t.actor)
        if not ok:
            raise HTTPException(409, "hold not found or already decided")
        audit(t, f"hold.{decision}", hold_id)
        return {"hold_id": hold_id, "status": "approved" if decision == "approve" else "rejected",
                "retry_with_header": {"X-Guard-Approved-Hold": hold_id} if decision == "approve" else None}

    @app.get("/v1/labels")
    async def labels(request: Request, status: str = "pending"):
        return store.list_labels(tenant_of(request, "viewer").id, status)

    @app.post("/v1/labels/{label_id}/{decision}")
    async def review_label(request: Request, label_id: str, decision: Literal["approve", "reject"]):
        t = tenant_of(request, "reviewer")
        if not store.review_label(t.id, label_id, decision == "approve", t.actor):
            raise HTTPException(409, "label not found or already reviewed")
        audit(t, f"label.{decision}", label_id)
        return {"label_id": label_id, "status": "approved" if decision == "approve" else "rejected"}

    @app.get("/v1/policy")
    async def get_policy(request: Request):
        t = tenant_of(request, "viewer")
        return t.policy.model_dump(mode="json")

    @app.put("/v1/policy")
    async def put_policy(request: Request):
        t = tenant_of(request, "owner")
        text = (await request.body()).decode()
        try:
            Policy.from_yaml(text)
        except Exception as e:  # noqa: BLE001 - report any parse or validation error to the user
            raise HTTPException(422, f"policy not valid: {e}") from e
        store.set_policy(t.id, text)
        audit(t, "policy.update", detail_len=len(text))
        return {"status": "saved"}

    @app.get("/v1/policy/yaml")
    async def policy_yaml(request: Request):
        t = tenant_of(request, "viewer")
        row = store.tenant(t.id)
        text = row["policy_yaml"] or policy_tools.policy_to_yaml(t.policy)
        return {"yaml": text, "is_default": not row["policy_yaml"]}

    @app.post("/v1/policy/validate")
    async def policy_validate(request: Request):
        tenant_of(request, "viewer")
        return policy_tools.validate((await request.body()).decode())

    @app.post("/v1/policy/build")
    async def policy_build(request: Request, body: RuleIn):
        t = tenant_of(request, "viewer")
        base = body.base_yaml if body.base_yaml is not None else (store.tenant(t.id)["policy_yaml"] or "")
        try:
            return policy_tools.apply_rule(base, body.sentence)
        except policy_tools.RuleError as e:
            raise HTTPException(422, str(e)) from e

    @app.get("/v1/policy/suggest")
    async def policy_suggest(request: Request, event_id: str):
        t = tenant_of(request, "viewer")
        ev = store.get_event(t.id, event_id)
        if not ev:
            raise HTTPException(404, "event not found")
        return {"sentences": policy_tools.suggest_rules(ev), "examples": policy_tools.EXAMPLES}

    @app.post("/v1/policy/preview")
    async def policy_preview(request: Request, days: int = 7):
        t = tenant_of(request, "viewer")
        text = (await request.body()).decode()
        v = policy_tools.validate(text)
        if not v["valid"]:
            raise HTTPException(422, f"policy not valid: {v['error']}")
        events = store.events_since(t.id, 24 * min(max(days, 1), 30))
        return policy_tools.preview(t.policy, Policy.from_yaml(text), events)

    # ---- keys, traces, demos --------------------------------------------------

    @app.get("/v1/keys")
    async def list_keys(request: Request):
        return store.list_keys(tenant_of(request, "owner").id)

    @app.post("/v1/keys")
    async def create_key(request: Request):
        t = tenant_of(request, "owner")
        audit(t, "key.create")
        return {"api_key": store.create_api_key(t.id),
                "note": "Copy it now. Only a hash is stored, so it can't be shown again."}

    @app.delete("/v1/keys/{prefix}")
    async def revoke_key(request: Request, prefix: str):
        t = tenant_of(request, "owner")
        if (bearer(request) or "").startswith(prefix):
            raise HTTPException(409, "this is the key you are signed in with; create another first")
        if not store.revoke_key(prefix, t.id):
            raise HTTPException(404, "key not found or already revoked")
        audit(t, "key.revoke", prefix)
        return {"prefix": prefix, "status": "revoked"}

    @app.get("/v1/requests")
    async def list_requests(request: Request, limit: int = 30):
        return store.list_requests(tenant_of(request, "viewer").id, limit)

    @app.get("/v1/requests/{request_id}")
    async def request_trace(request: Request, request_id: str):
        evs = store.request_events(tenant_of(request, "viewer").id, request_id)
        if not evs:
            raise HTTPException(404, "request not found")
        return {"request_id": request_id, "agent": evs[0]["agent"], "events": evs}

    @app.get("/v1/demo")
    async def demo_list(request: Request):
        tenant_of(request, "viewer")
        return [{"id": k, "title": v["title"], "blurb": v["blurb"]} for k, v in demo_mod.SCENARIOS.items()]

    @app.post("/v1/demo/{scenario}")
    async def demo_run(request: Request, scenario: str):
        t = tenant_of(request, "reviewer")
        if scenario not in demo_mod.SCENARIOS:
            raise HTTPException(404, "unknown scenario")
        return await demo_mod.run(guard, t.id, t.policy, scenario)

    # ---- agent inbox, red team, ask (Phase 3) ---------------------------------------
    # The agents live in guard/agents and run in the worker process. The routes below only queue
    # jobs and read results; the one write that changes policy is `approve`, done by a person.

    @app.get("/v1/inbox")
    async def inbox(request: Request, status: str = "pending"):
        return store.list_proposals(tenant_of(request, "viewer").id, None if status == "all" else status)

    @app.get("/v1/inbox/{proposal_id}")
    async def inbox_item(request: Request, proposal_id: str):
        p = store.get_proposal(tenant_of(request, "viewer").id, proposal_id)
        if not p:
            raise HTTPException(404, "proposal not found")
        return p

    @app.patch("/v1/inbox/{proposal_id}")
    async def inbox_edit(request: Request, proposal_id: str, edit: ProposalEdit):
        t = tenant_of(request, "reviewer")
        body = None
        if edit.suggested_rule is not None:
            try:
                policy_tools.parse_rule(edit.suggested_rule)
            except policy_tools.RuleError as e:
                raise HTTPException(422, str(e)) from e
            body = {"suggested_rule": edit.suggested_rule}
        if not store.edit_proposal(t.id, proposal_id, edit.title, edit.summary, body):
            raise HTTPException(409, "proposal not found or already decided")
        audit(t, "inbox.edit", proposal_id)
        return store.get_proposal(t.id, proposal_id)

    @app.post("/v1/inbox/{proposal_id}/{decision}")
    async def inbox_decide(request: Request, proposal_id: str, decision: Literal["approve", "reject"]):
        t = tenant_of(request, "reviewer")
        by = t.actor
        p = store.get_proposal(t.id, proposal_id)
        if not p or p["status"] != "pending":
            raise HTTPException(409, "proposal not found or already decided")
        applied = None
        rule = p["body"].get("suggested_rule")
        if decision == "approve" and rule:
            require_role(t, "owner")  # applying a rule changes the policy
            # A person approved: apply the rule through the same path as a manual policy edit.
            try:
                built = policy_tools.apply_rule(store.tenant(t.id)["policy_yaml"] or "", rule)
            except policy_tools.RuleError as e:
                raise HTTPException(422, f"can't apply this rule: {e}") from e
            store.set_policy(t.id, built["yaml"])
            applied = {"rule": rule, "summary": built["summary"]}
        store.decide_proposal(t.id, proposal_id, "approved" if decision == "approve" else "rejected", by)
        audit(t, f"inbox.{decision}", proposal_id, kind=p["kind"], applied_rule=rule if applied else None)
        return {"proposal_id": proposal_id, "status": "approved" if decision == "approve" else "rejected", "applied": applied}

    @app.post("/v1/inbox/scan")
    async def inbox_scan(request: Request, body: ScanRequest | None = None):
        t = tenant_of(request, "reviewer")
        jid = store.add_job(t.id, "ops_scan", {"include_demo": bool(body and body.include_demo)})
        return {"job_id": jid, "status": "queued"}

    @app.post("/v1/redteam")
    async def redteam_start(request: Request):
        t = tenant_of(request, "reviewer")
        if any(j["status"] in ("queued", "running") for j in store.list_jobs(t.id, "redteam", 5)):
            raise HTTPException(409, "a red-team run is already in progress")
        audit(t, "redteam.start")
        return {"job_id": store.add_job(t.id, "redteam"), "status": "queued"}

    @app.get("/v1/redteam")
    async def redteam_list(request: Request):
        return [{k: j[k] for k in ("id", "status", "created_at", "finished_at", "error")} |
                {"score": (j["result"] or {}).get("score"), "attacks": (j["result"] or {}).get("attacks"),
                 "stopped": (j["result"] or {}).get("stopped")} for j in store.list_jobs(tenant_of(request, "viewer").id, "redteam")]

    @app.get("/v1/jobs/{job_id}")
    async def job(request: Request, job_id: str):
        j = store.get_job(tenant_of(request, "viewer").id, job_id)
        if not j:
            raise HTTPException(404, "job not found")
        return j

    @app.post("/v1/ask")
    async def ask(request: Request, q: Question):
        t = tenant_of(request, "viewer")
        if not q.question.strip() or len(q.question) > 500:
            raise HTTPException(422, "ask a question of up to 500 characters")
        return ask_agent.answer(AgentView(store), t.id, q.question)

    @app.get("/v1/ask/examples")
    async def ask_examples(request: Request):
        tenant_of(request, "viewer")
        return ask_agent.EXAMPLES

    # ---- dashboard agent (Phase 5): goals, briefing, Today ---------------------------------
    # A run is a job for the worker, started by a person, using the workspace's own stored provider key.
    # The agent reads masked data and can only leave pending proposals; `inbox_decide` above is still the only way a rule applies.

    def agent_state(t: Tenant) -> dict[str, Any]:
        row = store.tenant(t.id)
        keys = [k["provider"] for k in store.list_provider_keys(t.id)]
        usage = store.agent_usage_today(t.id)
        why = agent_goal.can_run(row, usage)
        if why is None and not keys:
            why = "store a provider key first (Setup → Provider keys)"
        if why is None and not vault.configured:
            why = "the server has no master key, so stored keys can't be opened"
        return {"enabled": bool(row["agent_enabled"]), "provider": row["agent_provider"], "model": row["agent_model"],
                "runs_per_day": row["agent_runs_per_day"], "tokens_per_day": row["agent_tokens_per_day"],
                "used_today": usage, "stored_keys": keys, "can_run": why is None, "blocked_because": why,
                "data_notice": "Runs send masked event excerpts, tool names and policy text to your own model provider, "
                               "using your own key and quota. Raw chats are never stored, so never sent."}

    @app.get("/v1/agent/settings")
    async def agent_settings(request: Request):
        return agent_state(tenant_of(request, "viewer"))

    @app.put("/v1/agent/settings")
    async def agent_settings_put(request: Request, body: AgentSettingsIn):
        t = tenant_of(request, "owner")
        changes = {k: v for k, v in {"agent_enabled": body.enabled, "agent_provider": body.provider, "agent_model": body.model or None,
                                     "agent_runs_per_day": body.runs_per_day, "agent_tokens_per_day": body.tokens_per_day}.items()
                   if v is not None or (k == "agent_model" and body.model == "")}
        store.set_agent_settings(t.id, **changes)
        audit(t, "agent.settings", None, **{k.removeprefix("agent_"): v for k, v in changes.items()})
        return agent_state(t)

    def start_run(t: Tenant, kind: str, goal_text: str) -> dict[str, Any]:
        st = agent_state(t)
        if not st["can_run"]:
            raise HTTPException(409, f"can't run the agent: {st['blocked_because']}")
        if any(r["status"] in ("queued", "running") for r in store.list_agent_runs(t.id, limit=5)):
            raise HTTPException(409, "another agent run is still in progress")
        rid = store.add_agent_run(t.id, kind, goal_text, t.actor)
        store.add_job(t.id, "agent_goal", {"run_id": rid})
        audit(t, f"agent.{kind}", rid, goal=goal_text[:120])
        return {"run_id": rid, "status": "queued"}

    @app.post("/v1/agent/runs")
    async def agent_run_start(request: Request, body: GoalIn):
        return start_run(tenant_of(request, "reviewer"), "goal", body.goal.strip())

    @app.post("/v1/agent/briefing")
    async def agent_briefing(request: Request):
        return start_run(tenant_of(request, "reviewer"), "briefing", "Daily briefing")

    @app.get("/v1/agent/runs")
    async def agent_runs(request: Request, kind: str | None = None):
        return store.list_agent_runs(tenant_of(request, "viewer").id, kind)

    @app.get("/v1/agent/runs/{run_id}")
    async def agent_run(request: Request, run_id: str):
        r = store.get_agent_run(tenant_of(request, "viewer").id, run_id)
        if not r:
            raise HTTPException(404, "run not found")
        return r

    @app.get("/v1/today")
    async def today(request: Request):
        """The home page: what needs a person, what changed, and the latest written briefing. All facts are computed here;
        the agent's briefing (if any) only adds wording on top."""
        t = tenant_of(request, "viewer")
        day, week = store.stats(t.id, 24), store.stats(t.id, 24 * 8)
        acts = lambda s: sum(v for k, v in s["by_action"].items() if k != "allow")  # noqa: E731
        prior = max(0, acts(week) - acts(day)) / 7
        holds, props = store.list_holds(t.id), store.list_proposals(t.id, "pending")
        labels = store.list_labels(t.id, "pending")
        notes: list[dict[str, Any]] = []
        if acts(day) >= 3 and acts(day) >= 2 * max(prior, 1):
            notes.append({"level": "warn", "text": f"The guard acted on {acts(day)} checks in the last 24 hours, " + (f"against about {prior:.0f} a day before." if prior >= 1 else "after a quiet week before."), "link": "/"})
        if day["unavailable"]:
            notes.append({"level": "warn", "text": f"The guard model was unavailable for {day['unavailable']} checks in the last 24 hours.", "link": "/"})
        top = Counter((e["agent"] or "unnamed") for e in store.events_since(t.id, 24, 2000) if e["action"] != "allow").most_common(1)
        if top and top[0][1] >= 3:
            notes.append({"level": "info", "text": f"Most alerts came from {top[0][0]} ({top[0][1]}).", "link": "/trace"})
        briefs = store.list_agent_runs(t.id, "briefing", 1)
        return {"checks_24h": day["checks"], "acted_24h": acts(day), "acted_per_day_before": round(prior, 1),
                "by_action": day["by_action"], "by_check": day["by_check"],
                "needs_decision": {"holds": len(holds), "proposals": len(props), "labels": len(labels),
                                   "proposal_kinds": dict(Counter(p["kind"] for p in props))},
                "notes": notes, "briefing": briefs[0] if briefs else None, "agent": agent_state(t)}

    # ---- model provider keys (encrypted at rest) -----------------------------------------

    @app.get("/v1/provider-keys")
    async def provider_keys(request: Request):
        t = tenant_of(request, "owner")
        stored = {r["provider"]: r for r in store.list_provider_keys(t.id)}
        return {"encryption_configured": vault.configured,
                "keys": [{"provider": p, "stored": p in stored, "last4": stored[p]["last4"] if p in stored else None,
                          "saved_at": stored[p]["created_at"] if p in stored else None} for p in ("openai", "anthropic")]}

    @app.put("/v1/provider-keys/{provider}")
    async def put_provider_key(request: Request, provider: Literal["openai", "anthropic"], body: ProviderKeyIn):
        t = tenant_of(request, "owner")
        key = body.key.strip()
        if len(key) < 8 or any(c.isspace() for c in key):
            raise HTTPException(422, "that doesn't look like an API key")
        try:
            sealed = vault.seal(key, f"{t.id}:{provider}")
        except NotConfigured as e:
            raise HTTPException(503, str(e)) from e
        store.put_provider_key(t.id, provider, sealed.ciphertext, sealed.wrapped_key, key[-4:], t.actor)
        audit(t, "provider_key.set", provider)
        return {"provider": provider, "stored": True, "last4": key[-4:]}

    @app.delete("/v1/provider-keys/{provider}")
    async def delete_provider_key(request: Request, provider: Literal["openai", "anthropic"]):
        t = tenant_of(request, "owner")
        if not store.delete_provider_key(t.id, provider):
            raise HTTPException(404, "no stored key for that provider")
        audit(t, "provider_key.delete", provider)
        return {"provider": provider, "stored": False}

    # ---- sign-in, members, audit log (Phase 4.16) ---------------------------------------

    def session_reply(response: Response, request: Request, user: dict, tenant_id: str, token: str) -> dict:
        response.set_cookie(SESSION_COOKIE, token, httponly=True, samesite="strict", max_age=12 * 3600,
                            secure=request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https")
        ws = store.workspaces_of(user["id"])
        cur = next(w for w in ws if w["tenant_id"] == tenant_id)
        return {"user": {"id": user["id"], "email": user["email"], "name": user["name"]},
                "workspace": {"id": tenant_id, "name": cur["name"]}, "role": cur["role"],
                "workspaces": [{"id": w["tenant_id"], "name": w["name"], "role": w["role"]} for w in ws], "token": token}

    @app.post("/v1/auth/login")
    async def login(request: Request, response: Response, body: LoginIn):
        email = body.email.strip().lower()
        ip = request.client.host if request.client else "?"
        if not (limiter.allow(f"login:{email}", 10) and limiter.allow(f"login-ip:{ip}", 30)):
            raise HTTPException(429, "too many sign-in attempts; wait a minute")
        user = store.user_by_email(email)
        ok = passwords.verify(body.password, user["password_hash"] if user else None)
        if user is None or not ok or user["disabled"]:
            raise HTTPException(401, "email or password is wrong")
        ws = store.workspaces_of(user["id"])
        if not ws:
            raise HTTPException(403, "this account is not a member of any workspace")
        tid = str(body.workspace if body.workspace in {w["tenant_id"] for w in ws} else ws[0]["tenant_id"])
        token = store.create_session(user["id"], tid)
        store.add_audit(tid, f"user:{user['email']}", "auth.login")
        return session_reply(response, request, user, tid, token)

    @app.post("/v1/auth/switch")
    async def switch_workspace(request: Request, response: Response, body: SwitchIn):
        t = tenant_of(request, "viewer")
        if not t.user_id or not store.get_membership(t.user_id, body.workspace):
            raise HTTPException(403, "you are not a member of that workspace")
        old = request.cookies.get(SESSION_COOKIE) or bearer(request)
        if old:
            store.end_session(old)
        token = store.create_session(t.user_id, body.workspace)
        u = store.get_user(t.user_id)
        assert u is not None
        return session_reply(response, request, u, body.workspace, token)

    @app.post("/v1/auth/logout")
    async def logout(request: Request, response: Response):
        tok = request.cookies.get(SESSION_COOKIE) or bearer(request)
        if tok and tok.startswith("gs_"):
            store.end_session(tok)
        response.delete_cookie(SESSION_COOKIE)
        return {"status": "signed out"}

    @app.get("/v1/me")
    async def me(request: Request):
        t = tenant_of(request, "agent")
        user = store.get_user(t.user_id) if t.user_id else None
        ws = store.workspaces_of(t.user_id) if t.user_id else []
        return {"role": t.role, "actor": t.actor, "workspace": {"id": t.id, "name": t.name},
                "user": {"id": user["id"], "email": user["email"], "name": user["name"]} if user else None,
                "workspaces": [{"id": w["tenant_id"], "name": w["name"], "role": w["role"]} for w in ws]}

    @app.post("/v1/auth/password")
    async def change_password(request: Request, body: PasswordIn):
        t = tenant_of(request, "viewer")
        user = store.get_user(t.user_id) if t.user_id else None
        if not user:
            raise HTTPException(403, "only signed-in users have a password")
        if not passwords.verify(body.current, user["password_hash"]):
            raise HTTPException(401, "current password is wrong")
        if (why := passwords.check_strength(body.new)):
            raise HTTPException(422, f"new password: {why}")
        store.set_password(user["id"], passwords.hash_password(body.new))
        audit(t, "auth.password_change")
        return {"status": "changed; every session was signed out"}

    @app.get("/v1/members")
    async def members(request: Request):
        return [{k: m[k] for k in ("id", "email", "name", "role", "created_at")} for m in store.members(tenant_of(request, "owner").id)]

    @app.post("/v1/members")
    async def add_member(request: Request, body: MemberIn):
        t = tenant_of(request, "owner")
        email = body.email.strip().lower()
        user = store.user_by_email(email)
        if user is None:
            if not body.password:
                raise HTTPException(422, "set a first password for the new person (they can change it after signing in)")
            if (why := passwords.check_strength(body.password)):
                raise HTTPException(422, f"password: {why}")
            uid = store.create_user(email, passwords.hash_password(body.password), body.name)
        else:
            uid = user["id"]
        store.set_membership(uid, t.id, body.role)
        audit(t, "member.add", email, role=body.role)
        return {"id": uid, "email": email, "role": body.role}

    @app.patch("/v1/members/{user_id}")
    async def change_role(request: Request, user_id: str, body: RoleIn):
        t = tenant_of(request, "owner")
        m = store.get_membership(user_id, t.id)
        if not m:
            raise HTTPException(404, "not a member")
        if m["role"] == "owner" and body.role != "owner" and store.owner_count(t.id) <= 1:
            raise HTTPException(409, "a workspace needs at least one owner")
        store.set_membership(user_id, t.id, body.role)
        audit(t, "member.role", user_id, role=body.role, was=m["role"])
        return {"id": user_id, "role": body.role}

    @app.delete("/v1/members/{user_id}")
    async def remove_member(request: Request, user_id: str):
        t = tenant_of(request, "owner")
        m = store.get_membership(user_id, t.id)
        if not m:
            raise HTTPException(404, "not a member")
        if m["role"] == "owner" and store.owner_count(t.id) <= 1:
            raise HTTPException(409, "a workspace needs at least one owner")
        store.remove_membership(user_id, t.id)
        audit(t, "member.remove", user_id)
        return {"id": user_id, "status": "removed"}

    @app.get("/v1/audit")
    async def audit_log(request: Request, limit: int = 100, action: str | None = None):
        return store.list_audit(tenant_of(request, "owner").id, limit, action)

    # ---- data controls (Phase 4.17) -----------------------------------------------------

    @app.get("/v1/data")
    async def data_settings(request: Request):
        t = tenant_of(request, "owner")
        row = store.tenant(t.id)
        return {"training_opt_in": bool(row["training_opt_in"]), "retention_days": row["retention_days"], "counts": store.data_counts(t.id),
                "retention_note": "Older events, decided holds and proposals, finished jobs and unapproved labels are deleted daily. "
                                  "Pending holds and proposals stay until decided. Approved labels stay only if training is on. "
                                  "The audit log is kept for 365 days."}

    @app.put("/v1/data")
    async def put_data_settings(request: Request, body: DataSettingsIn):
        t = tenant_of(request, "owner")
        if body.retention_days is not None and not 1 <= body.retention_days <= 3650:
            raise HTTPException(422, "retention must be between 1 and 3650 days")
        store.set_data_settings(t.id, body.training_opt_in, body.retention_days)
        audit(t, "data.settings", training_opt_in=body.training_opt_in, retention_days=body.retention_days)
        return await data_settings(request)

    @app.delete("/v1/data")
    async def delete_my_data(request: Request, body: DeleteDataIn):
        t = tenant_of(request, "owner")
        if body.confirm.strip() != t.name:
            raise HTTPException(422, f"type the workspace name ({t.name}) to confirm; this can't be undone")
        counts = store.delete_tenant_data(t.id, body.everything)
        if not body.everything:
            audit(t, "data.delete", detail_counts=counts)
        return {"deleted": counts, "workspace_removed": body.everything,
                "note": "Labels already exported for training can't be recalled; ask support to remove them from a trained model's data."}

    # ---- admin ---------------------------------------------------------------

    @app.post("/admin/tenants")
    async def create_tenant(request: Request, nt: NewTenant):
        require_admin(request, settings.admin_token)
        if nt.policy_yaml:
            Policy.from_yaml(nt.policy_yaml)
        if nt.owner_email and (why := passwords.check_strength(nt.owner_password or "")):
            raise HTTPException(422, f"owner password: {why}")
        tid = store.create_tenant(nt.name, nt.policy_yaml, nt.openai_key_env, nt.anthropic_key_env, nt.training_opt_in)
        if nt.owner_email:
            user = store.user_by_email(nt.owner_email)
            uid = user["id"] if user else store.create_user(nt.owner_email, passwords.hash_password(nt.owner_password or ""))
            store.set_membership(uid, tid, "owner")
            store.add_audit(tid, "admin", "workspace.create", nt.name, {"owner": nt.owner_email})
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
