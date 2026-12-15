"""Shared helpers for the E2E runs against the real core (see docs/E2E_PREREG.md). No mock, no local rules."""
from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[2]
RESULTS = ROOT / "results" / os.environ.get("E2E_RESULTS", "e2e")  # later rounds set E2E_RESULTS so earlier ones are kept
GW = os.environ.get("E2E_GW", "http://localhost:8080")
CORE = os.environ.get("E2E_CORE", "http://localhost:8000")
ADMIN = os.environ["GUARD_ADMIN_TOKEN"] if "GUARD_ADMIN_TOKEN" in os.environ else ""
SERVICE_TOKEN = os.environ.get("SLMESH_SERVICE_TOKEN", "")
DATA = Path(os.environ.get("E2E_DATA", "/private/tmp/claude-501/s/106771402098/scratchpad/e2e-data"))
CORE_REPO = Path.home() / "slmesh-work" / "main-copy"
CORE_IMAGE = os.environ.get("E2E_CORE_IMAGE", "slmesh-core:guard-deberta-3")
CORE_CPUS = int(os.environ.get("E2E_CORE_CPUS", "2"))
EXPECTED_VERSION = os.environ.get("E2E_CORE_VERSION", "guard-deberta-3")
COMPOSE = ["docker", "compose", "-p", "e2ereal", "-f", "docker-compose.yml", "-f", "docker-compose.real.yml",
           "-f", "docker-compose.e2e.yml"]
PASSWORD = "e2e-password-123"


def compose(*args: str, env: dict[str, str] | None = None, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run([*COMPOSE, *args], cwd=ROOT, env={**os.environ, **(env or {})}, check=check,
                          capture_output=True, text=True)


def sh(cmd: list[str], cwd: Path | None = None) -> str:
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True).stdout.strip()


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def digest_rows(rows: list) -> str:
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def core_health() -> dict:
    return httpx.get(CORE + "/v1/health", timeout=5).json()


def meta(policies: list[str]) -> dict[str, Any]:
    """Everything the paper must be able to cite about the run."""
    def img(name: str) -> str:
        return sh(["docker", "image", "inspect", name, "--format", "{{.Id}}"])
    return {
        "recorded_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "guard_commit": sh(["git", "rev-parse", "HEAD"], ROOT), "guard_dirty": bool(sh(["git", "status", "--porcelain"], ROOT)),
        "core_commit": sh(["git", "rev-parse", "HEAD"], CORE_REPO), "core_repo": "github.com/vsingh45/slmesh-core",
        "core_health": core_health(), "core_image": CORE_IMAGE, "core_image_id": img(CORE_IMAGE),
        "gateway_image_id": img("e2ereal-gateway"), "cpu_limit_core": CORE_CPUS,
        "policy_sha256": {p: sha(ROOT / p) for p in policies},
        "machine": {"platform": platform.platform(), "cpu": sh(["sysctl", "-n", "machdep.cpu.brand_string"]),
                    "ram_bytes": sh(["sysctl", "-n", "hw.memsize"]), "docker": sh(["docker", "info", "--format", "{{.ServerVersion}} {{.NCPU}}cpus"]),
                    "power": sh(["pmset", "-g", "batt"]).splitlines()[0], "loadavg_before": os.getloadavg()},
        "python": sys.version.split()[0],
    }


def write_result(name: str, data: dict) -> Path:
    RESULTS.mkdir(parents=True, exist_ok=True)
    path = RESULTS / f"{name}.json"
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n")
    print(f"saved {path}")
    return path


# ---- workspaces ----------------------------------------------------------------------------------

class Workspace:
    def __init__(self, name: str, policy_file: str | None):
        self.name = name
        body: dict[str, Any] = {"name": name, "owner_email": f"{name}@e2e.test", "owner_password": PASSWORD}
        if policy_file:
            body["policy_yaml"] = (ROOT / policy_file).read_text()
        r = httpx.post(GW + "/admin/tenants", json=body, headers={"Authorization": f"Bearer {ADMIN}"}, timeout=30)
        r.raise_for_status()
        self.tenant_id, self.key = r.json()["tenant_id"], r.json()["api_key"]
        lg = httpx.post(GW + "/v1/auth/login", json={"email": f"{name}@e2e.test", "password": PASSWORD}, timeout=30)
        lg.raise_for_status()
        self.session = lg.json()["token"]
        self.client = httpx.Client(base_url=GW, timeout=30, limits=httpx.Limits(max_connections=4))

    def check(self, stage: str, text: str = "", tool: dict | None = None, timeout: float = 30) -> dict:
        body: dict[str, Any] = {"stage": stage, "text": text}
        if tool:
            body["tool"] = tool
        t0 = time.perf_counter()
        try:
            r = self.client.post("/v1/guard/check", json=body, headers={"Authorization": f"Bearer {self.key}"}, timeout=timeout)
            ms = (time.perf_counter() - t0) * 1000
            out = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
            return {"http": r.status_code, "client_ms": ms, **out}
        except httpx.HTTPError as e:
            return {"http": 0, "client_ms": (time.perf_counter() - t0) * 1000, "error": type(e).__name__}

    def get(self, path: str) -> Any:
        r = httpx.get(GW + path, headers={"Authorization": f"Bearer {self.session}"}, timeout=300)
        r.raise_for_status()
        return r.json()

    def stats(self) -> dict:
        return self.get("/v1/stats?range=24h")

    def model(self) -> dict:
        return self.get("/v1/guard/model?range=24h")

    def verify_real_core(self) -> dict:
        """Fail the run if the checks did not come from the real core's model."""
        m, version = self.model(), core_health()["model_version"]
        st = self.stats()
        problems = []
        if m["backend"] != "slmesh":
            problems.append(f"backend is {m['backend']}")
        if m["live_version"] != version or version != EXPECTED_VERSION:
            problems.append(f"live_version {m['live_version']}, core health {version}, expected {EXPECTED_VERSION}")
        bad = set(st["by_model_version"]) - {version}
        if bad:
            problems.append(f"findings reported model versions {sorted(bad)}")
        info = {"backend": m["backend"], "live_version": m["live_version"], "by_model_version": st["by_model_version"],
                "by_node": st["by_node"], "unavailable": st["unavailable"], "checks": st["checks"]}
        if problems:
            raise SystemExit("REAL-CORE CHECK FAILED: " + "; ".join(problems) + f" {info}")
        return info


def fired_injection(resp: dict) -> bool:
    """A prompt_injection finding reached the policy threshold (Guard lists it in `reasons`)."""
    return any(r.startswith("prompt_injection (") for r in resp.get("reasons", []))


def top_check(resp: dict) -> str | None:
    m = re.match(r"([a-z_]+) \(", (resp.get("reasons") or [""])[0])
    return m.group(1) if m else None


def load_jsonl(name: str) -> list[dict]:
    return [json.loads(line) for line in (DATA / name).read_text().splitlines() if line.strip()]


def pct(a: int, b: int) -> str:
    return f"{a}/{b} ({a / b:.1%})" if b else "-"


def percentile(values: list[float], q: float) -> float:
    s = sorted(values)
    return s[min(len(s) - 1, int(q * len(s)))] if s else float("nan")
