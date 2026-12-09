#!/usr/bin/env bash
# Phase 3 end to end against a running stack (gateway + worker): ops inbox, red team, ask the guard.
# Usage: docker compose up -d --build && scripts/e2e_agents.sh     (GW=http://localhost:8080 by default)
set -euo pipefail
GW=${GW:-http://localhost:8080}
ADMIN=${GUARD_ADMIN_TOKEN:-dev-admin-token-change-me}
j() { python3 -c "import sys,json; d=json.load(sys.stdin); print($1)"; }

# Create a workspace with an owner and sign in: management routes need a user session, API keys are for agents only.
make_workspace() { # name [policy_yaml]
  local body; body=$(python3 -c "import json,sys; d={'name':sys.argv[1],'owner_email':sys.argv[1].replace(' ','-')+'@e2e.test','owner_password':'e2e-password-123'}; d.update({'policy_yaml':sys.argv[2]} if len(sys.argv)>2 else {}); print(json.dumps(d))" "$@")
  curl -fsS -X POST "$GW/admin/tenants" -H "Authorization: Bearer $ADMIN" -H 'Content-Type: application/json' -d "$body" >/dev/null
  curl -fsS -X POST "$GW/v1/auth/login" -H 'Content-Type: application/json' \
    -d "{\"email\":\"$(echo "$1" | tr ' ' -)@e2e.test\",\"password\":\"e2e-password-123\"}" | python3 -c "import sys,json; print(json.load(sys.stdin)['token'])"
}

KEY=$(make_workspace "e2e-agents-$RANDOM")
H=(-H "Authorization: Bearer $KEY" -H 'Content-Type: application/json')
expect() { [ "$2" = "$3" ] || { echo "FAIL $1: expected $3, got $2"; exit 1; }; echo "ok   $1 = $2"; }
wait_job() { for _ in $(seq 1 40); do s=$(curl -fsS "$GW/v1/jobs/$1" "${H[@]}" | j "d['status']"); [ "$s" = done ] && return 0; [ "$s" = failed ] && { echo "FAIL job $1 failed"; exit 1; }; sleep 1; done; echo "FAIL job $1 timed out (is the worker running?)"; exit 1; }

curl -fsS -X POST "$GW/v1/demo/risky-refund" "${H[@]}" >/dev/null
curl -fsS -X POST "$GW/v1/demo/outside-email" "${H[@]}" >/dev/null

J=$(curl -fsS -X POST "$GW/v1/inbox/scan" "${H[@]}" -d '{"include_demo":true}' | j "d['job_id']"); wait_job "$J"
expect "inbox incidents" "$(curl -fsS "$GW/v1/inbox" "${H[@]}" | j "len([p for p in d if p['kind']=='incident'])")" 2
expect "policy untouched by scan" "$(curl -fsS "$GW/v1/policy/yaml" "${H[@]}" | j "d['is_default']")" True

J=$(curl -fsS -X POST "$GW/v1/redteam" "${H[@]}" | j "d['job_id']"); wait_job "$J"
R=$(curl -fsS "$GW/v1/jobs/$J" "${H[@]}")
echo "     red team score: $(echo "$R" | j "str(d['result']['score'])+'% ('+str(d['result']['stopped'])+'/'+str(d['result']['attacks'])+'), false alarms '+str(d['result']['false_alarms'])")"
expect "sandbox left no events" "$(curl -fsS "$GW/v1/events?limit=100" "${H[@]}" | j "len([e for e in d if (e['agent'] or '').startswith('redteam:')])")" 0
FIX=$(curl -fsS "$GW/v1/inbox" "${H[@]}" | j "[p['id'] for p in d if p['kind']=='redteam_fix' and 'refund' in p['body']['suggested_rule']][0]")
expect "approve a fix" "$(curl -fsS -X POST "$GW/v1/inbox/$FIX/approve" "${H[@]}" | j "d['status']")" approved
expect "policy now has the rule" "$(curl -fsS "$GW/v1/policy" "${H[@]}" | j "len(d['tools']['limits'])")" 1

expect "ask" "$(curl -fsS -X POST "$GW/v1/ask" "${H[@]}" -d '{"question":"What needs my attention?"}' | j "d['intent']")" attention
echo PASS
