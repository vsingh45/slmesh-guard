"""Anthropic messages format: find what to check, apply the decisions."""
from __future__ import annotations

import json
from typing import Any, AsyncIterator

from ..models import Action, Stage, ToolInfo
from ..pipeline import Guard, RequestContext, notice


def _block_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")
    return ""


async def guard_request(guard: Guard, ctx: RequestContext, body: dict) -> tuple[dict, str | None]:
    messages = body.get("messages", [])
    last_assistant = max((i for i, m in enumerate(messages) if m.get("role") == "assistant"), default=-1)
    tool_names = {b.get("id"): b.get("name", "tool") for m in messages if m.get("role") == "assistant"
                  and isinstance(m.get("content"), list) for b in m["content"] if b.get("type") == "tool_use"}
    for msg in messages[last_assistant + 1:]:
        if msg.get("role") != "user":
            continue
        content = msg.get("content")
        if isinstance(content, str):
            res = await guard.check(ctx, Stage.INPUT, content)
            if res.decision.action == Action.BLOCK:
                return body, notice(res.decision, "message")
            msg["content"] = res.text
            continue
        for block in content or []:
            if block.get("type") == "text" and block.get("text"):
                res = await guard.check(ctx, Stage.INPUT, block["text"])
                if res.decision.action == Action.BLOCK:
                    return body, notice(res.decision, "message")
                block["text"] = res.text
            elif block.get("type") == "tool_result":
                text = _block_text(block.get("content"))
                if not text:
                    continue
                name = tool_names.get(block.get("tool_use_id"), "tool")
                res = await guard.check(ctx, Stage.TOOL_OUTPUT, text)
                new = notice(res.decision, f"output of {name}") if res.decision.action == Action.BLOCK else res.text
                block["content"] = [{"type": "text", "text": new}]
    return body, None


async def guard_response(guard: Guard, ctx: RequestContext, data: dict) -> dict:
    kept: list[dict] = []
    notes: list[str] = []
    for block in data.get("content", []):
        if block.get("type") == "tool_use":
            res = await guard.check(ctx, Stage.TOOL_CALL, "",
                                    ToolInfo(name=block.get("name", "?"), arguments=block.get("input") or {}))
            if res.decision.action in (Action.BLOCK, Action.HOLD):
                notes.append(notice(res.decision, f"call to {block.get('name')}"))
                continue
        elif block.get("type") == "text" and block.get("text"):
            res = await guard.check(ctx, Stage.OUTPUT, block["text"])
            block["text"] = notice(res.decision, "answer") if res.decision.action == Action.BLOCK else res.text
            if ctx.policy.mask_pii_upstream:
                block["text"] = ctx.vault.unmask(block["text"])
        kept.append(block)
    if notes:
        kept.append({"type": "text", "text": "\n".join(notes)})
        if not any(b.get("type") == "tool_use" for b in kept):
            data["stop_reason"] = "end_turn"
    data["content"] = kept
    return data


def blocked_message(body: dict, text: str, request_id: str) -> dict:
    return {"id": f"msg_{request_id}", "type": "message", "role": "assistant", "model": body.get("model", "guard"),
            "content": [{"type": "text", "text": text}], "stop_reason": "end_turn", "stop_sequence": None,
            "usage": {"input_tokens": 0, "output_tokens": 0}}


async def as_sse(data: dict) -> AsyncIterator[bytes]:
    def ev(name: str, payload: dict) -> bytes:
        return f"event: {name}\ndata: {json.dumps(payload)}\n\n".encode()

    start = {k: v for k, v in data.items() if k != "content"}
    yield ev("message_start", {"type": "message_start", "message": {**start, "content": [], "stop_reason": None}})
    for i, block in enumerate(data.get("content", [])):
        if block.get("type") == "text":
            yield ev("content_block_start", {"type": "content_block_start", "index": i, "content_block": {"type": "text", "text": ""}})
            yield ev("content_block_delta", {"type": "content_block_delta", "index": i, "delta": {"type": "text_delta", "text": block["text"]}})
        else:
            yield ev("content_block_start", {"type": "content_block_start", "index": i,
                                             "content_block": {**block, "input": {}}})
            yield ev("content_block_delta", {"type": "content_block_delta", "index": i,
                                             "delta": {"type": "input_json_delta", "partial_json": json.dumps(block.get("input", {}))}})
        yield ev("content_block_stop", {"type": "content_block_stop", "index": i})
    yield ev("message_delta", {"type": "message_delta", "delta": {"stop_reason": data.get("stop_reason"), "stop_sequence": None},
                               "usage": {"output_tokens": data.get("usage", {}).get("output_tokens", 0)}})
    yield ev("message_stop", {"type": "message_stop"})
