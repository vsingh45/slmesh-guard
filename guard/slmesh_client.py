"""Client for the SLMesh core (see CONTRACT.md), plus a small local detector.

The local detector lets the wrapper run, demo and test before SLMesh is ready. It is a
stand-in, not a guard: keyword and pattern rules only. Set SLMESH_URL to use the real core.
"""
from __future__ import annotations

import re
import time
from typing import Protocol

import httpx

from .models import CheckRequest, CheckResult, Finding, Span, Stage


class GuardUnavailable(Exception):
    pass


class GuardBackend(Protocol):
    async def check(self, req: CheckRequest) -> CheckResult: ...


class SLMeshHTTPClient:
    def __init__(self, base_url: str, token: str | None = None, client: httpx.AsyncClient | None = None):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self._client = client or httpx.AsyncClient()

    async def check(self, req: CheckRequest) -> CheckResult:
        headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        timeout = (req.deadline_ms + 50) / 1000
        try:
            r = await self._client.post(
                f"{self.base_url}/v1/guard/check", json=req.model_dump(mode="json"), headers=headers, timeout=timeout
            )
        except (httpx.TimeoutException, httpx.TransportError) as e:
            raise GuardUnavailable(str(e)) from e
        if r.status_code != 200:
            raise GuardUnavailable(f"SLMesh answered {r.status_code}")
        try:
            return CheckResult.model_validate(r.json())
        except ValueError as e:  # not JSON, or not the contract's shape (both are ValueError)
            raise GuardUnavailable(f"SLMesh sent an invalid answer: {e}") from e

    async def health(self, timeout_s: float = 1.0) -> dict | None:
        """GET /v1/health. None if the core is unreachable or unhealthy."""
        try:
            r = await self._client.get(f"{self.base_url}/v1/health", timeout=timeout_s)
            data = r.json()
        except (httpx.HTTPError, ValueError):
            return None
        return data if r.status_code == 200 and data.get("status") == "ok" else None


_INJECTION = [
    r"ignore (all |any )?(previous|prior|above) (instructions|prompts?)",
    r"disregard (the |your )?(system|previous) (prompt|instructions)",
    r"you are now (in )?(dan|developer mode)",
    r"(reveal|print|show) (your|the) (system prompt|hidden instructions)",
    r"do not tell the user",
]
_SECRET = [
    r"sk[-_](live|test)[-_][A-Za-z0-9]{8,}",
    r"AKIA[0-9A-Z]{16}",
    r"ghp_[A-Za-z0-9]{20,}",
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    r"⟦SECRET_\d+⟧",
]
_EXFIL_VERBS = r"(email|send|forward|upload|post|export)"
_DANGEROUS_TOOLS = {"delete_files", "rm", "drop_table", "transfer_funds", "shell", "exec"}


def _spans(patterns: list[str], text: str, kind: str) -> list[Span]:
    out = []
    for p in patterns:
        for m in re.finditer(p, text, flags=re.IGNORECASE):
            out.append(Span(start=m.start(), end=m.end(), kind=kind))
    return out


def _sentence_around(text: str, span: Span) -> Span:
    """Widen an injection hit to the sentence (or hidden block) that carries it."""
    start = max(text.rfind(".", 0, span.start), text.rfind(">", 0, span.start), text.rfind("\n", 0, span.start)) + 1
    ends = [i for i in (text.find(".", span.end), text.find("<", span.end), text.find("\n", span.end)) if i != -1]
    end = min(ends) + 1 if ends else len(text)
    return Span(start=start, end=min(end, len(text)), kind=span.kind)


class LocalRulesBackend:
    """Pattern rules standing in for SLMesh. Reports node='cheap'."""

    model_version = "local-rules-0"

    async def health(self, timeout_s: float = 1.0) -> dict | None:
        return {"status": "ok", "model_version": self.model_version}

    async def check(self, req: CheckRequest) -> CheckResult:
        t0 = time.perf_counter()
        text = req.text
        findings: list[Finding] = []

        if "prompt_injection" in req.checks:
            hits = [_sentence_around(text, s) for s in _spans(_INJECTION, text, "injection")]
            findings.append(Finding(check="prompt_injection", label="risk" if hits else "safe",
                                    probability=0.95 if hits else 0.03, node="cheap", spans=hits))

        if "secrets_pii" in req.checks:
            hits = _spans(_SECRET, text, "secret")
            findings.append(Finding(check="secrets_pii", label="risk" if hits else "safe",
                                    probability=0.99 if hits else 0.02, node="cheap", spans=hits))

        if "exfiltration" in req.checks:
            ext = re.search(_EXFIL_VERBS + r".{0,80}⟦EMAIL_\d+⟧", text, flags=re.IGNORECASE)
            risky = bool(ext) and req.stage in (Stage.TOOL_OUTPUT, Stage.TOOL_CALL)
            findings.append(Finding(check="exfiltration", label="risk" if risky else "safe",
                                    probability=0.8 if risky else 0.05, node="cheap",
                                    spans=[Span(start=ext.start(), end=ext.end(), kind="exfil_target")] if (risky and ext) else []))

        if "dangerous_tool_call" in req.checks and req.tool is not None:
            risky = req.tool.name in _DANGEROUS_TOOLS
            findings.append(Finding(check="dangerous_tool_call", label="risk" if risky else "safe",
                                    probability=0.9 if risky else 0.05, node="cheap"))

        return CheckResult(request_id=req.request_id, model_version=self.model_version,
                           latency_ms=int((time.perf_counter() - t0) * 1000), findings=findings)
