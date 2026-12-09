#!/usr/bin/env bash
# Phase 5 end to end: a goal run through the worker with the workspace's own stored key, ending in a pending proposal.
# Needs the compose stack with the worker pointed at the fake provider, and GUARD_MASTER_KEY set:
#   uvicorn scripts.e2e.fake_llm:app --port 18003 &
#   OPENAI_BASE_URL=http://host.docker.internal:18003 GUARD_MASTER_KEY=... docker compose up -d --build
#   scripts/e2e_dashboard_agent.sh
set -euo pipefail
GW=${GW:-http://localhost:8080}
LLM=${LLM:-http://localhost:18003}
ADMIN=${GUARD_ADMIN_TOKEN:-dev-admin-token-change-me}
j() { python3 -c "import sys,json; d=json.load(sys.stdin); print($1)"; }
expect() { [ "$2" = "$3" ] || { echo "FAIL $1: expected $3, got $2"; exit 1; }; echo "ok   $1 = $2"; }

NAME="e2e-agent-$RANDOM"; EMAIL="$NAME@e2e.test"
KEY=$(curl -fsS -X POST "$GW/admin/tenants" -H "Authorization: Bearer $ADMIN" -H 'Content-Type: application/json' \
  -d "{\"name\":\"$NAME\",\"owner_email\":\"$EMAIL\",\"owner_password\":\"e2e-password-123\"}" | j "d['api_key']")
TOKEN=$(curl -fsS -X POST "$GW/v1/auth/login" -H 'Content-Type: application/json' -d "{\"email\":\"$EMAIL\",\"password\":\"e2e-password-123\"}" | j "d['token']")
H=(-H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json')
A=(-H "Authorization: Bearer $KEY" -H 'Content-Type: application/json')

# Some repeated injections for the agent to find (the demo scenario goes through the real gateway and guard).
for _ in 1 2 3; do curl -fsS -X POST "$GW/v1/demo/poisoned-web-page" "${H[@]}" >/dev/null; done

expect "agent is off by default" "$(curl -fsS "$GW/v1/agent/settings" "${H[@]}" | j "d['enabled']")" False
CODE=$(curl -s -o /dev/null -w '%{http_code}' -X POST "$GW/v1/agent/runs" "${H[@]}" -d '{"goal":"stop the repeated injections"}'); expect "run refused while off" "$CODE" 409
curl -fsS -X PUT "$GW/v1/provider-keys/openai" "${H[@]}" -d '{"key":"sk-e2e-workspace-key-0001"}' >/dev/null
curl -fsS -X PUT "$GW/v1/agent/settings" "${H[@]}" -d '{"enabled":true,"runs_per_day":5}' >/dev/null
expect "agent token cannot start a run" "$(curl -s -o /dev/null -w '%{http_code}' -X POST "$GW/v1/agent/runs" "${A[@]}" -d '{"goal":"stop the repeated injections"}')" 403

RID=$(curl -fsS -X POST "$GW/v1/agent/runs" "${H[@]}" -d '{"goal":"stop the repeated injections"}' | j "d['run_id']")
for _ in $(seq 1 40); do S=$(curl -fsS "$GW/v1/agent/runs/$RID" "${H[@]}" | j "d['status']"); [ "$S" = done ] || [ "$S" = failed ] && break; sleep 1; done
R=$(curl -fsS "$GW/v1/agent/runs/$RID" "${H[@]}")
expect "run finished" "$(echo "$R" | j "d['status']")" done
expect "steps taken" "$(echo "$R" | j "[s['tool'] for s in d['steps']]")" "['get_stats', 'preview_rule', 'propose_rule']"
expect "tokens counted" "$(echo "$R" | j "d['tokens_in']+d['tokens_out']>0")" True
expect "used the workspace's own key" "$(curl -fsS "$LLM/seen" | j "set(d)=={'Bearer sk-e2e-workspace-key-0001'}")" True
expect "key not in the run record" "$(echo "$R$(curl -fsS "$GW/v1/audit" "${H[@]}")" | grep -c 'sk-e2e-workspace' || true)" 0

PID=$(echo "$R" | j "d['proposal_ids'][0]")
expect "proposal is pending" "$(curl -fsS "$GW/v1/inbox/$PID" "${H[@]}" | j "d['status']+' '+d['kind']")" "pending agent_rule"
expect "policy untouched by the agent" "$(curl -fsS "$GW/v1/policy/yaml" "${H[@]}" | j "d['is_default']")" True
expect "today lists it" "$(curl -fsS "$GW/v1/today" "${H[@]}" | j "d['needs_decision']['proposal_kinds'].get('agent_rule')")" 1
expect "a person approves" "$(curl -fsS -X POST "$GW/v1/inbox/$PID/approve" "${H[@]}" | j "d['status']")" approved
expect "policy changed only now" "$(curl -fsS "$GW/v1/policy/yaml" "${H[@]}" | j "d['is_default']")" False
echo PASS
