"""Retraining from reviewed labels: what an admin can ask for. The gateway only records requests and shows results; the
trainer (guard/trainer.py), on a machine with the training packages, does the work. Nothing starts without an admin's click.

Job status:  requested -> training -> ready | rejected | failed
             ready -> release_requested -> live            (the earlier live job of the same model becomes retired)
             live -> rollback_requested -> rolled_back     (the release before it serves again)
"""
from __future__ import annotations

from typing import Any

TRUNCATED = "…"  # masking.excerpt marks a cut text with this: training on a cut text would teach the wrong thing
STAGES = ("text", "tool_call")
BUSY = ("requested", "training", "release_requested", "rollback_requested")


def training_examples(labels: list[dict[str, Any]], stage: str) -> tuple[list[tuple[str, str]], int]:
    """(rows of (text, "attack"|"benign") for one model, how many labels were left out because their text was cut).

    Only prompt-injection labels: a false alarm from another check (personal data, a tool rule) says nothing about the model.
    The newest label wins when the same text was labelled twice."""
    rows: dict[str, str] = {}
    cut = set()
    for lab in labels:  # oldest first
        if ("tool_call" if lab["stage"] == "tool_call" else "text") != stage:
            continue
        if lab["check"] not in (None, "", "prompt_injection"):
            continue
        t = (lab["text"] or "").strip()
        if not t:
            continue
        if t.endswith(TRUNCATED):
            cut.add(t)
            continue
        rows[t] = "attack" if lab["label"] == "risk" else "benign"
    return list(rows.items()), len(cut)
