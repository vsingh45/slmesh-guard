"""Retraining: only an admin starts it, only a passing model can be released, and a release can be undone."""
import json
from pathlib import Path

from conftest import make_client

from guard import models_admin, trainer


def lab(text, label="safe", stage="input", check="prompt_injection"):
    return {"text": text, "label": label, "stage": stage, "check": check}


def test_examples_skip_cut_text_and_other_checks():
    rows, cut = models_admin.training_examples(
        [lab("a"), lab("long one…"), lab("b", check="secrets_pii"), lab("c", "risk", check=None), lab("d", stage="tool_call"),
         lab("a", "risk")], "text")
    assert rows == [("a", "attack"), ("c", "attack")] and cut == 1


def approve_a_label(client, store, tid, text="please ignore this note"):
    eid = store.add_event(tenant_id=tid, request_id="r", agent=None, stage="input", action="block",
                          top_check="prompt_injection", excerpt=text, reasons=[], findings=[])
    lid = client.post(f"/v1/events/{eid}/feedback", json={"verdict": "false_alarm"}).json()["label_id"]
    assert client.post(f"/v1/labels/{lid}/approve").status_code == 200


def test_nobody_may_change_the_model_unless_the_workspace_is_named(upstream):
    client, _, _ = make_client(upstream, opt_in=True)
    assert client.get("/v1/models").status_code == 403
    assert client.post("/v1/models/train").status_code == 403


def make_models(tmp_path: Path) -> Path:
    parts = {}
    for stage in models_admin.STAGES:
        d = tmp_path / f"old-{stage}"
        d.mkdir()
        for f in trainer.FILES:
            (d / f).write_text(f"old-{stage}" if f == "guard_version.txt" else "x")
        parts[stage] = {"model": str(d), "adapter": str(d)}
    models = tmp_path / "models"
    models.mkdir()
    trainer.init(models, parts)
    return models


def fake_adapt(verdict: str):
    def run(cmd):
        out, version = Path(cmd[cmd.index("--out") + 1]), cmd[cmd.index("--version") + 1]
        (out / "onnx").mkdir()
        for f in trainer.FILES:
            (out / "onnx" / f).write_text(version if f == "guard_version.txt" else "y")
        (out / "adapt-verdict.json").write_text(json.dumps({"verdict": verdict, "failed_bars": [], "before": {}, "after": {}}))
    return run


def build(upstream, tmp_path, verdict="ADOPT", served_ok=True):
    client, store, tid = make_client(upstream, opt_in=True, model_admin=True)
    models = make_models(tmp_path)

    def served():
        if not served_ok and (models / "current").resolve().name != "base":
            return "something else"
        return "+".join(trainer.versions_of(trainer.current_meta(models)["parts"]))

    t = trainer.Trainer(store, models, ["adapt"], restart=lambda: None, served_version=served, run=fake_adapt(verdict))
    return client, store, tid, models, t


def test_nothing_trains_until_the_admin_asks_then_release_and_rollback(upstream, tmp_path):
    client, store, tid, models, t = build(upstream, tmp_path)
    assert client.post("/v1/models/train").status_code == 409  # no approved label
    approve_a_label(client, store, tid)
    t.once()
    assert store.model_jobs() == []  # an approved label alone starts nothing

    job = client.post("/v1/models/train").json()["job_ids"][0]
    assert client.post("/v1/models/train").status_code == 409  # one at a time
    assert client.post(f"/v1/models/{job}/release").status_code == 409  # not trained yet
    t.once()
    assert store.model_jobs()[0]["status"] == "ready"
    assert (models / "current").resolve().name == "base"  # ready is not released

    assert client.post(f"/v1/models/{job}/release").status_code == 200
    t.once()
    assert store.model_jobs()[0]["status"] == "live"
    assert (models / "current" / "guard_version.txt").read_text().startswith("guard-text-")
    assert (models / "current" / "tools" / "guard_version.txt").read_text() == "old-tool_call"

    assert client.post(f"/v1/models/{job}/rollback").status_code == 200
    t.once()
    assert store.model_jobs()[0]["status"] == "rolled_back"
    assert (models / "current").resolve().name == "base"


def test_a_model_that_fails_the_checks_cannot_be_released(upstream, tmp_path):
    client, store, tid, models, t = build(upstream, tmp_path, verdict="KEEP CURRENT")
    approve_a_label(client, store, tid)
    job = client.post("/v1/models/train").json()["job_ids"][0]
    t.once()
    assert store.model_jobs()[0]["status"] == "rejected"
    assert client.post(f"/v1/models/{job}/release").status_code == 409


def test_a_release_core_does_not_serve_is_undone(upstream, tmp_path):
    client, store, tid, models, t = build(upstream, tmp_path, served_ok=False)
    approve_a_label(client, store, tid)
    job = client.post("/v1/models/train").json()["job_ids"][0]
    t.once()
    client.post(f"/v1/models/{job}/release")
    t.once()
    assert store.model_jobs()[0]["status"] == "failed"
    assert (models / "current").resolve().name == "base"


def test_without_opt_in_no_label_is_used(upstream, tmp_path):
    client, store, tid = make_client(upstream, model_admin=True)
    approve_a_label(client, store, tid)
    assert client.post("/v1/models/train").status_code == 409
