"""Assemble results/e2e/t6.json from the cells saved in t6_partial.json.

The registered T6 run measured every cell and saved it, then crashed in its final bookkeeping (a health call with a 5 s timeout to a
core that was still busy with abandoned checks). No cell is re-measured here; this only derives the summary fields and records the
set-up once the core has drained. See Deviations in docs/E2E_RESULTS.md.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.e2e_real.common import RESULTS, write_result  # noqa: E402
from scripts.e2e_real.tests import P_DEFAULT, drain, meta  # noqa: E402

out = json.loads((RESULTS / "t6_partial.json").read_text())
out["drain_before_meta_s"] = drain()
out["highest_rate_sustained"] = {str(L): max([c["rate"] for c in out["cells"] if c["length"] == L and c["sustained"]], default=None)
                                 for L in (100, 1000, 5000)}
ref = next((c for c in out["cells"] if c["length"] == 1000 and c["rate"] == 10), None)
out["bar_cell"] = ref
first_1000 = next((c for c in out["cells"] if c["length"] == 1000), None)
if ref:
    out["verdict"] = "PASS" if ref["added_ms"].get("p95", 1e9) <= 600 and ref["unavailable_share"] <= 0.01 else "FAIL"
else:
    out["verdict"] = "FAIL"
    out["verdict_reason"] = ("the 10 req/s cell with 1,000-character texts was not run: the registered stop rule ended the climb because the "
                             f"5 req/s cell already had {first_1000['unavailable_share']:.1%} unavailable checks")
out["meta"] = meta([P_DEFAULT])
out["finalized_from"] = "t6_partial.json (cells measured by the registered run; summary and meta added afterwards)"
write_result("t6", out)
print(out["verdict"], out["highest_rate_sustained"])
