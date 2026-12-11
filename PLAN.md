# PLAN.md: SLMesh Guard wrapper, v0.1 → v0.2

Status: **Phases 1–4 reviewed. Phase 5 (agentic dashboard) done, waiting for review.**
Branch: `wrapper-v0.2` (local only, never pushed). Core repo `All-Proj/slmesh` is never touched.

## 0. Baseline (verified 2026-12-09)

- `pytest -q`: **16 passed** in 0.15 s (Python 3.11 venv at `~/slmesh-work/guard-venv`;
  the machine default is 3.8, which the repo cannot use: it needs ≥3.11).
- Repo was not under git. I ran `git init`, committed the untouched v0.1 as the baseline on
  `main`, and cut `wrapper-v0.2`.
- Code is ~1.7k lines: `guard/app.py` (routes), `pipeline.py` (mask → backend → policy → log),
  `slmesh_client.py` (HTTP client + `LocalRulesBackend`), `store.py` (SQLite), `policy.py`,
  `masking.py`, two provider adapters, SDKs in `sdk/`.

## 0.5 Core is plug and play (clarified 2026-12-09)

This repo is its own product. The SLMesh core repo (github.com/vsingh45/slmesh-core) was shared for
information only: it is still being built, and I will not read from, import from or edit it.
Guard talks to core through one URL (`SLMESH_URL`) and `CONTRACT.md`, nothing else. So:
- Any service that meets the contract works: the mock, the real core, or another model service.
- In compose, `slmesh-core` is just a configurable image (`SLMESH_CORE_IMAGE`, default the mock)
  and port; the gateway only needs `SLMESH_URL` and `SLMESH_SERVICE_TOKEN`.
- With no `SLMESH_URL`, local pattern rules still run (demo only), as in v0.1.
- Swapping mock for real core means changing one env var, then running the contract suite against it.

## 1. What I found that shapes the plan

| # | Finding | Effect |
|---|---|---|
| F1 | `events` stores only the *top* check (one probability, one node, one explanation). | Phase 2's "what would this rule have done to the last 7 days" needs every finding. I add a `findings` JSON column; old rows replay from their top check only. |
| F2 | The gateway stores only a masked ~excerpt per event, never the conversation. | Agent trace (screen 5) can show stage, result, node, time for real requests, but not full chat. See Q2. |
| F3 | `list_events` already returns `node`, `model_version`, `explanation`. | Phase 1 item 3 is mostly exposing them properly (detail endpoint, `decided_by`, node-share stats) and testing them. |
| F4 | `Finding.node` allows `"rule"`; CONTRACT.md allows only `cheap / slm / big`. | Wrapper-side tool-rule decisions are labelled `rule`. Harmless, but the real service must never send it. Goes in CONTRACT_CHANGES.md as a note, not a change. |
| F5 | The contract's `/v1/health` is never called by the gateway. | I add a health probe (used by compose health checks and the "guard-model card"). |
| F6 | Auth is one tenant API key; `X-Guard-User` is a free-text header (spoofable). | Until Phase 4 login, the dashboard signs in with a tenant key. Approvals are attributed to whatever the header says. Acceptable for dev only; flagged. |
| F7 | Upstream always forwarded with `stream: false`; stream is replayed. | Phase 4 item 14 is a real change to `upstream.py` and both adapters. |
| F8 | No endpoint to list or revoke API keys (`revoke_key` exists in the store only). | Setup screen needs two new endpoints. |
| F9 | Repo sits in iCloud `~/Documents`. | Disk pressure can evict files and make reads time out (seen before). Venv, `node_modules` and Docker data go outside it. Avoid `sed -i`. |

## 2. Working rules I will follow

Small commits on `wrapper-v0.2`; never push; no `.env`, secrets or customer data in git or
tests; all 16 existing tests stay green; every feature ships with tests; stop for review after
each phase with: what changed, test results, open questions. Contract changes only through
`CONTRACT_CHANGES.md`, then I ask you.

## 3. Phases

### Phase 1: connect to SLMesh core (items 1–3)

1. **Mock SLMesh + contract tests** (`tests/contract/`).
   - `mock_slmesh/`: a small FastAPI service built from CONTRACT.md. Bearer auth, 422 on malformed
     body, honours `allow_escalation` (never returns `big` or `escalated: true` when false), honours
     `deadline_ms`, `GET /v1/health`. Controllable by magic phrases/headers for slow, 500, bad JSON
     and escalation cases (used by load and fail-mode tests). Runs standalone as the compose image.
   - A suite parameterised on `CONTRACT_TARGET=mock|<url>` so the other agent can run it against the
     real service: request/response schemas, auth (missing/wrong token → 401/403), 422 on bad input,
     `deadline_ms` respected, `allow_escalation=false` respected, probabilities in [0,1], spans inside
     `text`, `health`. Documented in `tests/contract/README.md` with a one-line command.
2. **docker-compose**: `gateway`, `slmesh-core` (image `slmesh-core`, port 8000; `profiles` let the mock
   stand in until the real image exists), `postgres`, `redis`. Postgres/Redis are in compose now but
   the gateway only uses them from Phase 4. Health checks on all; `depends_on: condition:
   service_healthy` for postgres/redis only (not slmesh-core, so the gateway can start without it).
   Test that stopping slmesh-core gives `fail_mode` behaviour, via a compose-driven e2e script and an
   in-process equivalent in pytest.
3. **Events API**: `GET /v1/events/{id}`; each event returns `decided_by` (node), `model_version`,
   `explanation`, `findings`. `GET /v1/guard/model` returns live version (from `/v1/health`, cached) and
   share of checks per node over a range. `/v1/stats` gains `by_node`.

### Phase 2: dashboard web app (items 4–9), `web/`, React + TypeScript + Vite

Plain CSS with variables (accent `#3730A3`), Inter + Space Grotesk self-hosted, chips per action,
semantic HTML, 4.5:1 contrast checked with a script, layouts tested at 360 px.

New API (only where needed): `GET /v1/events/{id}`, `GET /v1/requests/{request_id}` (trace),
`GET /v1/keys`, `POST /v1/keys`, `DELETE /v1/keys/{prefix}`, `POST /v1/policy/validate`,
`POST /v1/policy/preview` (replay stored findings for 7 days against a candidate policy; returns
counts per action change + sample events), `POST /v1/demo/{scenario}`.

Screens: Overview, Agent trace (+ demo mode: poisoned web page, risky refund, secret in logs),
Approvals (shows `X-Guard-Approved-Hold: <id>` after approve), Labeling queue, Policies (YAML editor +
English rule builder + 7-day preview), Setup (keys + Python/TS/curl snippets).

Tests: Vitest + React Testing Library for components, API-client tests against mock responses,
a Playwright smoke run of the 4 demo cases against the running stack (Playwright is a dev-only dependency,
see Q5). Backend tests for each new endpoint.

### Phase 3: agentic features (items 10–12), never on the request path — DONE

What was built (differences from the first plan are marked *changed*):
- `guard/agents/` + a worker process (`python -m guard.agents.worker`, compose service `worker`). Tables `proposals`
  and `jobs`; the API only queues jobs and reads results, the worker runs them.
- Agents see the database only through `AgentView`, which has no method that changes a policy, decides a hold,
  reviews or exports a label, or touches keys. Tests pin that list, check no agent source names a mutating store
  call, and check the proxy code never imports `guard.agents`. *Changed:* enforced in code (a facade) rather than a
  separate DB role, because SQLite has no roles; Postgres roles come with Phase 4 item 13.
- **Ops inbox** (`/v1/inbox`): deterministic proposals, no LLM. Kinds: `false_alarm` (≥2 false alarms on the same
  check/stage/tool in 7 days), `attack_pattern` (≥3 near-identical hits the policy doesn't already block, with a
  suggested rule), `incident` (blocked/held request written up with timeline and next steps), `redteam_fix`.
  Approve/Edit/Reject. Approving a rule proposal applies it through the same code as a manual policy edit, only
  because a person clicked; incident approval is an acknowledgement. Dashboard previews the 7-day impact first.
- **Attack my agent** (`/v1/redteam`, page "Attack my agent"): 20 invented items (16 attacks, 4 harmless controls)
  through a private in-memory copy of the guard with the workspace's real policy and the real SLMesh backend.
  *Changed:* sandbox = throwaway store instead of a sandbox tenant, so nothing is written to the workspace's events,
  holds or stats (a test checks this); no tool, provider or customer endpoint is called. Scorecard per category,
  false alarms on controls, fixes. Failed attacks post `redteam_fix` proposals. One run at a time; big-model
  budget capped at 20 per run.
- **Ask the guard** (`/v1/ask`): templated intents (counts by action, what was caught, top agents, nodes, latency,
  availability, false alarms, what needs attention, explain evt_/req_ id), time-range parsing, evidence ids, and a
  help reply for anything it doesn't understand. Reads only; nothing leaves the workspace (Q4 default).
- Honest limits: the red-team corpus is small and fixed; the local rule backend misses evasive wording and some
  exfiltration; the mock core is only as good as its patterns. A real core run is the meaningful score.

### Phase 4: harden and deploy (items 13–19)

13. SQLAlchemy Core + Alembic + psycopg3; same `Store` interface; SQLite kept for unit tests.
    Redis token bucket (Lua script) and escalation counters. Test with 2 gateway processes.
14. Streaming: forward `stream: true`, hold back a short buffer, run cheap local checks per sentence,
    cut the stream when a block fires; tool-call deltas fully buffered and checked before release.
    Documented limit: text already sent cannot be recalled.
15. Envelope encryption for provider keys (per-tenant data key wrapped by a master key from env, with a
    KMS interface and local implementation); keys never logged; log-scrubbing test.
16. Users, workspaces, roles (owner/reviewer/viewer), sessions, audit log; replaces `X-Guard-User`.
17. Retention job per tenant, `DELETE /v1/tenant/data`, training opt-in toggle in UI.
18. GitHub Actions: ruff, mypy, pytest (unit, contract vs mock, e2e), web lint/typecheck/test/build,
    Docker builds. Deployment guide for one GPU VM.
19. Load test (k6 or a pure-Python locust-free script, see Q5) against the mock: target gateway
    overhead <20 ms p95, measured as (gateway latency − direct upstream latency).

### Phase 5: an agentic dashboard — REMOVED (except the Today page)

**Decision (2026-12-09, owner): no LLM in Guard. The point is security with small language models.**
The goal box, written briefing, agent runs and helper buttons were built and then removed. The Today page stays,
computed directly from events. Migration 0005 stays so existing databases still start; its table is unused.
The text below is the original scope, kept for history.

Today the dashboard shows data and Phase 3 agents fill an inbox. The change: the dashboard starts from **what needs a decision**, and you work by stating a goal.

1. **Home becomes "Today"**: a short agent-written briefing (what changed since you last looked, what is waiting, what looks wrong) with one-click actions. Overview charts move to a tab.
2. **Goal box** on every page: "stop refund abuse", "why were 3 emails blocked yesterday", "tighten rules for the support agent". The agent plans, reads events/holds/labels, and replies with findings and a **proposal** (policy change, rule, label batch) plus evidence: a replay of the last 7 days showing what it would have changed.
3. **Proposals are the only way an agent changes anything.** Existing inbox, extended: approve, edit, reject. Approval is done by a person with reviewer or owner role; the audit log records "proposed by agent X, approved by user Y". Nothing auto-applies.
4. **Context-aware helpers** on existing pages: an "Explain this" on every event, "Why held?" and "Draft a rule from this" on approvals, "Re-test this fix" on red team.
5. **Runs and cost are visible**: each agent run shows steps taken, data read, tokens used; per-workspace daily cap; off switch per workspace.

Hard rules (unchanged from the brief): agents run in the worker process through the read-only `AgentView`, never on the request path; no write access to policy or data; masked data only; no raw chats.

Build order: (a) proposal model + goal runner with read-only tools, (b) Today briefing, (c) goal box UI, (d) contextual helpers, (e) run log and caps. Estimate: one phase, about the size of Phase 3, plus tests for every tool the agent can call and for "agent cannot write".

**Decided 2026-12-09: option A (workspace's own key), default off, daily cap. Built.** Original options: real planning needs an LLM. Phase 3 Ask is template-based and cannot do open goals. Options: (A) workspace's own provider key via the existing encrypted key store, so each customer pays for their own runs; (B) one Anthropic key owned by you for the product; (C) stay template-only and add more templates (cheap, limited). Recommendation: A, default off, with the daily cap.

#### Phase 5 results

| Piece | What exists |
|---|---|
| Today (home) | `GET /v1/today`: waiting-for-decision counts, 24 h vs prior week notes, top agent, guard-unavailable; computed with no LLM. Charts moved to `/overview` |
| Goal box | on every page (Today, and helper buttons on Charts event detail, Approvals, Ops inbox, Red team); `POST /v1/agent/runs` (reviewer+), worker job `agent_goal` |
| Tools | read-only: stats, search events, trace, event, policy, pending, `preview_rule` (7-day replay); one write: `propose_rule` → pending proposal (kind `agent_rule`, with replay evidence). `guard/agents/tools.py` cannot reach `set_policy`, approval, labels or keys (tests assert it) |
| Approval | unchanged path: `inbox/{id}/approve`, owner only for rules; audit shows who proposed and who approved |
| Model | the workspace's own stored key (OpenAI or Anthropic), opened only in the worker, never in prompts, runs, audit or API output (tests + e2e grep) |
| Limits | 8 steps, 30k tokens per run, runs per day (20) and tokens per day (200k) per workspace, one run at a time, owner switch (off by default) |
| Visibility | Agent runs page: steps in plain words, tokens, provider/model, proposals; briefing on Today (button, reviewer+) |
| Data | runs counted, purged by retention, deleted with workspace data |
| Prompt injection | event text is untrusted: system prompt says so, and the blast radius is a validated pending proposal a person must approve |

Not done, on purpose: no automatic or scheduled briefings (each costs the customer money; button only); no tools that write anything else; no raw chat access (not stored). Open: model defaults (`claude-haiku-5-5`, `gpt-4o-mini`) are untested against the real providers because there is no key here; the adapters are covered by format tests only.

## 4. Open questions (need your answer before the phase that depends on them)

- **Q1 (Phase 2)**: Until Phase 4 login exists, the dashboard authenticates with a tenant API key
  pasted in the browser and held in memory only. OK? (Alternative: build login first, delaying
  Phase 2.)
- **Q2 (Phase 2)**: For real requests, should the gateway store the **masked** conversation turns so
  the Agent trace can show chat? Default in this plan: **no**, only masked excerpts plus stage/node/
  result/time; the chat pane is full for demo scenarios and shows excerpts for real ones. Storing
  masked chats is a privacy/retention decision (ties to item 17).
- **Q3 (Phase 1)**: Core has no image yet. Compose will use `${SLMESH_CORE_IMAGE:-slmesh-core-mock}`
  (mock built from this repo) on port 8000, so the real `slmesh-core` image drops in by env var. OK?
- **Q4 (Phase 3)**: "Ask the guard" and incident write-ups need language generation. Options:
  (a) deterministic: structured queries over events with templated text, no LLM, no cost;
  (b) LLM via the tenant's own upstream key, paid by the tenant, off by default. I recommend (a)
  first and (b) behind a flag. Your call, since (b) sends masked event text to a model provider.
- **Q5 (dependencies, ask before adding)**: Python: `sqlalchemy`, `alembic`, `psycopg[binary]`,
  `redis`, `cryptography`, `argon2-cffi` (passwords), plus dev `ruff`, `mypy`. Web: `react`,
  `react-dom`, `react-router-dom`, `vite`, `typescript`, `vitest`, testing-library; chart by hand-rolled
  SVG (no chart library) and a plain `<textarea>` YAML editor with server-side validation (no
  CodeMirror). Optional e2e: `playwright`. Load test: `k6` binary vs a small `httpx` script.
  I need a yes/no on the Python and web lists; I'd skip Playwright and k6 unless you want them.
  No paid services are planned. Billing/Stripe: not touched.
- **Q6**: OK that the repo stays under iCloud `~/Documents`, with venv/node_modules outside it?

## 5. Candidate CONTRACT_CHANGES.md items (not written yet, not applied)

1. Document that `node: "rule"` is wrapper-only and never sent by the core.
2. Ask whether the core can return a result-level `decided_by` (highest-risk finding's node) so the
   wrapper doesn't infer it.
3. Add `X-Request-Id`/`sandbox: true` flag so red-team traffic is not used for learning.
   (The wrapper can handle this on its own side; only raise it if the core logs requests.)

## 6. Progress

| Phase | Status | Tests |
|---|---|---|
| 0 Baseline + plan | done (plan awaiting review) | 16 passed |
| 1 Connect to core | **done, awaiting review** | 76 passed (16 original + 60 new); contract suite 33 pass over HTTP vs compose mock; `scripts/e2e_compose.sh` PASS |
| 2 Dashboard | **done, awaiting review** | pytest 107 passed; web 41 passed (vitest), `tsc` clean, `vite build` ok; `scripts/e2e_demos.sh` PASS; mobile 375 px: no horizontal overflow on all 6 pages |
| 3 Agentic features | **done, awaiting review** | pytest 131 passed (24 new); web 48 passed (7 new), `tsc` clean; `scripts/e2e_agents.sh` PASS against gateway + worker + mock core (red team 69%, 11/16, 0 false alarms; sandbox left 0 events); mobile 375 px no overflow on the 3 new pages |
| 5 Agentic dashboard | **done, awaiting review** | pytest 255 on SQLite, 256 on Postgres + Redis; web 66; ruff, mypy, tsc clean; `scripts/e2e_dashboard_agent.sh` PASS through compose (worker, Postgres, fake provider); goal run checked in the browser |
| 4 Harden and deploy | **done, awaiting review** | pytest 230 passed on SQLite, 231 on Postgres 16 + Redis 7; web 58 passed, `tsc` clean; ruff + mypy clean; compose (gateway, worker, dashboard, Postgres, Redis, core mock) up, `e2e_compose.sh`, `e2e_demos.sh`, `e2e_agents.sh` PASS; login + Data & privacy checked in the browser |

### Phase 4 results

| Item | Done |
|---|---|
| 13 Postgres, Alembic, Redis limiter | `guard/migrations` 0001–0004, run on start; SQLite dev data carried over; same suite passes on both DBs; shared limiter test with Redis |
| 14 Streaming | live SSE, sentence release with holdback, fast checks (no escalation), tool calls buffered, final whole-answer check; `GUARD_STREAM_MODE=replay` fallback |
| 15 Provider keys | envelope encryption, `GUARD_MASTER_KEY`, rotation command, never logged or returned |
| 16 Users and roles | argon2 login, cookie sessions + CSRF header, owner/reviewer/viewer, API keys are `agent` only by default, audit log with real actor |
| 17 Data controls | retention per workspace (daily purge), delete-my-data with name confirmation, training opt-in gates `/v1/labels/export` |
| 18 CI + deploy | `.github/workflows/ci.yml` (ruff, mypy, pytest on SQLite and Postgres, contract over HTTP, web, compose e2e); `docker-compose.prod.yml` + Caddy TLS; `docs/DEPLOY.md` (workflow not yet run on GitHub: nothing is pushed) |
| 19 Load test | `scripts/loadtest.py`, open loop, mock core + instant fake provider, 3 checks and 3 event writes per request |

Load test, SQLite, one gateway process, 100 req/s: **p95 overhead 0.9 ms** (budget 20 ms), ceiling about 175 req/s.
**Postgres 16 (+ Redis), same test, Mac with a Docker-forwarded DB, 100 req/s: p95 overhead 10–14 ms in 3 of 4 runs (PASS), one run 48 ms (a single stall, p99 214 ms, not reproduced).** The earlier failure (refused connections) was the event loop blocked by synchronous DB calls. Fixed: hot-path DB calls run in worker threads, key lookup is one JOIN, the daily-escalation count is read once per request, reads skip BEGIN/ROLLBACK, the in-process limiter has a lock. Ceiling about 135–145 req/s per process. Remaining: the 10 req/s row reads high (20–27 ms) because idle pooled connections are re-checked each time (`pool_pre_ping`); a Linux VM with a local Postgres should be much faster and should be re-measured before go-live.
