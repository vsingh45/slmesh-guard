"""One check: mask → SLMesh → policy → transform text → log.

Called four times per proxied request at most: user input, each tool output, each tool
call in the model's answer, and the answer text.
"""
from __future__ import annotations

import asyncio
import hashlib
import time
from dataclasses import dataclass, field
from typing import Any

from .masking import Vault, args_to_text, excerpt
from .models import Action, CheckRequest, Decision, Stage, ToolInfo
from .policy import Policy
from .slmesh_client import GuardBackend, GuardUnavailable
from .store import Store


@dataclass
class RequestContext:
    tenant_id: str
    request_id: str
    policy: Policy
    agent: str | None = None
    vault: Vault = field(default_factory=Vault)
    approved_holds: list[str] = field(default_factory=list)  # from X-Guard-Approved-Hold
    decisions: list[Decision] = field(default_factory=list)
    escalations_used: int | None = None  # read once per request: the daily cap is soft, one extra escalation is harmless

    @property
    def worst(self) -> Action:
        return max((d.action for d in self.decisions), key=lambda a: a.rank, default=Action.ALLOW)


@dataclass
class StageResult:
    decision: Decision
    text: str  # what to send on (upstream or back to the agent)


REMEMBERED_OUTPUTS = 10_000


class Guard:
    def __init__(self, backend: GuardBackend, store: Store) -> None:
        self.backend = backend
        self.store = store
        # (workspace, digest of the original tool output) -> what was sent on instead. In memory only.
        self._changed: dict[tuple[str, str], str] = {}

    def remember(self, ctx: RequestContext, original: str, sent: str) -> None:
        if not ctx.policy.persist_redactions or sent == original:
            return
        self._changed[self._key(ctx, original)] = sent
        if len(self._changed) > REMEMBERED_OUTPUTS:
            del self._changed[next(iter(self._changed))]  # oldest first

    def recall(self, ctx: RequestContext, original: str) -> str | None:
        """What an earlier check sent instead of this tool output. No new check and no new event."""
        return self._changed.get(self._key(ctx, original)) if ctx.policy.persist_redactions else None

    @staticmethod
    def _key(ctx: RequestContext, original: str) -> tuple[str, str]:
        return ctx.tenant_id, hashlib.sha256(original.encode()).hexdigest()

    async def check(self, ctx: RequestContext, stage: Stage, text: str, tool: ToolInfo | None = None,
                    fast: bool = False) -> StageResult:
        """`fast` is for streaming sentences: no big-model escalation, a short deadline, and clean results are not logged."""
        policy = ctx.policy
        t0 = time.perf_counter()
        masked = ctx.vault.mask(text)
        masked_tool = ToolInfo(name=tool.name, arguments=ctx.vault.mask_obj(tool.arguments)) if tool else None
        allow_escalation = False
        if not fast:
            if ctx.escalations_used is None:
                ctx.escalations_used = await asyncio.to_thread(self.store.escalations_today, ctx.tenant_id)
            allow_escalation = ctx.escalations_used < policy.escalation_daily_cap

        req = CheckRequest(request_id=ctx.request_id, tenant_id=ctx.tenant_id, stage=stage,
                           text=args_to_text(masked_tool.name, masked_tool.arguments) if masked_tool else masked,
                           tool=masked_tool, allow_escalation=allow_escalation,
                           deadline_ms=min(policy.deadline_ms, 60) if fast else policy.deadline_ms)
        try:
            result = await self.backend.check(req)
            available = True
        except GuardUnavailable:
            result, available = None, False

        if not available:
            action = Action.BLOCK if policy.fail_mode == "closed" else Action.LOG
            decision = Decision(action=action, reasons=[f"guard unavailable, fail_mode={policy.fail_mode}"],
                                guard_available=False)
            # Tool rules are deterministic, so they still apply with SLMesh down.
            if tool is not None:
                rule_decision = policy.decide(stage, [], tool, tool.arguments)
                if rule_decision.reasons:  # keep the rule reasons even when fail_mode already blocks
                    worst = max(decision.action, rule_decision.action, key=lambda a: a.rank)
                    decision = rule_decision.model_copy(update={"action": worst, "guard_available": False,
                                                                "reasons": decision.reasons + rule_decision.reasons})
        else:
            assert result is not None
            if result.escalated:
                ctx.escalations_used = (ctx.escalations_used or 0) + 1
                await asyncio.to_thread(self.store.record_escalation, ctx.tenant_id)
            decision = policy.decide(stage, result.findings, tool, tool.arguments if tool else None)
            decision.model_version = result.model_version

        decision.node = decided_by(decision, result)

        # A person approved this exact call (tool and arguments) earlier: let it through once.
        # A hold made before arguments were recorded has no digest and is never matched.
        if decision.action == Action.HOLD and tool is not None:
            for hid in list(ctx.approved_holds):
                hold = self.store.get_hold(ctx.tenant_id, hid)
                if hold and hold["tool_name"] == tool.name \
                        and hold.get("args_digest") == self.store.args_digest(hid, tool.arguments) \
                        and self.store.consume_hold(ctx.tenant_id, hid):
                    ctx.approved_holds.remove(hid)
                    decision.action = Action.ALLOW
                    decision.reasons.append(f"approved by a person (hold {hid})")
                    break

        # Build the text to pass on.
        name_spans = [s for f in (result.findings if result else []) for s in f.spans if s.kind == "name"]
        spans = decision.strip_spans + name_spans
        if decision.action == Action.REDACT and stage == Stage.TOOL_OUTPUT and not decision.strip_spans \
                and any(f.check != "secrets_pii" for f in decision.findings):
            cleaned_masked = "[tool output removed by guard: " + "; ".join(decision.reasons) + "]"
        else:
            cleaned_masked = ctx.vault.apply_spans(masked, spans, strip_kinds={"injection", "exfil_target", "other"})
        keep = None if not policy.mask_pii_upstream else {"EMAIL", "CARD", "PHONE", "NAME"}
        out_text = ctx.vault.unmask(cleaned_masked, keep_masked=keep)

        decision.latency_ms = int((time.perf_counter() - t0) * 1000)
        top = max(decision.findings, key=lambda f: f.probability, default=None)
        log_text = args_to_text(masked_tool.name, masked_tool.arguments) if masked_tool \
            else ctx.vault.apply_spans(masked, name_spans, strip_kinds=set())
        if fast and decision.action in (Action.ALLOW, Action.LOG):
            ctx.decisions.append(decision)
            return StageResult(decision=decision, text=out_text)
        decision.event_id = await asyncio.to_thread(
            self.store.add_event,
            tenant_id=ctx.tenant_id, request_id=ctx.request_id, agent=ctx.agent, stage=stage.value,
            action=decision.action.value, top_check=top.check if top else None, node=decision.node,
            probability=decision.probability, latency_ms=decision.latency_ms, model_version=decision.model_version,
            excerpt=excerpt(log_text), reasons=decision.reasons,
            explanation=next((f.explanation for f in decision.findings if f.explanation), None),
            guard_available=decision.guard_available,
            findings=[f.model_dump(mode="json") for f in result.findings] if result else [],
            escalated=bool(result and result.escalated),
            tool_name=tool.name if tool else None, tool_args=masked_tool.arguments if masked_tool else None)
        if decision.action == Action.HOLD and tool is not None:
            decision.hold_id = await asyncio.to_thread(self.store.add_hold, ctx.tenant_id, decision.event_id, ctx.request_id, tool.name,
                                                   masked_tool.arguments if masked_tool else {}, decision.reasons,
                                                   tool.arguments)
        ctx.decisions.append(decision)
        return StageResult(decision=decision, text=out_text)


_NODE_DEPTH = {"cheap": 1, "slm": 2, "big": 3}


def decided_by(decision: Decision, result: Any) -> str:
    """Which node made the call. A risk finding or tool rule names its own node; for a clean
    pass it is the deepest SLMesh node that looked at the item; 'none' if SLMesh was not reached."""
    if decision.node != "none":
        return decision.node
    if result is None or not result.findings:
        return "none"
    return max((f.node for f in result.findings), key=lambda n: _NODE_DEPTH.get(n, 0))


def notice(decision: Decision, what: str) -> str:
    why = "; ".join(decision.reasons) or "policy"
    if decision.action == Action.HOLD:
        return f"[{what} held for approval by the guard (hold {decision.hold_id}): {why}]"
    return f"[{what} blocked by the guard: {why}]"


def summarize(ctx: RequestContext) -> dict[str, Any]:
    return {"request_id": ctx.request_id, "worst_action": ctx.worst.value,
            "checks": [{"action": d.action.value, "reasons": d.reasons, "event_id": d.event_id,
                        "hold_id": d.hold_id} for d in ctx.decisions]}
