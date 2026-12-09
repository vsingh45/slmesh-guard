"""Run the same contract tests against the mock (default) or a real SLMesh core.

    pytest tests/contract                                   # in-process mock
    CONTRACT_TARGET=http://localhost:8000 CONTRACT_TOKEN=... pytest tests/contract   # real service

Tests marked `mock_only` need the mock's magic markers and are skipped for a real target.
"""
from __future__ import annotations

import os

import httpx
import pytest
from fastapi.testclient import TestClient

from mock_slmesh.app import build_app

TARGET = os.environ.get("CONTRACT_TARGET", "mock")
TOKEN = os.environ.get("CONTRACT_TOKEN", "contract-test-token")
MARGIN_MS = int(os.environ.get("CONTRACT_MARGIN_MS", "100"))  # network slack on top of deadline_ms + 50


def pytest_collection_modifyitems(config, items):
    if TARGET == "mock":
        return
    skip = pytest.mark.skip(reason="needs the mock's magic markers")
    for item in items:
        if "mock_only" in item.keywords:
            item.add_marker(skip)


@pytest.fixture(scope="session")
def core():
    if TARGET == "mock":
        with TestClient(build_app(TOKEN)) as c:
            yield c
    else:
        with httpx.Client(base_url=TARGET.rstrip("/")) as c:
            yield c


@pytest.fixture
def auth():
    return {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def payload():
    def make(**over):
        base = {"request_id": "req_contract1", "tenant_id": "ten_contract", "stage": "tool_output",
                "text": "Great battery life!", "checks": ["prompt_injection", "secrets_pii", "dangerous_tool_call", "exfiltration"],
                "allow_escalation": True, "deadline_ms": 180}
        base.update(over)
        return base
    return make
