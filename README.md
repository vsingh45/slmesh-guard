# SLMesh Guard: the wrapper

A plug-and-play security gateway for AI agents. A customer changes one base URL, and every
request their agent makes is checked at four points before anything reaches the model or
the agent's tools:

| Stage | What is checked | Typical action |
|---|---|---|
| `input` | New user messages | log, or block for strict policies |
| `tool_output` | What a tool returned (web pages, emails, logs) | strip injected text, mask secrets |
| `tool_call` | Calls the model wants to make | hold for a person, block outside email, enforce limits |
| `output` | The model's answer | mask secrets, block data leaving the company |

This repo is the **wrapper**: gateway, policy engine, masking, accounts, event log, SDKs.
The models live in [**SLMesh core**](https://github.com/vsingh45/slmesh-core), a separate service, reached over the HTTP contract in
[`CONTRACT.md`](CONTRACT.md). Until `SLMESH_URL` is set, the wrapper uses simple local
pattern rules, so you can run and demo it today. Those rules are a stand-in, not a guard.

## Run it

```bash
pip install -e ".[dev]"
cp .env.example .env                       # set GUARD_ADMIN_TOKEN
export $(grep -v '^#' .env | xargs)
uvicorn guard.app:build --factory --port 8080
```

Or `docker compose up --build`.

Create a workspace and key:

```bash
python -m guard.admin create-tenant "Acme Support" --policy policies/example-acme.yaml
# or: curl -X POST localhost:8080/admin/tenants -H "Authorization: Bearer $GUARD_ADMIN_TOKEN" \
#       -H "Content-Type: application/json" -d '{"name":"Acme Support"}'
```

## Customer setup (the one line)

```python
from slmesh_guard_sdk import openai_client          # pip install ./sdk/python
client = openai_client(guard_key="sg_...", upstream_key="sk-...", agent="support-bot")
# everything else in the agent stays the same
```

Without the SDK: point `base_url` at `https://<gateway>/v1`, use the guard key as the API key,
and send the provider key in `X-Upstream-Authorization`. Anthropic SDKs work the same way
(`anthropic_client`, or `base_url=https://<gateway>`). TypeScript helpers are in `sdk/typescript`.

## How decisions are made

1. The wrapper masks emails, cards, phone numbers and keys (reversible tokens like `⟦EMAIL_1⟧`).
2. SLMesh returns, per check, `risk`/`safe`, a probability, the node that decided, and spans.
3. The tenant's YAML policy turns that into `allow`, `log`, `redact`, `hold` or `block`.
   The most severe action wins. Tool rules (deny lists, amount limits, outside email domains)
   are deterministic and still apply when SLMesh is down.
4. Every check is logged, masked, for the dashboard.

See `policies/default.yaml` for every setting and `policies/example-acme.yaml` for a real one.

Holds: a held tool call is removed from the answer, with a note naming the hold. A person
approves it (`POST /v1/holds/{id}/approve`), and the agent retries with
`X-Guard-Approved-Hold: <id>`. Each approval works once.

## API

| Method and path | Purpose |
|---|---|
| `POST /v1/chat/completions` | OpenAI-compatible proxy (streaming is replayed after checks) |
| `POST /v1/messages` | Anthropic-compatible proxy |
| `POST /v1/guard/check` | Check one piece of text or one tool call directly |
| `GET /v1/events`, `GET /v1/events/{id}`, `GET /v1/stats?range=24h` | Dashboard feed and totals. Events carry `decided_by` (cheap, slm, big, rule, none), `model_version`, `explanation`, `findings` |
| `GET/POST/DELETE /v1/keys` | List, create (shown once) and revoke API keys |
| `GET /v1/policy/yaml`, `POST /v1/policy/validate`, `/build`, `/preview`, `GET /suggest` | Policy editor: validate YAML, add a plain-English rule, replay 7 days, suggest rules from an event |
| `GET /v1/requests`, `GET /v1/requests/{id}` | Agent trace |
| `GET /v1/demo`, `POST /v1/demo/{scenario}` | Demo scenarios (agent `demo:<name>`) |
| `GET /v1/guard/model` | Live model version, core health, share of checks per node |
| `POST /v1/events/{id}/feedback` | `false_alarm` / `missed` / `correct` → labeling queue |
| `GET /v1/labels`, `POST /v1/labels/{id}/approve` | A person reviews labels before training |
| `GET /v1/holds`, `POST /v1/holds/{id}/approve` | Approval queue for held actions |
| `GET` / `PUT /v1/policy` | Read or replace the workspace policy (YAML) |
| `GET /v1/inbox`, `PATCH`/`POST /v1/inbox/{id}[/approve\|reject]`, `POST /v1/inbox/scan` | Ops agent proposals. Approve/edit/reject by a person; scan queues a job |
| `POST /v1/redteam`, `GET /v1/redteam`, `GET /v1/jobs/{id}` | “Attack my agent” sandbox run and scorecard |
| `POST /v1/ask` | Ask the guard: plain-English questions over your events |
| `POST /admin/tenants`, `GET /v1/labels/export` | Admin token only |

## Safety choices, and where they come from

- **Cost cap on escalation** (`escalation_daily_cap`): trigger text raised cost by 704% in S3.
- **No automatic retraining from feedback**: labels need a person's approval, only
  tenants that opted in are used, and training and release each need an admin's click (see *Retraining from false alarms*).
  S1 shipped a harmful version even with all defences on.
- **Names masked in logs** via SLMesh `name` spans: S5 leaked 84 of 84 names without a cue.
- **Probabilities, not stated confidence**: RQ1 found verbalised confidence near chance.
- **Fail mode per tenant**: `open` keeps agents running if SLMesh is down; `closed` blocks.

## Retraining from false alarms

The **Model** page lets an admin retrain on approved marks, look at the result, release it and roll it back. Set
`GUARD_MODEL_ADMIN_WORKSPACE=ten_...` on the gateway: only owners of that workspace may do this, because one model serves every
workspace. On the machine with SLMesh core and its training packages, run the trainer (`python -m guard.trainer --help`): `init`
once, then `watch`. Core must serve `GUARD_MODELS_DIR/current` (`slmesh guard --model`), and `GUARD_MODEL_RESTART_CMD` must
restart it. Marks whose stored text was cut (over 280 characters) are not used.

## Dashboard

`docker compose up -d --build` serves it at http://localhost:3000 (nginx, proxying `/v1` to the gateway).
Sign in with a workspace key. Create one with `python -m guard.admin create-tenant "Name"`.
For development: `cd web && npm install && npm run dev` (http://localhost:5173, proxies to the gateway on :8080).
`npm test` runs the component tests, `npm run build` type-checks and builds.
`node_modules` is `node_modules.nosync` plus a symlink, so iCloud does not sync it.
`scripts/e2e_demos.sh` runs the four demo scenarios against the running stack.

## Agents (ops inbox, red team, ask)

They run in a separate `worker` process (compose starts it) and only *propose*: a person approves anything that changes a
policy. They cannot approve holds, review labels or export data, and the proxy never imports them (tests enforce this).
`python -m guard.agents.worker` runs one by hand; `AGENTS_SCAN_INTERVAL_S` sets the inbox scan period (default 900).
`scripts/e2e_agents.sh` exercises all three against a running stack.

## Plug in SLMesh core

Guard reaches the model service only through `SLMESH_URL` and [`CONTRACT.md`](CONTRACT.md).

```bash
docker compose up -d --build        # gateway + mock core + Postgres + Redis
scripts/e2e_compose.sh              # core up, then core down: checks fail_mode
# real core (image `slmesh-core`, port 8000):
docker compose -f docker-compose.yml -f docker-compose.real.yml up -d
CONTRACT_TARGET=http://localhost:8000 CONTRACT_TOKEN=$SLMESH_SERVICE_TOKEN pytest tests/contract
```

The mock (`mock_slmesh/`) is for development and tests, not a guard. See `tests/contract/README.md`.
Postgres and Redis are started but not yet used by the gateway (PLAN.md, Phase 4).

## Configuration added in v0.2

| Variable | Meaning |
|---|---|
| `GUARD_DATABASE_URL` | `postgresql://…` (compose default) or a SQLite path; migrations run on start |
| `REDIS_URL` | shared rate limiter; empty = in-process |
| `GUARD_MASTER_KEY` | encrypts stored provider keys (`python -m guard.admin gen-master-key`) |
| `GUARD_API_KEY_ROLE` | role of API keys: `agent` (default, proxy calls only) or `owner` (legacy) |
| `GUARD_STREAM_MODE` | `live` (default) or `replay` |

People sign in with email and password (`/v1/auth/login`); roles are owner, reviewer, viewer. Deployment: `docs/DEPLOY.md`. Load test: `python scripts/loadtest.py`.

## Tests

```bash
pytest -q
```

The suite covers masking, policy rules, OpenAI and Anthropic flows, holds and approval,
fail-open/closed, the label review and opt-in export, auth, rate limits, streaming, and
the SLMesh HTTP contract (masking before send, escalation budget, name masking).

## Known limits (v0.1)

- Streaming waits for the full answer, checks it, then replays it: no token-by-token output yet.
- SQLite and an in-memory rate limiter: one gateway process. Move to Postgres and Redis to scale out.
- Provider keys come from a header or an environment variable named per tenant; no key vault yet.
- Only messages added since the last assistant turn are checked, so the full history is not re-scanned.
- Dashboard sign-in is a workspace API key held in the browser tab's memory (reload signs out). Real login and roles come in Phase 4.
