"""A model provider that answers instantly, so a load test measures the gateway and not OpenAI."""
from fastapi import FastAPI

app = FastAPI()


@app.post("/v1/chat/completions")
async def chat(body: dict):
    return {"id": "chatcmpl-load", "object": "chat.completion", "created": 1, "model": body.get("model", "m"),
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": "Your order ships tomorrow and should arrive on Friday."}}],
            "usage": {"prompt_tokens": 20, "completion_tokens": 12, "total_tokens": 32}}
