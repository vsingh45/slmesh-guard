"""Does what an admin asked for on the Models page: trains a candidate, releases it, or rolls it back.

Run it on the machine that holds SLMesh core and its training packages (it is not part of the gateway):

    python -m guard.trainer init --text-model DIR/onnx --text-adapter DIR/adapter --tool-model DIR/onnx --tool-adapter DIR/adapter
    python -m guard.trainer watch      # or `once`

Settings (environment): GUARD_DATABASE_URL or GUARD_DB_PATH (the gateway's database), GUARD_CORE_REPO (a checkout of
slmesh-core), GUARD_TRAIN_PYTHON (the Python with torch, peft and onnx), GUARD_MODELS_DIR, GUARD_MODEL_RESTART_CMD (restarts
core, which serves GUARD_MODELS_DIR/current), SLMESH_URL and SLMESH_SERVICE_TOKEN (to check which model core then serves).

Training is core's checked adaptation (research/guard/adapt.py): it continues the live model on the reviewed labels and
accepts the result only if it is better on held-back labels and not worse on the fixed test sets. A candidate that fails is
marked rejected and cannot be released.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import shlex
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

import httpx

from . import models_admin
from .store import Store, new_id, now

FILES = ("model.onnx", "tokenizer.json", "guard_version.txt")


def releases(models: Path) -> Path:
    return models / "releases"


def current_meta(models: Path) -> dict:
    cur = models / "current"
    if not cur.exists():
        raise RuntimeError(f"{cur} is missing: run `python -m guard.trainer init` first")
    return json.loads((cur / "meta.json").read_text())


def build_release(models: Path, name: str, parts: dict, previous: str | None, job_id: str | None) -> Path:
    """A folder core can serve: the text model at the top, the tool-call model in tools/, as links to the trained files."""
    folder = releases(models) / name
    for stage, sub in (("text", folder), ("tool_call", folder / "tools")):
        sub.mkdir(parents=True, exist_ok=True)
        for f in FILES:
            src = Path(parts[stage]["model"]) / f
            if not src.is_file():
                raise RuntimeError(f"{src} is missing")
            (sub / f).symlink_to(src.resolve())
    (folder / "meta.json").write_text(json.dumps({"name": name, "previous": previous, "job_id": job_id, "parts": parts}, indent=1))
    return folder


def switch(models: Path, name: str) -> None:
    tmp = models / "current.new"
    tmp.unlink(missing_ok=True)
    tmp.symlink_to(releases(models) / name)
    os.replace(tmp, models / "current")  # atomic: core sees the old folder or the new one


def init(models: Path, parts: dict) -> None:
    if (models / "current").exists():
        raise RuntimeError("already initialised")
    build_release(models, "base", parts, None, None)
    switch(models, "base")


def versions_of(parts: dict) -> list[str]:
    return [(Path(p["model"]) / "guard_version.txt").read_text().strip() for p in parts.values()]


class Trainer:
    def __init__(self, store: Store, models: Path, adapt_cmd: list[str], restart: Callable[[], None],
                 served_version: Callable[[], str | None], run: Callable[[list[str]], None] | None = None) -> None:
        self.store, self.models, self.adapt_cmd = store, models, adapt_cmd
        self.restart, self.served_version = restart, served_version
        self.run = run or (lambda cmd: subprocess.run(cmd, check=True))

    # ---- train ----

    def train(self, job: dict) -> None:
        if not self.store.move_model_job(job["id"], "requested", "training"):
            return
        try:
            stage = job["stage"]
            rows, cut = models_admin.training_examples(self.store.export_labels(), stage)
            if not rows:
                raise RuntimeError("no usable label left")
            out = self.models / "jobs" / job["id"]
            out.mkdir(parents=True, exist_ok=True)
            with open(out / "labels.csv", "w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(["text", "label"])
                w.writerows(rows)
            base = current_meta(self.models)
            live = base["parts"][stage]
            version = f"guard-{stage.replace('_', '-')}-{job['id'].removeprefix('mdl_')}"
            self.run([*self.adapt_cmd, "--extra", str(out / "labels.csv"), "--out", str(out), "--version", version,
                      "--stage", stage, "--current", live["model"], "--from-adapter", live["adapter"],
                      "--replay", "3000", "--epochs", "2", "--lr", "1e-4"])
            report = json.loads((out / "adapt-verdict.json").read_text())
            adopted = report["verdict"] == "ADOPT"
            result = {"verdict": report["verdict"], "failed": report.get("failed_bars", []), "before": report.get("before"),
                      "after": report.get("after"), "base_release": base["name"]}
            self.store.move_model_job(job["id"], "training", "ready" if adopted else "rejected", version=version,
                                      result=result, labels_used=len(rows), labels_skipped=cut)
        except Exception as e:  # noqa: BLE001 - shown to the admin; the live model is untouched
            self.store.move_model_job(job["id"], "training", "failed", note=f"{type(e).__name__}: {e}"[:300])

    # ---- release and roll back ----

    def _serve(self, name: str, expected: list[str]) -> None:
        switch(self.models, name)
        self.restart()
        served = self.served_version() or ""
        if not all(v in served for v in expected):
            raise RuntimeError(f"core reports '{served}', expected {expected}")

    def release(self, job: dict) -> None:
        live = current_meta(self.models)
        stage = job["stage"]
        try:
            if job["result"]["base_release"] != live["name"]:
                raise RuntimeError("the live model changed after this one was trained; train again")
            out = self.models / "jobs" / job["id"]
            parts = {**live["parts"], stage: {"model": str(out / "onnx"), "adapter": str(out / "adapter")}}
            name = new_id("rel")
            build_release(self.models, name, parts, live["name"], job["id"])
            try:
                self._serve(name, versions_of(parts))
            except Exception:
                self._serve(live["name"], versions_of(live["parts"]))  # put the old one back
                raise
        except Exception as e:  # noqa: BLE001
            self.store.move_model_job(job["id"], "release_requested", "failed", note=f"not released: {e}"[:300])
            return
        for other in self.store.model_jobs():
            if other["stage"] == stage and other["status"] == "live":
                self.store.move_model_job(other["id"], "live", "retired")
        self.store.move_model_job(job["id"], "release_requested", "live", released_at=now())

    def rollback(self, job: dict) -> None:
        live = current_meta(self.models)
        try:
            if live["job_id"] != job["id"]:
                raise RuntimeError("only the latest release can be rolled back")
            prev = json.loads((releases(self.models) / live["previous"] / "meta.json").read_text())
            self._serve(prev["name"], versions_of(prev["parts"]))
        except Exception as e:  # noqa: BLE001
            self.store.move_model_job(job["id"], "rollback_requested", "live", note=f"not rolled back: {e}"[:300])
            return
        self.store.move_model_job(job["id"], "rollback_requested", "rolled_back")
        for other in self.store.model_jobs():
            if other["id"] == prev["job_id"] and other["status"] == "retired":
                self.store.move_model_job(other["id"], "retired", "live")

    def once(self) -> None:
        for job in reversed(self.store.model_jobs()):  # oldest first
            if job["status"] == "requested":
                self.train(job)
            elif job["status"] == "release_requested":
                self.release(job)
            elif job["status"] == "rollback_requested":
                self.rollback(job)


def from_env() -> Trainer:
    e = os.environ
    core = Path(e["GUARD_CORE_REPO"]).expanduser()
    url, token, cmd = e["SLMESH_URL"], e.get("SLMESH_SERVICE_TOKEN", ""), shlex.split(e["GUARD_MODEL_RESTART_CMD"])

    def served() -> str | None:
        for _ in range(60):  # core needs a while to load the model
            try:
                r = httpx.get(f"{url}/v1/health", headers={"Authorization": f"Bearer {token}"}, timeout=5)
                if r.status_code == 200:
                    return r.json().get("model_version")
            except httpx.HTTPError:
                pass
            time.sleep(2)
        return None

    return Trainer(Store(e.get("GUARD_DATABASE_URL") or e.get("GUARD_DB_PATH", "guard.db")),
                   Path(e["GUARD_MODELS_DIR"]).expanduser(),
                   [e.get("GUARD_TRAIN_PYTHON", "python"), str(core / "research" / "guard" / "adapt.py")],
                   lambda: subprocess.run(cmd, check=True), served)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("init", help="record the models core serves now as the first release")
    for flag in ("--text-model", "--text-adapter", "--tool-model", "--tool-adapter"):
        i.add_argument(flag, required=True)
    sub.add_parser("once")
    sub.add_parser("watch")
    a = ap.parse_args()
    if a.cmd == "init":
        path = lambda p: str(Path(p).expanduser().resolve())  # noqa: E731
        init(Path(os.environ["GUARD_MODELS_DIR"]).expanduser(),
             {"text": {"model": path(a.text_model), "adapter": path(a.text_adapter)},
              "tool_call": {"model": path(a.tool_model), "adapter": path(a.tool_adapter)}})
        return
    trainer = from_env()
    while True:
        trainer.once()
        if a.cmd == "once":
            return
        time.sleep(15)


if __name__ == "__main__":
    main()
