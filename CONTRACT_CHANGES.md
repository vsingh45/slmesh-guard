# Proposed contract changes (not applied; CONTRACT.md is unchanged)

None are blocking. Each needs your OK, and the core's builder, before anything moves to `/v2/`.

1. **`node: "rule"` is wrapper-only.** The gateway labels its own tool-rule decisions `rule`.
   Proposal: add one sentence to CONTRACT.md saying core never sends it. No code change either side.
2. **Result-level `decided_by`.** Today the gateway infers which node decided an event
   (the risk finding's node, else the deepest node that looked). Proposal: core may add an optional
   `decided_by: "cheap"|"slm"|"big"` to the response. Gateway uses it when present. Backward compatible.
3. **Invalid answers.** The gateway treats a 200 with a body that is not valid contract JSON as
   "guard unavailable" (fail_mode). Proposal: state this under *Errors and timeouts*. Behaviour already implemented.
