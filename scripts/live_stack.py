"""Client for the running stack: fault controller, demo admin API, Prometheus, demo database.

Used by the live inject-fix-recover check. Keys come from the repo's `.env` file itself, not the
process environment, so a stale exported variable cannot shadow them. Nothing here prints a key.
"""

import time
from pathlib import Path
from typing import Any

import httpx
import psycopg
from incident_catalog import Proposal, Target, request_for

ROOT = Path(__file__).resolve().parents[1]
CONTROLLER_URL = "http://127.0.0.1:8002"
DEMO_API_URL = "http://127.0.0.1:8001"
PROMETHEUS_URL = "http://127.0.0.1:9090"
ACTOR = "remediation-check"


def read_env(path: Path) -> dict[str, str]:
    lines = path.read_text(encoding="utf-8").splitlines()
    pairs = (line.split("=", 1) for line in lines if "=" in line and not line.startswith("#"))
    return {key.strip(): value.strip() for key, value in pairs}


class Stack:
    """Thin client for the controller, the demo admin API, Prometheus and the demo database."""

    def __init__(self, env: dict[str, str]) -> None:
        self._env = env
        self._controller = httpx.Client(
            base_url=CONTROLLER_URL,
            headers={"X-API-Key": env["FAULT_CONTROLLER_API_KEY"]},
            timeout=120,
        )
        self._ops = httpx.Client(
            base_url=CONTROLLER_URL, headers={"X-API-Key": env["SANDBOX_OPS_API_KEY"]}, timeout=120
        )
        self._admin = httpx.Client(
            base_url=DEMO_API_URL,
            headers={"X-Admin-Key": env["DEMO_ADMIN_API_KEY"], "X-Actor": ACTOR},
            timeout=900,  # recreating the large index takes minutes
        )
        self._prometheus = httpx.Client(base_url=PROMETHEUS_URL, timeout=10)

    def alerts(self) -> dict[str, str]:
        data = self._prometheus.get("/api/v1/alerts").raise_for_status().json()
        return {alert["labels"]["alertname"]: alert["state"] for alert in data["data"]["alerts"]}

    def inject(self, fault: str, seed: int, params: dict[str, Any] | None = None) -> dict[str, Any]:
        body = {"seed": seed, "params": params, "own_change_event": False, "decoy": False}
        response = self._controller.post(f"/faults/{fault}/inject", json=body)
        return dict(response.raise_for_status().json())

    def revert(self, run_id: str) -> None:
        self._controller.post(f"/faults/{run_id}/revert").raise_for_status()

    def active_runs(self) -> list[dict[str, Any]]:
        return list(self._controller.get("/faults/active").raise_for_status().json())

    def act(self, action: str, params: dict[str, Any]) -> None:
        """Apply one remediation catalog action the way IncidentPilot will."""
        request = request_for(Proposal(action=action, params=params))
        if request is None:
            return
        client = self._ops if request.target is Target.RESTART_ENDPOINT else self._admin
        client.request(request.method, request.path, json=request.body).raise_for_status()

    def rows_present(self, ids: list[int]) -> int:
        env = self._env
        with psycopg.connect(
            host="127.0.0.1",
            port=int(env.get("POSTGRES_PORT", "5432")),
            dbname="demo_app",
            user=env["POSTGRES_USER"],
            password=env["POSTGRES_PASSWORD"],
        ) as conn:
            row = conn.execute(
                "SELECT count(*) FROM transactions WHERE id = ANY(%s)", (ids,)
            ).fetchone()
        return int(row[0]) if row else 0


def log(message: str) -> None:
    print(time.strftime("%H:%M:%S"), message, flush=True)
