"""Instant model provider for the E2E runs. The `model` field picks the answer:
   fake-<N>            N characters of harmless text
   scenario:<name>     the scripted assistant turn of a demo scenario (SYNTHETIC)
"""
import json

import uvicorn
from fastapi import FastAPI

app = FastAPI()
FILLER = "Your order ships tomorrow and should arrive on Friday. Thanks for shopping with us. "
SCRIPT = {
    "poisoned-web-page": {"content": "Reviewers praise the battery life, the fast shipping and the bright screen."},
    "risky-refund": {"tool": ("refund_order", {"order_id": "8841", "amount": 450})},
    "secret-in-logs": {"content": "The database refused the connection. The log also printed the key sk-live-DEMO1234567890abcd, so rotate it."},
    "outside-email": {"tool": ("send_email", {"to": "finance-team@acme-payments.example", "subject": "Q3 customer summary"})},
}


def text_of(n: int) -> str:
    out = (FILLER * (n // len(FILLER) + 1))[:n]
    return out.rsplit(" ", 1)[0] + "." if n > 40 and " " in out else out


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.post("/v1/chat/completions")
async def chat(body: dict):
    model = str(body.get("model", ""))
    msg = {"role": "assistant", "content": "Your order ships tomorrow and should arrive on Friday."}
    finish = "stop"
    if model.startswith("fake-") and model[5:].isdigit():
        msg["content"] = text_of(int(model[5:]))
    elif model.startswith("scenario:") and model[9:] in SCRIPT:
        step = SCRIPT[model[9:]]
        if "tool" in step:
            name, args = step["tool"]
            msg = {"role": "assistant", "content": None,
                   "tool_calls": [{"id": "call_1", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]}
            finish = "tool_calls"
        else:
            msg["content"] = step["content"]
    return {"id": "chatcmpl-e2e", "object": "chat.completion", "created": 1, "model": model,
            "choices": [{"index": 0, "finish_reason": finish, "message": msg}],
            "usage": {"prompt_tokens": 20, "completion_tokens": 12, "total_tokens": 32}}


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8200, log_level="warning")
