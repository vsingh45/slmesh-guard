from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from guard.app import create_app
from guard.config import Settings
from guard.slmesh_client import LocalRulesBackend
from guard.store import Store

ROOT = Path(__file__).resolve().parents[1]


class FakeUpstream:
    """Records what reached the provider and answers with a scripted reply."""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.reply: dict = {}

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append({"url": str(request.url), "headers": dict(request.headers), "body": json.loads(request.content)})
        return httpx.Response(200, json=self.reply)


@pytest.fixture
def upstream() -> FakeUpstream:
    return FakeUpstream()


def make_client(upstream: FakeUpstream, policy_path: str | None = None, backend=None, opt_in: bool = False):
    store = Store(":memory:")
    policy = (ROOT / policy_path).read_text() if policy_path else ""
    tid = store.create_tenant("Test", policy, training_opt_in=opt_in)
    key = store.create_api_key(tid)
    app = create_app(Settings(db_path=":memory:", admin_token="admin-secret"), backend=backend or LocalRulesBackend(),
                     upstream_client=httpx.AsyncClient(transport=httpx.MockTransport(upstream.handler)), store=store)
    client = TestClient(app)
    client.headers.update({"Authorization": f"Bearer {key}", "X-Upstream-Authorization": "Bearer sk-provider-test"})
    return client, store, tid


@pytest.fixture
def make():
    return make_client
