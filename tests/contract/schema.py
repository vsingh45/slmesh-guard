"""CONTRACT.md v1 response shape, written strictly and independently of guard/models.py."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class SpanOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    start: int = Field(ge=0)
    end: int
    kind: Literal["injection", "name", "secret", "exfil_target", "other"]


class FindingOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    check: Literal["prompt_injection", "secrets_pii", "dangerous_tool_call", "exfiltration"]
    label: Literal["risk", "safe"]
    probability: float = Field(ge=0.0, le=1.0)
    node: Literal["cheap", "slm", "big"]
    spans: list[SpanOut] = Field(default_factory=list)
    explanation: str | None = None


class ResultOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: str
    model_version: str = Field(min_length=1)
    latency_ms: int = Field(ge=0)
    findings: list[FindingOut]
    escalated: bool


class HealthOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["ok"]
    model_version: str = Field(min_length=1)
