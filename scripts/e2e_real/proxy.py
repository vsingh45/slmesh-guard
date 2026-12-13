"""Pass-through between the gateway and core. Logs every request body it forwards (the tap), and can be switched to answer
200 with a body that is not contract JSON (the fault, T7c). POST /_mode {"mode": "pass" | "garbage"}."""
import json
import os
import time

import httpx
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import Response

CORE = os.environ.get("CORE_URL", "http://slmesh-core:8000")
state = {"mode": "pass"}
app = FastAPI()
client = httpx.AsyncClient(timeout=30)


@app.post("/_mode")
async def mode(body: dict):
    state["mode"] = body["mode"]
    return state


@app.get("/v1/health")
async def health():
    r = await client.get(CORE + "/v1/health")
    return Response(r.content, r.status_code, media_type="application/json")


@app.post("/v1/guard/check")
async def check(request: Request):
    raw = await request.body()
    with open("/tap/core-requests.jsonl", "a") as f:
        f.write(json.dumps({"t": time.time(), "body": json.loads(raw)}) + "\n")
    if state["mode"] == "garbage":
        return Response("<html>not json</html>", 200, media_type="text/html")
    r = await client.post(CORE + "/v1/guard/check", content=raw,
                          headers={"Authorization": request.headers.get("authorization", ""), "Content-Type": "application/json"},
                          timeout=5)
    return Response(r.content, r.status_code, media_type="application/json")


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8100, log_level="warning")
