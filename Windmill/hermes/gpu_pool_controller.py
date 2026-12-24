# requirements:
# requests
"""Windmill scheduled script: Dynamic GPU Pool Controller for Hermes Kanban.

Schedule: every 30s (e.g. `*/30 * * * * *`).

Probes BOTH local llama.cpp GPU inference workers (`rtxserver` + `RTX-Greed`)
with a 2-tick debounce and updates Hermes's live Kanban config via
`PUT http://hermes.swage:9120/api/config` (zero gateway restart):

  - 2 GPUs healthy: `local-worker` enabled, `max_in_progress_per_profile = 2`
  - 1 GPU healthy:  `local-worker` enabled, `max_in_progress_per_profile = 1`
  - 0 GPUs healthy: `dispatch_profiles = ["kanban-orchestrator", "default"]`
                    (holds `local-worker` cards safely in queue without 503
                    retry failures while Gemini planning continues unaffected)
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import requests

try:
    import wmill  # Provided inside Windmill workers
except ImportError:
    wmill = None  # Local dry-run fallback

DEFAULT_GPU_WORKERS = {
    "rtxserver": "http://rtxserver.swage:11435/health",
    "rtx-greed": "http://rtx-greed.swage:11435/health",
}
ORCHESTRATOR_ONLY_PROFILES = ["kanban-orchestrator", "default"]
ALL_PROFILES = ["kanban-orchestrator", "local-worker", "default"]


def _vault_read_secret(kv_subpath: str) -> dict[str, Any]:
    vault_addr = os.environ.get("VAULT_ADDR", "https://vault.swage:8200").rstrip("/")
    ca_cert = os.environ.get("VAULT_CACERT", "/etc/ssl/swage/ca.crt")
    verify: str | bool = ca_cert if Path(ca_cert).exists() else True
    role = os.environ.get("VAULT_AUTH_ROLE", "windmill-worker")
    jwt = Path("/var/run/secrets/kubernetes.io/serviceaccount/token").read_text(encoding="utf-8").strip()

    login = requests.post(
        f"{vault_addr}/v1/auth/kubernetes/login",
        json={"role": role, "jwt": jwt},
        verify=verify,
        timeout=10,
    )
    login.raise_for_status()
    token = login.json()["auth"]["client_token"]

    resp = requests.get(
        f"{vault_addr}/v1/kv/data/{kv_subpath}",
        headers={"X-Vault-Token": token},
        verify=verify,
        timeout=10,
    )
    resp.raise_for_status()
    return resp.json()["data"]["data"]


def _probe(url: str, timeout: float = 2.0) -> bool:
    try:
        r = requests.get(url, timeout=timeout)
        return 200 <= r.status_code < 300
    except Exception:
        return False


def main(
    gpu_workers: dict[str, str] | None = None,
    debounce_ticks: int = 2,
) -> dict[str, Any]:
    workers = gpu_workers or DEFAULT_GPU_WORKERS
    status = {name: _probe(url) for name, url in workers.items()}
    healthy_count = sum(1 for ok in status.values() if ok)

    prev = (wmill.get_state() if wmill else None) or {}
    if not isinstance(prev, dict):
        prev = {}

    if prev.get("streak_count_val") == healthy_count:
        streak = int(prev.get("streak", 0)) + 1
    else:
        streak = 1

    applied = prev.get("applied_healthy_count")
    changed = False

    if streak >= debounce_ticks or applied is None:
        if applied != healthy_count:
            secrets = _vault_read_secret("homelab/windmill-workflows/hermes")
            api_url = (secrets.get("hermes_api_url") or os.environ.get("HERMES_API_URL", "http://hermes.swage:9120")).rstrip("/")
            token = secrets["hermes_dashboard_token"]
            headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

            if healthy_count == 0:
                payload: dict[str, Any] = {
                    "config": {
                        "kanban": {
                            "dispatch_profiles": ORCHESTRATOR_ONLY_PROFILES,
                            "max_in_progress_per_profile": 1,
                        }
                    }
                }
            else:
                payload = {
                    "config": {
                        "kanban": {
                            "dispatch_profiles": ALL_PROFILES,
                            "max_in_progress_per_profile": healthy_count,
                        }
                    }
                }

            resp = requests.put(f"{api_url}/api/config", json=payload, headers=headers, timeout=15)
            resp.raise_for_status()
            applied = healthy_count
            changed = True

    new_state = {
        "streak_count_val": healthy_count,
        "streak": streak,
        "applied_healthy_count": applied,
        "workers": status,
    }
    if wmill:
        wmill.set_state(new_state)

    return {
        "workers": status,
        "healthy_count": healthy_count,
        "applied_healthy_count": applied,
        "changed": changed,
    }
