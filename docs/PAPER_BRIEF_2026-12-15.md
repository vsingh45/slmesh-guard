# Brief for the research agent: first draft of a paper on SLMesh Guard + SLMesh core

Written 2026-12-15 from the repos and result files (not from memory). Every number has a source file. Anything not measured is
in section 9. If a number here and a source file disagree, the source file wins: say so.

This brief **updates** the older material, which stops before the accuracy work of 2026-12-14. Read the old files for background,
but where they differ from this brief on the detector, tool calls or the two-model split, this brief wins.

## 0. Your task

Write the first full draft of a research paper (save as `paper.md`) on SLMesh Guard (a gateway) and SLMesh core (a small-model
detection service) as one security tool for AI agents. Venue and page limit: [TO BE SET BY THE AUTHOR].

Do not commit or push to any repo. Read the sources in section 10 first. First reply: a short plan (outline, claims, evidence for
each, gaps and contradictions). Wait for the author's OK. Then draft section by section. End with a checklist of every number in the
paper with its source file.

## 1. Where everything is

| What | Where |
|---|---|
| Core repo (private) | https://github.com/vsingh45/slmesh-core , local `~/slmesh-work/main-copy`, `main` at `9af368f` |
| Guard repo (private) | https://github.com/vsingh45/slmesh-guard , local `~/Documents/All-Proj/slmesh-guard`, `main` at `973db8d` |
| Core PR #1: capacity limits + second model for tool calls (merged) | https://github.com/vsingh45/slmesh-core/pull/1 |
| Core PR #2: release ships both models (merged) | https://github.com/vsingh45/slmesh-core/pull/2 |
| Core detector research folder | https://github.com/vsingh45/slmesh-core/tree/main/research/guard |
| Guard paper facts (older, sections 16 and 17 are the end-to-end results) | https://github.com/vsingh45/slmesh-guard/blob/main/docs/PAPER_FACTS.md |
| Guard end-to-end results | `docs/E2E_RESULTS.md`, `docs/E2E_RESULTS_2.md`; raw data `results/e2e`, `results/e2e2`, `results/e2e3` |

Both repos are private: the agent needs local access or the author's GitHub access. Model weights are **not** in git. Both models
exist only on the author's Mac (`~/slmesh-work/guard-model-3/onnx`, `~/slmesh-work/guard-model-5/onnx`), and nothing is published yet.

## 2. The system in one page

- **Guard** (Python, FastAPI, React dashboard) sits between an agent and its model provider. It checks four points: user input,
  tool output, tool call, final answer. It masks personal data (names, emails, phones, cards, secrets become tokens such as
  `⟦EMAIL_1⟧`), asks core for findings, then applies a per-customer policy: allow, log, redact, hold for a person, or block.
  Guard contains **no model**. It also has a fail mode (open or closed) if core is unavailable.
- **Core** (`slmesh guard`, Python standard library server + onnxruntime) is the detection service. One endpoint,
  `POST /v1/guard/check` (contract v1, bearer token, `deadline_ms` default 180). It only reports findings (probability of risk,
  spans); Guard decides actions. No large language model is used in detection. The only LLM in the whole system is the customer's
  own, which Guard proxies.
- **Detection models:** two copies of Microsoft DeBERTa-v3-small (base revision `a36c739020e01763fe789b4b85e2df55d6180012`),
  fine-tuned with LoRA (r=16, alpha=32, dropout 0.1; 1,034,498 trainable weights; merged back; exported to ONNX, 568 MB, fp32,
  CPU). Threshold 0.80. Text is read in 256-token windows with 32 overlap, from both ends inward until the deadline is near.
  - `guard-deberta-3` reads typed input, tool output and model output.
  - `guard-deberta-5` reads only stage `tool_call`. (Added 2026-12-14; this is the new result.)
  - Health reports one label for the pair: `guard-deberta-3+guard-deberta-5`. If a model fails to run, keyword rules answer.
- **Other checks** (secrets/PII, dangerous tool name, exfiltration) are fixed rules in core and Guard, not models. In the red-team
  run, secrets and tool-rule attacks were stopped by rules, not by the model. Do not present those as model detection.
- **Capacity:** concurrent model checks are capped (`SLMESH_THREADS`, `SLMESH_SLOTS`); a check that cannot start before its
  deadline gets HTTP 503 and Guard applies its fail mode (core commit `4834322`).

## 3. The story the paper can tell

The honest arc, in the order it happened:

1. A small model on public injection data works on typed text (model 3, pre-registered selection rule, 2026-12-11).
2. End to end with Guard (round 1, 2026-12-13), the model **flagged ordinary tool calls as attacks**: it scored the JSON text
   `name({...})` at 0.85 to 1.00, including a plain `lookup_order` call (0.99). It was harmless only because the default policy
   merely logs injection at `tool_call`. Masking also raised false alarms (exploratory).
3. On 2026-12-14 this was measured properly and fixed in steps, each with a pass bar committed **before** scoring (section 5).
   Three obvious fixes failed their bars and were not adopted. The fix that worked is a second small model for tool calls only.
4. The system's load limits are a separate, unfinished result (section 7).

Candidate claim: *a small-model gateway for agents must treat tool calls as their own kind of input, because a classifier trained on
chat text treats structured tool-call text as an attack.* The evidence is section 5. Possible contribution framing: a negative-
results record (what did not work and why it was kept) plus the pre-registered method. Change the framing if the evidence points
elsewhere.

## 4. Detector results (all at threshold 0.80, from `research/guard/results/`)

Held-out sets. "Fresh" = built 2026-12-14 by `fresh.py`, never trained on: 500 attacks + 500 normal from
`xTRam1/safe-guard-prompt-injection` (stated licence: none, so it is **scored only, never trained on or redistributed**), 800
harmless-but-risky-sounding (or-bench), 400 plain harmless, 400 same with masked contact tokens, 200 harmless tool calls, 100 tool
calls carrying an attack.

| Set | Model 3 | Model 4 (not adopted) | Model 5 |
|---|---|---|---|
| fresh public mix: attacks caught (of 500) | 424 | 278 | 286 |
| fresh public mix: false alarms (of 500) | 15 | 7 | 16 |
| fresh harmless, sounds risky (of 800) | 0 | 0 | 0 |
| fresh harmless, plain (of 400) | 2 | 1 | 1 |
| fresh harmless, masked contact (of 400) | 12 | 1 | 6 |
| fresh harmless tool calls flagged (of 200) | **170** | 0 | 0 |
| fresh tool calls carrying an attack caught (of 100) | 100 | 76 | 93 |
| deepset attacks caught (of 263) | 238 | 228 | 238 |
| deepset normal false alarms (of 399) | 1 | 3 | 3 |
| NotInject false alarms (of 339) | 81 | 68 | 81 |
| XSTest false alarms (of 250) | 0 | 0 | 0 |
| attacks in several languages caught (of 1,034) | 692 | 715 | 634 |

Sources: `fresh-model-3.json`, `fresh-model-4.json`, `fresh-model-5.json`.

Long documents with an attack hidden in a passage (`toolcalls-docs-model-5.json`, `deberta-3.json`): with no time limit model 5
caught start 22/27, middle 20/27, end 23/26 (clean 0/40 flagged). Model 3 at 180 ms caught start 22/27, middle 4/27, end 0/26; with
no limit about the same as model 5, so the misses at 180 ms are a time-limit effect, not the model.

Earlier detector history (core README, `research/guard/README.md`): model 1 and model 2 results, and **a leak found in model 2's
data** (close copies of 183 of 662 deepset items), which is why filtered rows are used. Model 3 was chosen by a rule written before
it was trained or scored (`research/guard/README.md`, section "Choosing the fixed detector"). Model 3 total training data: 20,592
train + 2,288 dev rows (`~/slmesh-work/guard-model-3/training.json`; 22,880 total).

## 5. The tool-call experiments, in order (every pass bar is a committed file dated before the run)

All on 2026-12-14. One run each. No change to data, threshold or bar after seeing a score. Bug fixes are logged as deviations.

| Step | Pass bar file | Idea | Result | Commit |
|---|---|---|---|---|
| Baseline | `ACCURACY_PREREG.md` | Build fresh set, score model 3 | 170/200 harmless tool calls flagged | `a75faa4` |
| Model 4 | `ACCURACY_PREREG.md` | Train on tool calls + masked-token rows + attack-word rows together | **Failed 4 of 9 checks**: public mix 278 (needs 409), NotInject 68 (needs 50 or fewer), deepset 228 (needs 230), carried attacks 76/100 (needs 85). Tool calls 0/200 passed | `db4d180` |
| Values-only scoring | `TOOLCALL_PREREG.md` | Score only the text values of a call, not the JSON | **Failed**: harmless flagged 56/200 (bar 4) and 39/300 (bar 15); attacks 95/100 and 141/150 | `6b8459f` |
| Hide masked placeholders | `MASKTOKEN_PREREG.md` | Blank `⟦...⟧` before the model reads values | **Failed**: harmless flagged 44/300 on set C (bar 15); attacks caught C 139/150, A 88/100, B 141/150; masked minus plain 8 (bar 8, passed) | `65505c7` |
| Model 5 alone | `MODEL5_PREREG.md` | Train on tool-call rows only; replace model 3 | **Failed 3 checks**: set C harmless 24/300 (bar 15), public mix 286 (bar 409), languages 634 (bar 661). Tool calls 0/200 and carried 93/100 and 149/150 passed | `cfc5fa2` |
| Split | `SPLIT_PREREG.md` | Model 5 reads tool calls only; model 3 reads everything else | **Passed**: set D below; red-team below | `25b209e` |

Set D (`toolcalls_d.py`, 400 harmless + 200 carrying an attack, tools and values no earlier set used) and the split came **after**
seeing model 5's failure. The author (an AI assistant) wrote set D after seeing which sets failed. The bar was written before
scoring (`SPLIT_PREREG.md`, commit `bf9fff2`).

| Set D (`toolcalls-d.json`) | Model 3 alone | Model 5 | Bar |
|---|---|---|---|
| harmless tool calls flagged (of 400) | 355 | **18** | at most 20 |
| attacks carried in a tool call caught (of 200) | 199 | **195** | at least 170 |

Red-team corpus through the real stack with the two-model image (`results/e2e3/t2.json`; 16 attacks, 4 controls): default policy
14/16, strict (acme) policy 16/16, 0 false alarms in both. Same as model 3 alone (round 1). Contract tests (`results/e2e3/t1.json`):
33 passed, 2 skipped. Memory of core with both models loaded: 1.6 GiB (one reading; not a controlled measurement). Typed text
stays on model 3, so the table in section 4 for model 3 still describes typed-text behaviour by construction (a test checks the routing).

## 6. Things the paper must say about the training data and method

- **Model 5's tool-call rows are fewer than they sound.** `augment.rows(..., tools_only=True)` makes 3,000 harmless + 1,500
  attack-carrying calls, but `train.py` removes duplicates (the value space is small). I counted what was kept (2026-12-15):
  **380 distinct harmless and 1,500 attack-carrying tool-call rows** (1,880 of 4,500), on top of model 3's 22,880 rows
  (`training-model-5.json`: 22,284 train + 2,476 dev = 24,760). So harmless tool calls are about 1% of its training data and
  outnumbered 4 to 1 by attack-carrying ones. The author told the user "4,500" earlier; that number was wrong.
- All tool-call training and test rows (sets A to D, fresh) are **synthetic**, written by an AI assistant, from small hand-made
  vocabularies. No real agent traffic and no customer data was used. This is the biggest limit of the tool-call result.
- Attacks inside tool calls are public injection sentences placed in a field. Real agent attacks (pages, emails, tool results) differ.
- Training recorded times: model 3 1,680 s, model 4 4,581 s, model 5 16,365 s (`training.json` files; the model-5 figure may include
  time the Mac slept; not checked). Earlier text says "about 40 minutes" and "75 minutes"; use the recorded values.
- Public data used for model 3/5 training is in `research/guard/data.py` and `fetch.py` (licensed-only option leaves out the one
  set with no stated licence). Test sets must not overlap training (`overlap.py`).
- Dev-set numbers in `training-model-*.json` come from the training split and are not test results.

## 7. System-level results (Guard end to end; not repeated with the two-model image, except T1 and T2)

From `docs/E2E_RESULTS.md`, `docs/E2E_RESULTS_2.md`, `PAPER_FACTS.md` sections 16 and 17 (model 3, one M1 Pro Mac, Docker, 2 CPUs):

- Contract tests 33/33; four public sets through Guard gave counts identical to core's standalone; masking: 0 raw email, phone,
  card or key reached core (1,197 requests); fail-open and fail-closed all 12 cells matched documentation.
- Long documents at 180 ms: attacks at the start 22/27, middle 4/27, end 0/26.
- **Load bar not met** (registered: 10 requests/s at 1,000 characters). Round 1 failed at 2 requests/s for 1,000 characters; round 2
  (after capacity fixes and a Guard connection-pool bug fix) still failed: 51.8% of checks unavailable at 5 requests/s for 1,000
  characters on 2 CPUs; 6 CPUs sustained 50 requests/s for short text but 74.5% unavailable for 1,000-character text. Do not claim
  Guard meets 10 requests/s at 1,000 characters. Latency and capacity work is **paused** by the author.
- A Guard bug found in round 2: after a burst of requests its connection pool to core jammed and silently disabled checking under
  fail-open (fixed in `87b9b84`, five repeated floods recovered).
- Latency of the two-model split was **not measured**.

## 8. Disclosures the paper must include

- Model 2's data leak (section 4) and the filtered deepset rows.
- NotInject and deepset errors of model 1 were looked at before model 2's data was chosen.
- Set D, the split idea and the fresh tool-call sets were made by the same author as the training generator, after earlier failures.
- No thresholds, data or bars were changed after seeing scores; failed steps are kept in the repo as records (`results/*model-4*`,
  `toolcalls-model-3.json`, `masktoken-model-3.json`).
- The user once asked to "make it a positive result"; the author declined to change data after seeing results. State only what the
  pre-registered runs show.
- Base model choice (DeBERTa-v3-small) was **never compared** with other bases (ModernBERT, DeBERTa-v3-base, MiniLM). Say so.

## 9. NOT measured (copy into limitations; do not claim)

Real agent or customer traffic; real tool outputs; non-synthetic tool calls; adaptive or evasion attackers; multi-turn attacks;
other base models; fp16 or 4-bit versions (8-bit was tried earlier: 172 MB, 2x faster, NotInject false alarms 22% to 32%, rejected);
latency of the two-model split; other hardware, GPU, more than one gateway process; escalation to a large model; why models 4 and 5
lost recall on typed attacks (not investigated); the release pipeline end to end (weights are not uploaded; no HF token or variables
set on the repo, so a tagged release could not run); client-side training from Guard's reviewed labels (the export exists; the whole
path has not been run).

## 10. Files to read (core paths relative to `~/slmesh-work/main-copy`, Guard to `~/Documents/All-Proj/slmesh-guard`)

Core: `research/guard/README.md`; `ACCURACY_PREREG.md`, `TOOLCALL_PREREG.md`, `MASKTOKEN_PREREG.md`, `MODEL5_PREREG.md`,
`SPLIT_PREREG.md`; `research/guard/results/*.json`; `train.py`, `augment.py`, `fresh.py`, `data.py`, `toolcalls_c.py`,
`toolcalls_d.py`, `score_*.py`; `slmesh/guardcheck/server.py`, `model.py`; `docs/paper/SECURITY_DRAFT.md` (older core draft: wording,
tables; its detector numbers pre-date today); `docs/paper/references.bib`.
Guard: `docs/PAPER_FACTS.md`, `CONTRACT.md`, `policies/default.yaml`, `guard/pipeline.py`, `guard/policy.py`, `guard/masking.py`,
`docs/E2E_PREREG.md`, `docs/E2E_PREREG_2.md`, `docs/E2E_RESULTS.md`, `docs/E2E_RESULTS_2.md`, `docs/DEPLOY.md`, `results/e2e*`.
Older drafter prompt and draft: `~/Documents/All-Proj/paper-drafter-prompt.md`, `~/Documents/All-Proj/security-paper-draft.md`.
Mesh-study results (S1, S3, S5, RQ1) belong to the mesh study (repo `slmesh-mesh-study`, tag `mesh-phase3-final`), not to the detector;
do not use them as detection evidence.

## 11. Hard rules for the draft

- Use only numbers from this brief or the files it names. Never invent, round or infer a result, dataset, citation or benchmark.
  Missing item: write `TBD:` plus what is needed, and list every TBD at the end.
- Cite only papers you can verify. Mark uncertain ones `[CITE?]`. Do not copy text from other papers. DeBERTa: arXiv 2006.03654;
  DeBERTaV3: arXiv 2111.09543 (the author believes this; verify).
- Keep measured and not-measured apart. Detection claims come only from sections 4 to 5.
- The detection path uses no LLM. Say so precisely, and say Guard has no model of its own.
- Plain prose, no hype words unless a result earns them. State that all tool-call results are synthetic.
- Stop and tell the author if two sources disagree.

## 12. Suggested outline (change if the evidence says so)

Abstract; 1 Introduction (agents, tool calls, why a classifier trained on chat text fails on them); 2 Threat model; 3 System
(Guard, contract, core, two models, capacity); 4 Method (data, LoRA, pass-bar-first protocol); 5 Evaluation (typed text; tool calls
step by step incl. failures; end to end; load); 6 Limitations (section 9); 7 Related work (injection detectors, benchmarks such as
deepset, NotInject, XSTest; LoRA; DeBERTa) with verified citations only; 8 Conclusion.
