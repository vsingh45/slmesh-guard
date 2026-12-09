#!/usr/bin/env python3
"""Gateway overhead under load, with the mock SLMesh core and an instant fake model provider.

    python scripts/loadtest.py                      # SQLite, in-process limiter
    LOAD_DATABASE_URL=postgresql://guard:pw@localhost:5432/guard LOAD_REDIS_URL=redis://localhost:6379/0 python scripts/loadtest.py

Starts everything itself on high local ports. Each request carries a user message and a tool result and gets an answer,
so the gateway makes three SLMesh checks (input, tool output, answer) plus three event writes per request.
Overhead = latency through the gateway minus latency of the same call straight to the fake provider.
Exit code 1 if p95 overhead is 20 ms or more at the reference rate (100 requests/s, about 300 SLMesh checks/s).
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
PORTS = {"core": 18001, "upstream": 18002, "gateway": 18080}
RATES = [10, 50, 100, 150]          # requests per second
REFERENCE_RATE = 100.0
SECONDS = float(os.environ.get("LOAD_SECONDS", "8"))
BUDGET_MS = 20.0
RETRIES: dict[str, int] = {}
BODY = {"model": "m", "messages": [
    {"role": "user", "content": "Where is order 8841? Check the system."},
    {"role": "assistant", "content": None, "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "lookup_order", "arguments": "{\"order_id\":\"8841\"}"}}]},
    {"role": "tool", "tool_call_id": "c1", "content": "Order 8841: shipped Dec 3 via UPS, tracking 1Z999AA10123456784, expected Friday. Customer note: please leave at the door."},
]}


def start(cmd: list[str], env: dict[str, str], log: Path) -> subprocess.Popen:
    return subprocess.Popen(cmd, cwd=ROOT, env={**os.environ, **env}, stdout=open(log, "w"), stderr=subprocess.STDOUT)


async def wait_up(url: str, tries: int = 60) -> None:
    async with httpx.AsyncClient() as c:
        for _ in range(tries):
            try:
                if (await c.get(url, timeout=1)).status_code < 500:
                    return
            except httpx.HTTPError:
                pass
            await asyncio.sleep(0.5)
    raise SystemExit(f"{url} did not come up")


async def hammer(url: str, headers: dict[str, str], concurrency: int, n: int) -> list[float]:
    """Closed loop: `concurrency` callers, each sending the next request as soon as the last returns (finds the ceiling)."""
    lat: list[float] = []
    sem = asyncio.Semaphore(concurrency)
    limits = httpx.Limits(max_connections=concurrency * 2, max_keepalive_connections=concurrency * 2)
    async with httpx.AsyncClient(limits=limits, timeout=30) as c:
        async def one() -> None:
            async with sem:
                t0 = time.perf_counter()
                r = await c.post(url, json=BODY, headers=headers)
                dt = (time.perf_counter() - t0) * 1000
                if r.status_code != 200:
                    raise SystemExit(f"{url} answered {r.status_code}: {r.text[:200]}")
                lat.append(dt)
        await asyncio.gather(*(one() for _ in range(n)))
    return lat


async def paced(url: str, headers: dict[str, str], rate: float, seconds: float) -> list[float]:
    """Open loop: requests start on a fixed schedule whatever the answers do, so a slow gateway can't hide by slowing the load.
    Latency is measured from the scheduled start, which includes any time spent queued."""
    lat: list[float] = []
    limits = httpx.Limits(max_connections=400, max_keepalive_connections=400)
    async with httpx.AsyncClient(limits=limits, timeout=30) as c:
        async def one(due: float) -> None:
            for attempt in range(4):   # a refused/reset connection is counted, retried, and reported; the clock keeps running
                try:
                    r = await c.post(url, json=BODY, headers=headers)
                    break
                except httpx.TransportError as e:
                    RETRIES[url] = RETRIES.get(url, 0) + 1
                    if attempt == 3:
                        raise SystemExit(f"{url}: {e!r} after {len(lat)} good requests") from e
                    await asyncio.sleep(0.05)
            if r.status_code != 200:
                raise SystemExit(f"{url} answered {r.status_code}: {r.text[:200]}")
            lat.append((time.perf_counter() - due) * 1000)
        start, tasks = time.perf_counter(), []
        for i in range(int(rate * seconds)):
            due = start + i / rate
            await asyncio.sleep(max(0.0, due - time.perf_counter()))
            tasks.append(asyncio.create_task(one(due)))
        await asyncio.gather(*tasks)
    return lat


def pct(xs: list[float], p: float) -> float:
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(len(xs) * p))]


async def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="guard-load-"))
    py = sys.executable
    db = os.environ.get("LOAD_DATABASE_URL") or str(tmp / "load.db")
    procs = [
        start([py, "-m", "uvicorn", "mock_slmesh.app:build_app", "--factory", "--port", str(PORTS["core"]), "--log-level", "warning"],
              {"SLMESH_SERVICE_TOKEN": "load"}, tmp / "core.log"),
        start([py, "-m", "uvicorn", "scripts.load.fake_upstream:app", "--port", str(PORTS["upstream"]), "--log-level", "warning"], {}, tmp / "up.log"),
        start([py, "-m", "uvicorn", "guard.app:build", "--factory", "--port", str(PORTS["gateway"]), "--log-level", "info"],
              {"GUARD_DB_PATH": db, "GUARD_ADMIN_TOKEN": "load-admin", "SLMESH_URL": f"http://127.0.0.1:{PORTS['core']}",
               "SLMESH_SERVICE_TOKEN": "load", "OPENAI_BASE_URL": f"http://127.0.0.1:{PORTS['upstream']}",
               "REDIS_URL": os.environ.get("LOAD_REDIS_URL", "")}, tmp / "gw.log"),
    ]
    try:
        await wait_up(f"http://127.0.0.1:{PORTS['core']}/v1/health")
        await wait_up(f"http://127.0.0.1:{PORTS['gateway']}/health")
        await wait_up(f"http://127.0.0.1:{PORTS['upstream']}/docs")
        gw, up = f"http://127.0.0.1:{PORTS['gateway']}", f"http://127.0.0.1:{PORTS['upstream']}"
        async with httpx.AsyncClient() as c:
            r = await c.post(f"{gw}/admin/tenants", headers={"Authorization": "Bearer load-admin"},
                             json={"name": "load", "policy_yaml": "rate_limit_rpm: 10000000\n"})
            key = r.json()["api_key"]
        gh = {"Authorization": f"Bearer {key}", "X-Upstream-Authorization": "Bearer sk-load-test", "X-Guard-Agent": "loadtest"}
        await hammer(f"{gw}/v1/chat/completions", gh, 8, 100)   # warm-up
        await hammer(f"{up}/v1/chat/completions", {}, 8, 100)

        rows, failed = [], False
        for rate in RATES:
            base = await paced(f"{up}/v1/chat/completions", {}, rate, SECONDS)
            via = await paced(f"{gw}/v1/chat/completions", gh, rate, SECONDS)
            over95 = pct(via, 0.95) - pct(base, 0.95)
            rows.append({"rate": rate, "n": len(via), "direct_p95": pct(base, .95), "gateway_p50": pct(via, .5), "gateway_p95": pct(via, .95),
                         "gateway_p99": pct(via, .99), "overhead_p50": pct(via, .5) - pct(base, .5), "overhead_p95": over95})
            if rate == REFERENCE_RATE and over95 >= BUDGET_MS:
                failed = True
        t0 = time.perf_counter()
        await hammer(f"{gw}/v1/chat/completions", gh, 32, 1500)
        ceiling = 1500 / (time.perf_counter() - t0)
        print(f"\nOpen loop: requests start on a fixed schedule for {SECONDS:.0f} s per row. Each request makes 3 SLMesh checks and 3 event writes.")
        print(f"db={'postgres' if '://' in db else 'sqlite'}, limiter={'redis' if os.environ.get('LOAD_REDIS_URL') else 'in-process'}, one gateway process, mock core and fake provider on localhost\n")
        print(f"{'req/s':>6} {'direct p95':>11} {'gateway p50':>12} {'gateway p95':>12} {'gateway p99':>12} {'overhead p50':>13} {'overhead p95':>13}")
        for r in rows:
            print(f"{r['rate']:>6.0f} {r['direct_p95']:>9.1f}ms {r['gateway_p50']:>10.1f}ms {r['gateway_p95']:>10.1f}ms {r['gateway_p99']:>10.1f}ms "
                  f"{r['overhead_p50']:>11.1f}ms {r['overhead_p95']:>11.1f}ms")
        print(f"\nClient retries after refused/reset connections: {sum(RETRIES.values())} of {sum(r['n'] for r in rows) * 2} requests")
        print(f"Ceiling (closed loop, 32 callers): about {ceiling:.0f} requests/s on one gateway process")
        ref = next(r for r in rows if r["rate"] == REFERENCE_RATE)
        print(f"reference ({REFERENCE_RATE:.0f} req/s): p95 overhead {ref['overhead_p95']:.1f} ms, budget {BUDGET_MS:.0f} ms -> {'FAIL' if failed else 'PASS'}")
        Path(tmp / "result.json").write_text(json.dumps(rows, indent=1))
        return 1 if failed else 0
    finally:
        for p in procs:
            p.terminate()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
