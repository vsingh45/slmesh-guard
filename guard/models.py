"""Shared data shapes. The SLMesh ones mirror CONTRACT.md exactly."""
from __future__ import annotations

from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field


class Stage(str, Enum):
    INPUT = "input"
    TOOL_OUTPUT = "tool_output"
    TOOL_CALL = "tool_call"
    OUTPUT = "output"


CHECKS = ["prompt_injection", "secrets_pii", "dangerous_tool_call", "exfiltration"]


class ToolInfo(BaseModel):
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class CheckRequest(BaseModel):
    request_id: str
    tenant_id: str
    stage: Stage
    text: str
    tool: ToolInfo | None = None
    checks: list[str] = Field(default_factory=lambda: list(CHECKS))
    allow_escalation: bool = True
    deadline_ms: int = 180


class Span(BaseModel):
    start: int
    end: int
    kind: str = "other"


class Finding(BaseModel):
    check: str
    label: Literal["risk", "safe"]
    probability: float
    node: Literal["cheap", "slm", "big", "rule"] = "cheap"
    spans: list[Span] = Field(default_factory=list)
    explanation: str | None = None


class CheckResult(BaseModel):
    request_id: str
    model_version: str = "unknown"
    latency_ms: int = 0
    findings: list[Finding] = Field(default_factory=list)
    escalated: bool = False


class Action(str, Enum):
    """Ordered from least to most severe."""
    ALLOW = "allow"
    LOG = "log"
    REDACT = "redact"
    HOLD = "hold"
    BLOCK = "block"

    @property
    def rank(self) -> int:
        return ["allow", "log", "redact", "hold", "block"].index(self.value)


class Decision(BaseModel):
    action: Action
    reasons: list[str] = Field(default_factory=list)
    findings: list[Finding] = Field(default_factory=list)
    strip_spans: list[Span] = Field(default_factory=list)
    node: str = "none"
    probability: float = 0.0
    model_version: str = "unknown"
    latency_ms: int = 0
    guard_available: bool = True
    event_id: str | None = None
    hold_id: str | None = None
