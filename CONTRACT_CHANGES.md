# Proposed contract changes (not applied; CONTRACT.md is unchanged)

None are blocking. Each needs your OK, and the core's builder, before anything moves to `/v2/`.

1. **`node: "rule"` is wrapper-only.** The gateway labels its own tool-rule decisions `rule`.
   Proposal: add one sentence to CONTRACT.md saying core never sends it. No code change either side.
2. **Result-level `decided_by`.** Today the gateway infers which node decided an event
   (the risk finding's node, else the deepest node that looked). Proposal: core may add an optional
   `decided_by: "cheap"|"slm"|"big"` to the response. Gateway uses it when present. Backward compatible.
3. **Invalid answers.** The gateway treats a 200 with a body that is not valid contract JSON as
   "guard unavailable" (fail_mode). Proposal: state this under *Errors and timeouts*. Behaviour already implemented.

4. **Approved holds cover the exact call (applied 2026-12-21, author approved).** `X-Guard-Approved-Hold` used to let any call of
   the same tool through once. It now lets through only a call with the same arguments as the held one (a salted digest of the
   exact arguments is stored with the hold, migration 0006). Holds made before this change have no digest and cannot be used:
   the agent's call is held again. Core and CONTRACT.md are not affected; this is gateway behaviour only.

5. **Retraining on an admin's click (2026-12-24, author asked).** New dashboard endpoints `GET /v1/models`, `POST /v1/models/train`
   and `POST /v1/models/{id}/release|rollback`, table `model_jobs` (migration 0007) and `guard/trainer.py`, which runs core's
   `research/guard/adapt.py`. Core and CONTRACT.md are not changed.
