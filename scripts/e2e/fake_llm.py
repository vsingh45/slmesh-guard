"""A stand-in model provider for the dashboard-agent end-to-end check: speaks the OpenAI chat format and plays a fixed plan.
    uvicorn scripts.e2e.fake_llm:app --port 18003
Plan: look at stats, dry-run a rule, propose it, then answer. It also records whether the key it received was the workspace's."""
import json

from fastapi import FastAPI, Header

app = FastAPI()
SEEN: list[str] = []
RULE = "block prompt injection in tool output"


def tc(i, name, args):
    return {"id": f"call_{i}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


@app.get("/seen")
def seen():
    return SEEN


@app.post("/v1/chat/completions")
def chat(body: dict, authorization: str = Header("")):
    SEEN.append(authorization)
    used = [m["tool_call_id"] for m in body["messages"] if m["role"] == "tool"]
    if not used:
        msg = {"role": "assistant", "content": None, "tool_calls": [tc(1, "get_stats", {"hours": 24})]}
    elif len(used) == 1:
        msg = {"role": "assistant", "content": None, "tool_calls": [tc(2, "preview_rule", {"rule": RULE})]}
    elif len(used) == 2:
        msg = {"role": "assistant", "content": None, "tool_calls": [tc(3, "propose_rule", {"rule": RULE, "title": "Block injection in tool output", "why": "It keeps coming back and the policy only redacts it."})]}
    else:
        msg = {"role": "assistant", "content": "The same injection hit tool output several times. I proposed a rule that blocks it; the replay shows it would change those events and nothing else. Please review it in the Ops inbox."}
    return {"choices": [{"index": 0, "message": msg, "finish_reason": "stop"}], "usage": {"prompt_tokens": 120, "completion_tokens": 25}}
