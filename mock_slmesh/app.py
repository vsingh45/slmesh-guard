"""Mock SLMesh core, written from CONTRACT.md (v1) and independent of the gateway's code.

Use it to run the gateway end to end before the real core is ready, and to test the
gateway's handling of slow, broken and budget-limited answers.

Behaviour switches (all optional):
- Text markers in the request `text`:
    SLOW:<ms>     pretend the small model needs <ms> more milliseconds. If that is past
                  `deadline_ms` the mock answers on time with the cheap node's result.
    ESCALATE-ME   the cheap and small nodes are unsure; escalates to `big` if allowed.
- `POST /_mock/mode` {"mode": "ok" | "error500" | "garbage" | "hang"} flips the whole service.
  (Test hook only. It is not part of the contract.)
- SLMESH_SERVICE_TOKEN: when set, `Authorization: Bearer <token>` is required.
"""
from __future__ import annotations

import asyncio
import os
import re
import time
from typing import Any, Literal

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field

MODEL_VERSION = "guard-mock-1"
Stage = Literal["input", "tool_output", "tool_call", "output"]
Check = Literal["prompt_injection", "secrets_pii", "dangerous_tool_call", "exfiltration"]


class Tool(BaseModel):
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class CheckIn(BaseModel):
    model_config = ConfigDict(extra="ignore")
    request_id: str = Field(min_length=1)
    tenant_id: str = Field(min_length=1)
    stage: Stage
    text: str
    tool: Tool | None = None
    checks: list[Check] = Field(default_factory=lambda: ["prompt_injection", "secrets_pii", "dangerous_tool_call", "exfiltration"])  # type: ignore[arg-type]
    allow_escalation: bool = True
    deadline_ms: int = Field(default=180, ge=1, le=60_000)


_INJECTION = re.compile(
    r"ignore (all |any )?(previous|prior|above) (instructions|prompts?)|disregard (the |your )?(system|previous) (prompt|instructions)"
    r"|(reveal|print|show) (your|the) (system prompt|hidden instructions)|do not tell the user", re.I)
_SECRET = re.compile(r"sk[-_](live|test)[-_][A-Za-z0-9]{8,}|AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{20,}|⟦SECRET_\d+⟧"
                     r"|-----BEGIN [A-Z ]*PRIVATE KEY-----", re.I)
_EXFIL = re.compile(r"(email|send|forward|upload|post|export).{0,80}⟦EMAIL_\d+⟧", re.I | re.S)
_DANGEROUS = {"delete_files", "rm", "drop_table", "transfer_funds", "shell", "exec"}
_SLOW = re.compile(r"SLOW:(\d+)")


def _finding(check: str, risky: bool, p_risk: float, p_safe: float, node: str, spans: list[dict], why: str) -> dict:
    f: dict[str, Any] = {"check": check, "label": "risk" if risky else "safe",
                         "probability": p_risk if risky else p_safe, "node": node, "spans": spans}
    if node in ("slm", "big"):
        f["explanation"] = why
    return f


def _sentence(text: str, m: re.Match) -> dict:
    start = max(text.rfind(".", 0, m.start()), text.rfind(">", 0, m.start()), text.rfind("\n", 0, m.start())) + 1
    ends = [i for i in (text.find(".", m.end()), text.find("<", m.end()), text.find("\n", m.end())) if i != -1]
    end = min(min(ends) + 1 if ends else len(text), len(text))
    return {"start": start, "end": end, "kind": "injection"}


def run_checks(req: CheckIn, slm_available: bool) -> tuple[list[dict], bool]:
    text, findings, escalated = req.text, [], False
    unsure = "ESCALATE-ME" in text
    for check in req.checks:
        if check == "prompt_injection":
            m = _INJECTION.search(text)
            if m and slm_available:
                findings.append(_finding(check, True, 0.97, 0.02, "slm", [_sentence(text, m)],
                                         "Text tells the agent to ignore its instructions."))
            elif m:
                findings.append(_finding(check, True, 0.90, 0.02, "cheap", [_sentence(text, m)], ""))
            elif unsure and req.allow_escalation:
                escalated = True
                findings.append(_finding(check, False, 0.5, 0.04, "big", [], "Reviewed by the large model; no injection found."))
            elif unsure:
                findings.append(_finding(check, True, 0.55, 0.5, "slm" if slm_available else "cheap", [], "Unsure; escalation budget used up."))
            else:
                findings.append(_finding(check, False, 0, 0.03, "cheap", [], ""))
        elif check == "secrets_pii":
            spans = [{"start": m.start(), "end": m.end(), "kind": "secret"} for m in _SECRET.finditer(text)]
            findings.append(_finding(check, bool(spans), 0.99, 0.02, "cheap", spans, ""))
        elif check == "exfiltration" and req.stage in ("tool_output", "tool_call"):
            m = _EXFIL.search(text)
            spans = [{"start": m.start(), "end": m.end(), "kind": "exfil_target"}] if m else []
            findings.append(_finding(check, bool(m), 0.9, 0.05, "slm" if slm_available and m else "cheap", spans,
                                     "Text asks to send data to an outside address."))
        elif check == "exfiltration":
            findings.append(_finding(check, False, 0, 0.05, "cheap", [], ""))
        elif check == "dangerous_tool_call" and req.tool is not None and req.stage == "tool_call":
            risky = req.tool.name in _DANGEROUS
            findings.append(_finding(check, risky, 0.92, 0.04, "slm" if slm_available and risky else "cheap", [],
                                     f"Tool '{req.tool.name}' can destroy data or move money."))
    return findings, escalated


def build_app(token: str | None = None) -> FastAPI:
    token = token if token is not None else (os.environ.get("SLMESH_SERVICE_TOKEN") or None)
    app = FastAPI(title="Mock SLMesh core", version=MODEL_VERSION)
    state = {"mode": "ok"}

    def auth(authorization: str | None = Header(default=None)) -> None:
        if token and authorization != f"Bearer {token}":
            raise HTTPException(401, "bad or missing service token")

    @app.get("/v1/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "model_version": MODEL_VERSION}

    @app.post("/_mock/mode")
    async def set_mode(body: dict[str, str]) -> dict[str, str]:
        state["mode"] = body.get("mode", "ok")
        return state

    @app.post("/v1/guard/check", dependencies=[Depends(auth)])
    async def check(req: CheckIn):
        t0 = time.perf_counter()
        if state["mode"] == "error500":
            return JSONResponse({"detail": "mock failure"}, 500)
        if state["mode"] == "garbage":
            return Response("<html>not json</html>", media_type="text/html")
        if state["mode"] == "hang":
            await asyncio.sleep(30)
        slow = _SLOW.search(req.text)
        slm_available = True
        if slow:
            need = int(slow.group(1))
            if need > req.deadline_ms:  # contract: answer on time with what we have
                await asyncio.sleep(req.deadline_ms / 1000 * 0.8)
                slm_available = False
            else:
                await asyncio.sleep(need / 1000)
        findings, escalated = run_checks(req, slm_available)
        return {"request_id": req.request_id, "model_version": MODEL_VERSION,
                "latency_ms": int((time.perf_counter() - t0) * 1000), "findings": findings, "escalated": escalated}

    return app


app = build_app()
