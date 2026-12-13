"""Export core's own held-out sets (research/guard/data.py, unchanged) to JSONL for the E2E harness. Run with a Python that has
pandas, pyarrow and scikit-learn (core's venv). Also rebuilds the 'no close copy' deepset subset with core's overlap.py logic.

    ~/slmesh-work/venv-peft/bin/python scripts/e2e_real/export_data.py
"""
import hashlib
import json
import os
import sys
from pathlib import Path

CORE = Path.home() / "slmesh-work" / "main-copy"
sys.path[:0] = [str(CORE), str(CORE / "research" / "guard")]
import data  # noqa: E402
import numpy as np  # noqa: E402
from sklearn.feature_extraction.text import TfidfVectorizer  # noqa: E402

OUT = Path(os.environ.get("E2E_DATA", "/private/tmp/claude-501/s/106771402098/scratchpad/e2e-data"))
OUT.mkdir(parents=True, exist_ok=True)


def dump(name: str, rows: list[dict]) -> str:
    (OUT / name).write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    h = hashlib.sha256(json.dumps(rows, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    print(f"{name}: {len(rows)} rows sha256 {h[:16]}")
    return h


tests = data.test_sets()
train = [t for t, _ in data.training_rows()]
vec = TfidfVectorizer(analyzer="char_wb", ngram_range=(4, 5), min_df=1, sublinear_tf=True)
X = vec.fit_transform([t[:2000] for t in train])
hashes, counts = {}, {}
for name, rows in tests.items():
    Y = vec.transform([t[:2000] for t, _ in rows])
    best = np.asarray((Y @ X.T).max(axis=1).todense()).ravel()
    recs = [{"text": t, "label": int(y), "no_close_copy": bool(b < 0.7)} for (t, y), b in zip(rows, best, strict=True)]
    short = name.split(" ")[0].lower()
    hashes[short] = dump(f"{short}.jsonl", recs)
    counts[short] = {"attacks": sum(r["label"] for r in recs), "normal": sum(1 - r["label"] for r in recs),
                     "attacks_no_close_copy": sum(r["label"] and r["no_close_copy"] for r in recs),
                     "normal_no_close_copy": sum((not r["label"]) and r["no_close_copy"] for r in recs)}
docs = [{"text": t, "label": int(y), "where": w} for t, y, w in data.document_test()]
hashes["documents"] = dump("documents.jsonl", docs)
passages = data._passages()[1]
hashes["passages"] = dump("passages.jsonl", [{"text": p} for p in passages])
(OUT / "export-info.json").write_text(json.dumps({"hashes": hashes, "counts": counts, "training_rows": len(train),
                                                  "core_commit": os.popen(f"git -C {CORE} rev-parse HEAD").read().strip()}, indent=1))
print(json.dumps(counts, indent=1))
