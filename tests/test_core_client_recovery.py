"""The gateway must recover by itself when its connection pool to core jams (seen after an overload, E2E round 2)."""
import asyncio

import httpx
import pytest

from guard.models import CheckRequest
from guard.slmesh_client import GuardUnavailable, SLMeshHTTPClient

REQ = CheckRequest(request_id="r", tenant_id="t", stage="input", text="hello", checks=["prompt_injection"], deadline_ms=180)


def jammed(request):
    raise httpx.PoolTimeout("no free connection")


def healthy(request):
    return httpx.Response(200, json={"request_id": "r", "model_version": "m", "latency_ms": 1, "findings": []})


def client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_a_jammed_pool_is_replaced_once_core_has_been_silent():
    async def run():
        made = []

        def new():
            made.append(client(healthy))
            return made[-1]

        old = client(jammed)
        core = SLMeshHTTPClient("http://core", client=old, new_client=new)
        with pytest.raises(GuardUnavailable):  # busy for a moment: keep the pool
            await core.check(REQ)
        assert not made
        core._answered_at -= core.STUCK_AFTER_S + 1
        with pytest.raises(GuardUnavailable):  # silent for too long: replace it
            await core.check(REQ)
        assert len(made) == 1
        assert (await core.check(REQ)).model_version == "m"
        await asyncio.sleep(0)
        assert old.is_closed

    asyncio.run(run())


def test_other_failures_keep_the_pool():
    async def run():
        def refused(request):
            raise httpx.ConnectError("refused")

        made = []
        core = SLMeshHTTPClient("http://core", client=client(refused), new_client=lambda: made.append(1))
        core._answered_at -= 60
        with pytest.raises(GuardUnavailable):
            await core.check(REQ)
        assert not made

    asyncio.run(run())
