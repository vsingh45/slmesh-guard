# E2E round 2: after the core capacity fix

Registered 2026-12-13, before round 2 was run. Round 1 (`E2E_PREREG.md`, `E2E_RESULTS.md`, `results/e2e/`) stands unchanged, including T6 = FAIL.

## What changed (and what did not)
- Core `slmesh-core`, branch `capacity`, commit `4834322` (on top of `5469e4b`): model checks are capped (CPUs / threads, default 2 threads)
  and a check that cannot start before its deadline is answered 503 instead of queued. Image `slmesh-core:capacity`, same model files.
- **Not changed:** model, thresholds, policies, data sets, T6's text lengths, rates, method and pass bar.

## Already seen before registering (exploratory probes of core alone, 1,000 characters, open loop, 15 s per rate)
Share of checks answered within 230 ms, at 8 / 15 / 30 / 45 offered checks per second:
old image 2 CPUs 100 / 0 / 0 / 0%; new 2 CPUs 94 / 66 / 34 / 22%; 6 CPUs, 1 thread, 6 slots 100 / 99 / 91 / 61%.
So I **expect the T6 bar (30 checks per second) to fail again on this Mac**, at 2 CPUs clearly and at 6 CPUs narrowly. The runs measure it through Guard.

## Tests, one run each, results in `results/e2e2/`
1. T1, T2, T3, T4, T5, T7, T8 exactly as registered in round 1, with the new image at 2 CPUs. Bar for T2, T3 and T5: the same counts as round 1
   (detection must not change).
2. **T6b:** T6 as run in round 1 (with its harness fixes) with the new image at 2 CPUs. Same bar.
3. **T6c (new, descriptive for hardware):** the same with `E2E_CORE_CPUS=6`, `SLMESH_THREADS=1`, `SLMESH_SLOTS=6`. The bar is reported against it too,
   labelled as a different set-up from round 1.
T7's "pause" and "stop" expectations are unchanged. A 503 from core counts as unavailable, as the contract says.

## Deviation 1 (logged 2026-12-14, before the re-runs)
T6c found a Guard bug: after the 100 req/s cell, the gateway's connection pool to core stayed jammed (`PoolTimeout`, no open
connections) and every later check was "unavailable" although core was healthy. The 1,000- and 5,000-character cells of that run
measure the bug, not capacity. It is kept as `results/e2e2/t6c_run1_jammed.json`.
Fix: `guard/slmesh_client.py` replaces the pool when no connection is free and core has not answered for 2 s, and logs why
checks fail (at most one line per 5 s, never request text). Guard's code changed, so T6b, T6c, T7 and T8 are re-run **once**, with
nothing else changed. The earlier T6b, T7 and T8 files are kept with a `_run1` suffix.
