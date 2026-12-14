# E2E round 2: after the capacity fixes

Run 2026-12-13/14 against `docs/E2E_PREREG_2.md`. Raw files: `results/e2e2/`. Core `slmesh-core` branch `capacity`, commit `4834322`
(on `5469e4b`); same model `guard-deberta-3`, thresholds, policies and data as round 1. Same M1 Pro, Docker VM with 8 CPUs shared by
all containers. Round 1 (`E2E_RESULTS.md`) stands as reported.

## Changes between the rounds
1. **Core:** at most CPUs/2 model checks at once (2 threads each); a check that cannot start before its deadline is answered 503
   instead of queued. `SLMESH_THREADS` and `SLMESH_SLOTS` override.
2. **Guard (found during this round):** after a burst the gateway's connection pool to core jammed and every later check was
   "unavailable" until a restart, with core healthy. Under fail-open that silently turned checking off. Guard now replaces the pool
   when that happens and logs why checks fail.

## Detection did not change
T1 33/33; T2 14/16 and 16/16, 0 false alarms; T3 all five counts identical at both stages; T4 0 leaks, same catch counts;
T5 22/27, 4/27, 0/26, 0/40. T7 all 12 cells and T8 all four scenarios behaved as in round 1 (re-run after the Guard fix).

## Load (the registered bar: 10 req/s, 1,000 characters, p95 <= 600 ms, unavailable <= 1%)

Share of checks unavailable (3 checks per request, through the gateway):

| Text length, rate | Round 1, 2 CPUs | **T6b**, 2 CPUs | **T6c**, 6 CPUs, 1 thread x 6 |
|---|---|---|---|
| 100 chars, 10 req/s | 0% | 0% | 0% |
| 100 chars, 25 req/s | 99.2% | 26.6% | 0% |
| 100 chars, 50 req/s | not run | not run | 1.0% (sustained) |
| 1,000 chars, 5 req/s | 99.8% | 51.8% | 74.5% |
| 5,000 chars, 5 req/s | 99.9% | 66.4% | 100% |
| Highest sustained, 100 chars | 10 req/s | 10 req/s | 50 req/s |

**T6b: FAIL. T6c: FAIL.** As predicted in the registration, the bar was not met. At 1,000 and 5,000 characters no tested rate was
sustained on either set-up.

**T6c's setting is a bad one for long text.** With one thread a check of a long window takes about 190 ms, longer than the 180 ms
deadline, so more CPUs made long text worse. It helps only short text.

**Exploratory (not registered), 6 CPUs with the default 2 threads and 3 slots** (`exploratory_6cpu_default.json`): 100 chars at
25 req/s 0% unavailable; 1,000 chars at 5 req/s 18%, at 10 req/s 59%; 5,000 chars at 5 req/s 74%. Better than 2 CPUs, still short of
the bar. Alone (no gateway, database or other containers) core answered 15 checks/s of 1,000 characters in time on 6 CPUs, so the
shared machine costs a good part of the capacity.

## What overload looks like now
- Core refuses what it cannot finish and recovers at once (the harness's wait between cells fell from up to 53 s to about 7.5 s).
- Served checks stay fast; the rest get the workspace's fail mode immediately, not after a queue.
- At 100 req/s the **gateway** itself (one process) falls over: most requests time out at the client. Not addressed here.

## Deviations
1. Guard fix in the middle of the round (logged as Deviation 1 in the pre-registration). T6c's first run is kept
   (`t6c_run1_jammed.json`); T6b, T7 and T8 first runs are kept with `_run1`. Each was re-run once.
2. The gateway image was not rebuilt by the harness before this fix; Guard's code was unchanged until then, so no result is
   affected. `tests.py up` now builds it.

## Still open
- Capacity at long text: needs dedicated CPUs or a GPU, or checks of one request run in parallel, or a smaller model (re-test accuracy).
- One gateway process is a limit at about 100 req/s.
- The pool-jam fix covers the connection to core. The connection to the customer's LLM uses the same library and was not load-tested
  against the same fault.
