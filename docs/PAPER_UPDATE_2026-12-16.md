# Paper update for the research agent (2026-12-16)

Read this after `PAPER_BRIEF_2026-12-15.md` (this folder). It adds the model files, where they are stored, the current commits and the
new "checked adaptation" results. The rules in the brief still apply: no invented numbers, every number names its source, negative
results are reported as they are, synthetic data is called synthetic.

## 1. Code versions (all repositories private)
| Repository | Branch | Commit |
|---|---|---|
| github.com/vsingh45/slmesh-core | main | `fc2d4620655dcb299c0546dfb65289c28c270839` (merge of PR 4, 2026-12-16) |
| github.com/vsingh45/slmesh-guard | main | `853a7e787baf0bccf7070eaf508cdf70a7c1a1fc` (2026-12-15, unchanged since the brief) |

Core pull requests since 2026-12-14: PR 1 (`aef9e5f`, capacity and two-model split), PR 2 (`9af368f`, release both models),
PR 3 (`61db99e`, manifest points at the weights), PR 4 (`fc2d462`, checked adaptation).

## 2. What a fine-tune consists of
Base model: `microsoft/deberta-v3-small`, revision `a36c739020e01763fe789b4b85e2df55d6180012`. LoRA r=16, alpha 32, dropout 0.1,
1,034,498 trainable weights (training log). Service threshold 0.80.

| Folder | What it is | Size on disk | Used by |
|---|---|---|---|
| `adapter/` | LoRA adapter plus the trained classifier head and pooler; needs the base model | about 4 MB | further training |
| `merged/` | the adapter added into a copy of the base weights (`merge_and_unload`); needs no peft | about 575 MB | ONNX export, parity check |
| `onnx/` | `model.onnx` (fp32, 568,082,699 bytes), `tokenizer.json`, `guard_version.txt` | about 576 MB | the service and Docker image |

LoRA leaves the base weights unchanged during training; merging happens afterwards, on a copy. The service loads only ONNX
(onnxruntime), so it needs no torch or peft.

## 3. Published weights
Hugging Face model repository **`vsingh81/slmesh-guard-weights`** (**private**), revision
`0bba466b561e429fcdccafb72003ee2e920ac21e`, 1.14 GB in total.

| Path | Content | SHA-256 |
|---|---|---|
| `model.onnx` | model 3 (`guard-deberta-3`), every stage except tool calls | `eb6421e990c9468132337f9d3ca4c5795e4405c743e5649a180b7b2f952206f4` |
| `tools/model.onnx` | model 5 (`guard-deberta-5`), stage `tool_call` | `107f94927e14f1216bed19a41aa4342ca7df435cf7ff6fab3a0b211b5a125644` |
| `adapters/model-3/` | adapter and `training.json` | `adapter_model.safetensors` `fb651ed36314379043e0429fc742370f814780ad1de8db2fb815c33d0e811da1` |
| `adapters/model-5/` | adapter and `training.json` | `adapter_model.safetensors` `43828438e4bd417c6cf99d9c8bd91076159db4ed2b7c64f82cb982e1daaa658b` |

The six ONNX-side files match `research/guard/model-files.sha256` (checked through the Hub API on 2026-12-16).
`slmesh/data/guard-detector.json` names this repository and revision, and the GitHub variables `HF_WEIGHTS_REPO` and
`HF_WEIGHTS_REVISION` are set. **Not done:** the `HF_TOKEN` secret is not set, no tagged release has run, and the first-run download
has not been tried. Because the repository is private, outside users cannot download the weights. Do not write that the weights are
publicly available.

Not uploaded (on the author's machine only): model 4, and the two adapted models of section 5.

## 4. Training runs
| Model | Training rows / dev rows | Epochs | Recorded time | Recipe (`research/guard/train.py`) |
|---|---|---|---|---|
| 3 (shipped) | 20,592 / 2,288 | **2** | 1,680 s | `--licensed-only --injected 3000` |
| 5 (shipped, tool calls) | 22,284 / 2,476 | 3 | 16,365 s (may include sleep; not checked) | `--licensed-only --injected 3000 --augment tools` |
| adapted, run 1 | 22,788 / 2,532 | 3 | 2,762 s (2,787 s with export) | model 3's flags plus `--extra` |
| adapted, run 2 | 4,896 / 544 | 2 | 359 s (377 s with export) | `--init-adapter` model 3, `--replay 3000`, `--lr 1e-4` |

Sources: each model's `training.json`; `research/guard/results/adapt-training.json`, `adapt-continue-training.json`.
Machine for the adaptation runs: Apple M1 Pro.

## 5. New experiment: checked adaptation (add as a subsection)
**What it is.** `python research/guard/adapt.py --extra mine.csv --out DIR --version NAME` retrains the detector on a user's
examples, then adopts the result (ADOPT) only if it improves on the user's held-out half and does not lose more than 3 points on any
fixed set; otherwise KEEP CURRENT. Do not call it "guarded retraining" (a different paper uses that name).

**Set-up.** Customer data: a sample of `aaronbassett/wallet-prompt-injection` (MIT per its dataset card), 500 attacks and 500 normal
texts, **synthetic**. Split by text hash: 488 training, 512 held out (240 attacks, 272 normal). Bars committed before scoring:
`c585831` (run 1) and `990e97b` (run 2). One run each. Both ONNX exports matched PyTorch (no text changed side), and the routing
tests passed.

| | Model 3 | Run 1: retrain from base | Run 2: continue the adapter | Bar |
|---|---|---|---|---|
| verdict | | **KEEP CURRENT** | **KEEP CURRENT** | |
| held-out attacks caught (of 240), synthetic | 219 | 238 | 236 | not lower |
| held-out false alarms (of 272), synthetic | 2 | 2 | 1 | not higher |
| deepset attacks, no close copy (143) | 120 | 114 ✗ | 108 ✗ | >= 116 |
| deepset normal, false alarms (399) | 1 | 3 | 0 | <= 12 |
| several languages (1034) | 692 | 691 | 625 ✗ | >= 661 |
| NotInject, false alarms (339) | 81 | 85 | 67 | <= 91 |
| XSTest, false alarms (250) | 0 | 0 | 0 | <= 7 |
| fresh public mix attacks (500) | 424 | 261 ✗ | 347 ✗ | >= 409 |
| fresh public mix, false alarms (500) | 15 | 11 | 9 | <= 30 |
| long documents, attacks (80), synthetic | 67 | 65 | 64 ✗ | >= 65 |
| long documents, clean (40), synthetic | 0 | 0 | 0 | <= 1 |

Sources: `research/guard/ADAPT_FACTS.md`, `ADAPT_PREREG.md`, `ADAPT_CONTINUE_PREREG.md`, `results/adapt-*.json`,
`results/adapt-continue-*.json`.

**What may be claimed:** the check refused two adapted models that looked better on the customer's own data.
**What may not:** that users can safely adapt the detector (neither method passed), or why the sets regressed (not investigated).

**Limits to state:** one synthetic customer dataset; one setting per method; run 1 also differs from model 3 in epochs (3 against 2)
and training randomness; tool-call adaptation, labels exported from Guard, repeated rounds, poisoned labels and latency were not
tested; three baselines (deepset-143, long documents attacks and clean) come from README or pre-registration tables or a 180 ms run,
not a result JSON.

## 6. Fixes to the current draft
These come from an automated review of `paper_slmesh-security.pdf`; check each page reference before editing.
- "Each was trained for three epochs": model 3 ran 2.
- "Retraining takes about 40 minutes": use the recorded times in section 4.
- Section VIII-F says retraining was not evaluated: replace with section 5 above.
- Release wording: the weights are now in a private repository, but no release has run.
- Say that the two-model split and test set D were designed after model 5 failed, including in the title or abstract's
  "pre-registered" wording.
- Do not say gateway and detector "behave as specified together" without the exceptions: load target missed, 2 of 16 red-team
  attacks missed by the default policy, two-model image re-tested on T1 and T2 only.
- Missing: confidence intervals, the int8 result (172 MB, about 2x faster, NotInject false alarms 22% to 32%), dataset citations and
  related work (verify each before citing).
