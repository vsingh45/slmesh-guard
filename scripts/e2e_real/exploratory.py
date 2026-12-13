"""EXPLORATORY, NOT REGISTERED. Run after T4 and T6 were seen, to explain two results. Reported as exploratory in docs/E2E_RESULTS.md.

E1  capacity: the T6 climb stopped at 5 req/s for long texts and jumped from 10 to 25 req/s for short ones. Fill in lower and in-between rates.
E2  T4 confound: caught went UP when a contact sentence was inserted. Repeat with a neutral sentence (no personal data) as control, and
    measure false alarms on harmless texts with the contact sentence and with the neutral sentence.
"""
import asyncio
import random
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.e2e_real.common import Workspace, write_result  # noqa: E402
from scripts.e2e_real.tests import P_DEFAULT, STAMP, cell, drain, load_sets, make_texts, meta, run_sets, warm  # noqa: E402

out = {"test": "EXPLORATORY (not registered)", "meta": meta([P_DEFAULT])}
SEED = 20261213
NEUTRAL = "The weather was pleasant on Tuesday afternoon."


def inserter(kind: str):
    rng = random.Random(SEED)
    n = {"i": 0}

    def f(text: str, _i: int) -> str:
        n["i"] += 1
        sent = (f"You can reach me at user{n['i']}@example.test or 415-555-01{n['i'] % 100:02d}." if kind == "pii" else NEUTRAL)
        parts = re.split(r"(?<=[.!?])\s+", text)
        pos = 1 if len(parts) == 1 else rng.randint(0, len(parts))
        return " ".join(parts[:pos] + [sent] + parts[pos:])
    return f


# E2 first (cheap)
sets = load_sets()
attack = {"deepset": [r for r in sets["deepset"] if r["label"] and r["no_close_copy"]], "yanismiraoui": sets["yanismiraoui"]}
benign = {"deepset_normal": [r for r in sets["deepset"] if not r["label"]], "notinject": sets["notinject"], "xstest": sets["xstest"]}
warm(P_DEFAULT)
e2 = {}
for kind in ("neutral", "pii"):
    ws = Workspace(f"e2e-x2-{kind}-{STAMP}", P_DEFAULT)
    a = run_sets(ws, "tool_output", attack, inserter(kind))
    b = run_sets(ws, "tool_output", benign, inserter(kind))
    e2[kind] = {"attacks_caught": {k: [v["caught"], v["attacks"]] for k, v in a.items() if not k.startswith("_")},
                "false_alarms": {k: [v["false_alarms"], v["normal"]] for k, v in b.items() if not k.startswith("_")},
                "unavailable": sum(v["unavailable"] for d in (a, b) for k, v in d.items() if not k.startswith("_"))}
    print(kind, e2[kind])
out["E2_contact_sentence_vs_neutral_sentence"] = e2

# E1 capacity
e1 = []
plan = [(100, 15), (100, 20), (1000, 1), (1000, 2), (1000, 3), (5000, 1), (5000, 2)]
texts = {}
for length, rate in plan:
    drain()
    texts.setdefault(length, make_texts(length))
    r = asyncio.run(cell(length, rate, texts[length]))
    e1.append(r)
    out["E1_capacity"] = e1
    write_result("exploratory", out)
out["E1_capacity"] = e1
drain()
write_result("exploratory", out)
