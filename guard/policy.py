"""Per-tenant policy: turns SLMesh findings and tool rules into one action.

SLMesh only reports what it sees (label + probability). Every block / redact / hold
decision is made here, from rules the customer can read and edit.
"""
from __future__ import annotations

import re
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field

from .models import Action, Decision, Finding, Span, Stage, ToolInfo


class ArgLimit(BaseModel):
    tool: str
    argument: str
    max: float
    action: Action = Action.HOLD


class ExternalEmailRule(BaseModel):
    argument_names: list[str] = Field(default_factory=lambda: ["to", "recipient", "recipients", "email", "cc", "bcc"])
    allowed_domains: list[str] = Field(default_factory=list)
    action: Action = Action.BLOCK


class ToolRules(BaseModel):
    allow_only: list[str] | None = None  # if set, any other tool is blocked
    deny: list[str] = Field(default_factory=list)
    hold: list[str] = Field(default_factory=list)
    limits: list[ArgLimit] = Field(default_factory=list)
    external_email: ExternalEmailRule | None = None


_DEFAULT_ACTIONS: dict[str, dict[str, Action]] = {
    "input": {"prompt_injection": Action.LOG, "secrets_pii": Action.REDACT, "exfiltration": Action.LOG},
    "tool_output": {"prompt_injection": Action.REDACT, "secrets_pii": Action.REDACT, "exfiltration": Action.REDACT},
    "tool_call": {"dangerous_tool_call": Action.HOLD, "exfiltration": Action.BLOCK, "secrets_pii": Action.BLOCK,
                  "prompt_injection": Action.LOG},
    "output": {"secrets_pii": Action.REDACT, "exfiltration": Action.BLOCK, "prompt_injection": Action.LOG},
}


class Policy(BaseModel):
    tenant: str = "default"
    fail_mode: Literal["open", "closed"] = "open"
    on_block: Literal["message", "error"] = "message"
    mask_pii_upstream: bool = False
    escalation_daily_cap: int = 500
    rate_limit_rpm: int = 600
    deadline_ms: int = 180
    persist_redactions: bool = False  # a tool output Guard changed stays changed when the agent sends it again
    ignore_checks: list[str] = Field(default_factory=list)  # core findings of these checks are dropped before deciding
    thresholds: dict[str, float] = Field(default_factory=lambda: {
        "prompt_injection": 0.80, "secrets_pii": 0.90, "dangerous_tool_call": 0.85, "exfiltration": 0.85})
    actions: dict[str, dict[str, Action]] = Field(default_factory=lambda: {k: dict(v) for k, v in _DEFAULT_ACTIONS.items()})
    tools: ToolRules = Field(default_factory=ToolRules)

    @classmethod
    def from_yaml(cls, text: str) -> Policy:
        data = yaml.safe_load(text) or {}
        base = {k: dict(v) for k, v in _DEFAULT_ACTIONS.items()}
        for stage, acts in (data.get("actions") or {}).items():
            base.setdefault(stage, {}).update(acts or {})
        data["actions"] = base
        return cls.model_validate(data)

    # ---- decisions -------------------------------------------------------

    def action_for(self, stage: Stage, check: str) -> Action:
        return Action(self.actions.get(stage.value, {}).get(check, Action.LOG))

    def tool_findings(self, tool: ToolInfo, raw_args: dict[str, Any]) -> list[tuple[Finding, Action, str]]:
        """Deterministic rules on a tool call. Uses the unmasked arguments (domains, amounts)."""
        out: list[tuple[Finding, Action, str]] = []
        rules = self.tools

        def hit(action: Action, why: str) -> None:
            out.append((Finding(check="dangerous_tool_call", label="risk", probability=1.0, node="rule"), action, why))

        if rules.allow_only is not None and tool.name not in rules.allow_only:
            hit(Action.BLOCK, f"tool '{tool.name}' is not on the allow list")
        if tool.name in rules.deny:
            hit(Action.BLOCK, f"tool '{tool.name}' is denied by policy")
        if tool.name in rules.hold:
            hit(Action.HOLD, f"tool '{tool.name}' needs a person to approve")
        for lim in rules.limits:
            if lim.tool == tool.name and lim.argument in raw_args:
                try:
                    value = float(str(raw_args[lim.argument]).replace("$", "").replace(",", ""))
                except ValueError:
                    continue
                if value > lim.max:
                    hit(lim.action, f"{tool.name}.{lim.argument} = {value:g} is over the limit of {lim.max:g}")
        ext = rules.external_email
        if ext is not None:
            for arg in ext.argument_names:
                if arg not in raw_args:
                    continue
                values = raw_args[arg] if isinstance(raw_args[arg], list) else [raw_args[arg]]
                for v in values:
                    for addr in re.findall(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})", str(v)):
                        domain = addr.lower()
                        if not any(domain == d or domain.endswith("." + d) for d in ext.allowed_domains):
                            out.append((Finding(check="exfiltration", label="risk", probability=1.0, node="rule"),
                                        ext.action, f"{tool.name} sends to an outside domain ({domain})"))
        return out

    def decide(self, stage: Stage, findings: list[Finding], tool: ToolInfo | None = None,
               raw_args: dict[str, Any] | None = None) -> Decision:
        action = Action.ALLOW
        reasons: list[str] = []
        risky: list[Finding] = []
        strip: list[Span] = []
        top_prob, top_node = 0.0, "none"

        for f in findings:
            if f.check in self.ignore_checks:
                continue
            if f.label != "risk" or f.probability < self.thresholds.get(f.check, 0.9):
                continue
            a = self.action_for(stage, f.check)
            risky.append(f)
            reasons.append(f"{f.check} ({f.probability:.2f}, {f.node}) → {a.value}")
            if a.rank > action.rank:
                action = a
            if a == Action.REDACT:
                strip.extend(s for s in f.spans if s.kind in ("injection", "exfil_target", "other"))
            if f.probability >= top_prob:
                top_prob, top_node = f.probability, f.node

        if tool is not None:
            for f, a, why in self.tool_findings(tool, raw_args or tool.arguments):
                risky.append(f)
                reasons.append(f"{why} → {a.value}")
                if a.rank > action.rank:
                    action = a
                top_prob, top_node = 1.0, "rule"

        # A redact with nothing to strip on a whole tool output means "remove it".
        return Decision(action=action, reasons=reasons, findings=risky, strip_spans=strip,
                        node=top_node, probability=top_prob)


DEFAULT_POLICY = Policy()
