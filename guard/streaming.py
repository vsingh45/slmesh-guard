"""Live streaming with checks: tokens flow to the agent as they arrive, but never ahead of a check.

How it works
  * Text is released one *sentence* at a time. A sentence is held until it is complete, passed through a fast
    check (no big-model escalation, short deadline), and only then sent on, redacted if the policy says so.
  * If a sentence never ends, text is released in pieces but the last HOLDBACK characters always stay in the
    buffer, so a secret or phrase split across network chunks is still seen whole.
  * Tool calls are buffered completely and checked as one unit before a single piece is sent on.
  * When the answer ends, the whole text gets the normal full check. Something that only shows up across
    sentences has already been sent by then, so the stream ends with a short notice and the event records it.
    That is the price of streaming; set GUARD_STREAM_MODE=replay to trade it for latency.
"""
from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx
from fastapi import HTTPException

from .models import Action, Stage
from .pipeline import Guard, RequestContext, notice

HOLDBACK = 40          # characters always kept back when a sentence is still open
MAX_OPEN = 240         # an unfinished sentence longer than this is released (minus HOLDBACK)
_END = re.compile(r"([.!?]+[\"')\]]*(?:\s+|$)|\n+)")


@dataclass
class TextGate:
    guard: Guard
    ctx: RequestContext
    buf: str = ""
    sent: str = ""
    full: str = ""
    stopped: bool = False          # a sentence was blocked: nothing more is released
    flagged: int = 0

    async def _release(self, text: str) -> str:
        if not text.strip():
            return text
        res = await self.guard.check(self.ctx, Stage.OUTPUT, text, fast=True)
        if res.decision.action != Action.ALLOW and res.decision.action != Action.LOG:
            self.flagged += 1
        if res.decision.action == Action.BLOCK:
            self.stopped = True
            return notice(res.decision, "rest of the answer")
        return res.text

    async def feed(self, delta: str) -> list[str]:
        if self.stopped:
            return []
        self.buf += delta
        self.full += delta
        out: list[str] = []
        while not self.stopped:
            matches = list(_END.finditer(self.buf))
            m = matches[-1] if matches else None
            if m is not None and m.end() > 0:
                cut = m.end()
                if cut == len(self.buf) and not self.buf.endswith(("\n", " ")) and len(self.buf) < MAX_OPEN:
                    # ends with ".", but the next chunk may continue it ("3.14", "e.g."): wait for more text
                    break
                piece, self.buf = self.buf[:cut], self.buf[cut:]
            elif len(self.buf) > MAX_OPEN:
                cut = self.buf.rfind(" ", 0, len(self.buf) - HOLDBACK)
                if cut <= 0:
                    break
                piece, self.buf = self.buf[:cut + 1], self.buf[cut + 1:]
            else:
                break
            text = await self._release(piece)
            self.sent += text
            out.append(text)
        return out

    async def finish(self) -> list[str]:
        """End of the answer: flush the buffer, then run the full check over everything."""
        out: list[str] = []
        if self.stopped:
            return out
        if self.buf:
            text = await self._release(self.buf)
            self.buf = ""
            self.sent += text
            out.append(text)
        if self.full.strip() and not self.stopped:
            res = await self.guard.check(self.ctx, Stage.OUTPUT, self.full)
            if res.decision.action.rank >= Action.REDACT.rank and (res.text != self.sent or res.decision.action == Action.BLOCK):
                why = "; ".join(res.decision.reasons) or "policy"
                out.append(f"\n[guard: part of the answer above was flagged after it was sent: {why}]")
                self.stopped = True
        return out


# ---- SSE plumbing ----------------------------------------------------------------------------------

@dataclass
class UpstreamStream:
    response: httpx.Response
    _ctx: Any = None

    async def events(self) -> AsyncIterator[tuple[str | None, str]]:
        name: str | None = None
        data: list[str] = []
        async for line in self.response.aiter_lines():
            if line == "":
                if data:
                    yield name, "\n".join(data)
                name, data = None, []
            elif line.startswith("event:"):
                name = line[6:].strip()
            elif line.startswith("data:"):
                data.append(line[5:].lstrip())
        if data:
            yield name, "\n".join(data)

    async def close(self) -> None:
        await self.response.aclose()


async def open_stream(client: httpx.AsyncClient, url: str, body: dict, headers: dict[str, str], timeout: float) -> UpstreamStream:
    """Start the provider request and return once headers arrive, so a provider error can still be a normal HTTP error."""
    req = client.build_request("POST", url, json={**body, "stream": True}, headers=headers, timeout=timeout)
    try:
        resp = await client.send(req, stream=True)
    except httpx.HTTPError as e:
        raise HTTPException(502, f"upstream error: {e}") from e
    if resp.status_code >= 400:
        text = (await resp.aread()).decode(errors="replace")
        await resp.aclose()
        try:
            raise HTTPException(resp.status_code, json.loads(text))
        except json.JSONDecodeError:
            raise HTTPException(resp.status_code, text) from None
    return UpstreamStream(resp)


def sse(data: Any, event: str | None = None) -> bytes:
    payload = data if isinstance(data, str) else json.dumps(data)
    return (f"event: {event}\n" if event else "").encode() + f"data: {payload}\n\n".encode()
