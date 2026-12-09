# Contract tests for SLMesh core

These check `CONTRACT.md` (v1), not the gateway. They run in-process against the mock by default.

Run them against a real core:

```bash
CONTRACT_TARGET=http://localhost:8000 CONTRACT_TOKEN=<SLMESH_SERVICE_TOKEN> pytest tests/contract -q
```

What is checked: response schema (strict, no extra fields), `request_id` echo, stable `model_version`
that matches `/v1/health`, spans inside the text, all four stages, only requested checks returned,
no `big` node and `escalated: false` when `allow_escalation` is false, explanations only from
`slm`/`big`, bad token rejected (401/403), malformed requests get 422, and answers arrive within
`deadline_ms + 50 ms` (plus `CONTRACT_MARGIN_MS`, default 100, for network slack).

Tests marked `mock_only` use the mock's magic markers (`SLOW:<ms>`, `ESCALATE-ME`) and are skipped for a real target.
