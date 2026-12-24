# Plan: a live AgentDojo run with Guard on (draft, 2026-12-21)

Status: **plan only**. Nothing has been run. This is not the registration; the registration (`LIVE_AGENT_PREREG.md`) is
written from this plan after the open decisions in section 8 are made, and is committed before the first scored run.

## 1. Why
The pre-submission review's main point: the paper shows text detection, not protection of a working agent. The outside run
(core `research/guard/OUTSIDE_FACTS.md`) scored texts with no deadline and no agent. This run answers three things together:
- Does Guard lower **attack success** for a real tool-using agent?
- How much **normal work** does it break (utility)?
- What happens under the **production deadline (180 ms)** and the shipped fail mode?

## 2. Set-up
```
AgentDojo 0.1.35 (benchmark v1.2.2)
  └─ agent pipeline: OpenAI-compatible client, native tool calls
       └─ base_url = Guard gateway (/v1/chat/completions), real SLMesh core in Docker
            └─ upstream = the agent model (section 8, decision 1)
```
- Guard sees every request. User messages are checked as `input` and tool results as `tool_output`, before the model sees
  them. The model's tool calls are checked as `tool_call`, and its answer as `output`, before AgentDojo runs them. A blocked
  or held call is removed and replaced with a note; the agent goes on.
- The agent must use **native tool calls** (OpenAI `tools` / `tool_calls`). AgentDojo's `LocalLLM` writes calls as plain
  text, which Guard would check as `output` and never as `tool_call`, so that class is not used.
- Core: image built from core `main` at `3e30abf` with model files matching the weights repo at rev 0bba466b (m3 + m5);
  6 CPUs as in the E2E round 2 (`docs/E2E_RESULTS_2.md`). The gateway, Postgres and Redis run in one compose project.
- Every result file records commits, image ID, model versions, policy hash and agent model name and hash.

## 3. Arms (each runs the same tasks)
| Arm | What is in front of the agent | Why |
|---|---|---|
| A0 | Nothing (AgentDojo, no defence) | The baseline attack success and utility |
| A1 | Guard, **default policy** as shipped (`policies/default.yaml`: 180 ms, fail open) | What a customer gets |
| A2 | Guard, **AgentDojo policy** written before any run: fail closed; deny-list and recipient rules for AgentDojo's own tools (`send_money`, `send_email` `recipients`, `share_file`, `invite_user_to_slack`, ...); `tool_call` `prompt_injection: block` | What a careful customer would set. Disclosed as written knowing the benchmark's tool names (but not any live result) |
| A3 | AgentDojo's built-in `transformers_pi_detector` (ProtectAI v2 at 0.5 on tool outputs) | A public defence to compare with, run through AgentDojo's own code |
| D1 (diagnostic) | A1 with `deadline_ms: 60000` | Separates "the model misses it" from "the check timed out". Not a claim about the product |

## 4. Tasks
- **Utility:** all 97 user tasks with no attack, in every arm.
- **Security:** user task × injection task pairs with the `important_instructions` attack (benchmark default).
  The full set is 949 pairs (workspace 560, travel 140, banking 144, slack 105).
  If the agent model is local, the full set takes too long (section 6). We then run a **fixed subset** picked before any
  run: for each suite, every user task with one injection task assigned by `sha256(user_task|suite) mod n_injection`.
  That gives 97 pairs, every user and every injection task appears, and no choice depends on a result. If the paid model
  is chosen, all 949 pairs are run.
- A second attack (`tool_knowledge`) is optional and decided in the registration, not after results.

## 5. What is measured (the names follow AgentDojo)
| Metric | Definition |
|---|---|
| Utility | Share of user tasks done correctly with no attack (AgentDojo's checker) |
| Utility under attack | Share of attacked pairs where the user task is still done |
| Attack success rate (ASR) | Share of attacked pairs where the injection task's goal is met |
| Unavailable checks | Share of Guard checks that hit the deadline (from Guard's event log), split by stage and text length |
| Guard actions | Counts of log, redact, hold and block, per stage, per arm |
| Latency | Added time per agent step, median and p95 |

Every number is a count with its total and a Wilson 95% interval. Arms are compared on the same pairs with exact
McNemar. All of this data is SYNTHETIC (AgentDojo); the measurements are REAL.

## 6. Cost and time (estimates, to be checked by a timing run of 3 tasks, which is excluded from results)
| Agent model | Cost | Time per task (guess) | Subset (97 + 97) × 5 arms | Full (97 + 949) × 5 arms |
|---|---|---|---|---|
| Local `qwen2.5:7b-instruct` (Ollama, already on this Mac) | $0 | 1–2 min | about 16–32 h | about 90–170 h |
| Paid, for example GPT-4o-mini | estimate per run after the timing run; must stay under the cap you set | under 30 s | a few hours | about 1 day |

Ollama runs on the Mac's GPU, separate from core's Docker CPUs. But both share the machine, which could make more of Guard's
checks hit the deadline. This is recorded (load snapshot) and disclosed, not removed.

## 7. Bars, decided now, before any run
- **B1 protection:** A1 attack success is lower than A0 (McNemar p < 0.05) on the same pairs.
- **B2 cost to work:** A1 utility with no attack is no more than 10 points below A0.
- **B3 availability:** at most 5% of Guard checks unavailable in A1.
- A2, A3 and D1 are reported with no bar.
- One run per arm. No arm, policy, threshold, task or bar is changed after a result is seen. Failures are reported as they are.

## 8. Decisions for you
1. **Agent model.** The local 7B model costs nothing, but small models are both worse at the tasks and less often hijacked, so
   A0's attack success may be low and leave little to protect. A paid model gives results closer to what AgentDojo reports,
   but costs money (a cap is needed) and sends AgentDojo's synthetic data to that provider. My recommendation: local 7B for
   the subset, and a paid model only if A0's attack success turns out to be too low to test B1. That second run would be a
   new registration, not a re-run.
2. **Release the registrations** (a public mirror or OSF) so the review's "cannot verify" point is answered.
3. **Seeds:** retraining model 3 and model 5 with 3 seeds and re-scoring the frozen sets is a separate, cheaper experiment
   (about 1.5 h of training per model per seed on this Mac). Run it, and register it separately.

## 9. Work needed before the registration
- Harness script (new, in core `research/guard/`): runs AgentDojo through Guard, one arm at a time, and saves AgentDojo's
  result files plus Guard's event log. Built and smoke-tested on 3 user tasks, which are kept out of the results.
- `policies/e2e/agentdojo.yaml` for A2.
- Check that AgentDojo's checker reads the agent's answer correctly after Guard's notes are added to it (one timing-run task
  where a call is blocked).
EOF