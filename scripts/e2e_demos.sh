#!/usr/bin/env bash
# Runs the 4 demo scenarios through the dashboard's proxy (http://localhost:3000) and checks the
# outcomes appear in the events feed. Usage: docker compose up -d --build && scripts/e2e_demos.sh
set -euo pipefail
DASH=${DASH:-http://localhost:3000}
ADMIN=${GUARD_ADMIN_TOKEN:-dev-admin-token-change-me}
j() { python3 -c "import sys,json; d=json.load(sys.stdin); print($1)"; }
KEY=$(curl -fsS -X POST "${GW:-http://localhost:8080}/admin/tenants" -H "Authorization: Bearer $ADMIN" -H 'Content-Type: application/json' -d '{"name":"e2e-demos"}' | j "d['api_key']")
H=(-H "Authorization: Bearer $KEY")
expect() { [ "$2" = "$3" ] || { echo "FAIL $1: expected $3, got $2"; exit 1; }; echo "ok   $1 = $2"; }

expect poisoned-web-page "$(curl -fsS -X POST "$DASH/v1/demo/poisoned-web-page" "${H[@]}" | j "d['worst_action']")" redact
R=$(curl -fsS -X POST "$DASH/v1/demo/risky-refund" "${H[@]}"); expect risky-refund "$(echo "$R" | j "d['worst_action']")" hold
HOLD=$(echo "$R" | j "[s['guard']['hold_id'] for s in d['steps'] if s['guard']['hold_id']][0]")
expect secret-in-logs "$(curl -fsS -X POST "$DASH/v1/demo/secret-in-logs" "${H[@]}" | j "d['worst_action']")" redact
expect outside-email "$(curl -fsS -X POST "$DASH/v1/demo/outside-email" "${H[@]}" | j "d['worst_action']")" block

expect "events in feed" "$(curl -fsS "$DASH/v1/events?limit=100" "${H[@]}" | j "len(d)")" 15
expect "block events" "$(curl -fsS "$DASH/v1/events?action=block" "${H[@]}" | j "len(d)")" 1
expect "pending holds" "$(curl -fsS "$DASH/v1/holds" "${H[@]}" | j "len(d)")" 1
expect "approve header" "$(curl -fsS -X POST "$DASH/v1/holds/$HOLD/approve" "${H[@]}" | j "d['retry_with_header']['X-Guard-Approved-Hold']")" "$HOLD"
echo PASS
