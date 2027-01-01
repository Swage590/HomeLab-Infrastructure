# requirements:
# requests
"""Windmill scheduled script: Dynamic GPU Pool Controller for Hermes Kanban.

Schedule: every 30s (e.g. `*/30 * * * * *`).

Probes BOTH local llama-swap GPU inference workers (`lust` + `greed`)
with a 2-tick debounce and updates Hermes's live Kanban config via
`PUT http://hermes.swage:9120/api/config` (zero gateway restart):

  - 2 GPUs healthy: `local-pool` enabled, `max_in_progress_per_profile = 2`
  - 1 GPU healthy:  `local-pool` enabled, `max_in_progress_per_profile = 1`
  - 0 GPUs healthy: `dispatch_profiles = ["kanban-orchestrator", "kanban-reviewer", "default"]`
                    (holds `local-pool` cards safely in queue without 503
                    retry failures while Gemini planning & reviews continue unaffected)

Routing, session affinity, and mid-task failover are handled natively by
stateless LiteLLM Proxy (`http://llm.swage/v1`), so this controller only
scales Hermes's Kanban concurrency and verifies live `/api/config` drift.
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
    "lust": "http://lust.swage:11435/health",
    "greed": "http://greed.swage:11435/health",
}
ORCHESTRATOR_ONLY_PROFILES = ["kanban-orchestrator", "kanban-reviewer", "default"]
ALL_PROFILES = ["kanban-orchestrator", "kanban-reviewer", "local-pool", "default"]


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


def _desired_kanban_cfg(healthy_count: int) -> dict[str, Any]:
    if healthy_count == 0:
        return {
            "dispatch_profiles": ORCHESTRATOR_ONLY_PROFILES,
            "max_in_progress_per_profile": 1,
        }
    return {
        "dispatch_profiles": ALL_PROFILES,
        "max_in_progress_per_profile": healthy_count,
    }


def main(
    gpu_workers: dict[str, str] | None = None,
    debounce_ticks: int = 2,
    reconcile_every_ticks: int = 10,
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

    ticks_since_reconcile = int(prev.get("ticks_since_reconcile", 0)) + 1
    applied = prev.get("applied_healthy_count")
    changed = False
    drifted = False

    should_apply = (streak >= debounce_ticks or applied is None) and applied != healthy_count
    should_reconcile = (
        not should_apply
        and applied is not None
        and streak >= debounce_ticks
        and ticks_since_reconcile >= reconcile_every_ticks
    )

    if should_apply or should_reconcile:
        secrets = _vault_read_secret("homelab/windmill-workflows/hermes")
        api_url = (secrets.get("hermes_api_url") or os.environ.get("HERMES_API_URL", "http://hermes.swage:9120")).rstrip("/")
        token = secrets["hermes_dashboard_token"]
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        desired = _desired_kanban_cfg(healthy_count)

        if should_reconcile:
            ticks_since_reconcile = 0
            cfg_resp = requests.get(f"{api_url}/api/config", headers=headers, timeout=15)
            cfg_resp.raise_for_status()
            live_raw = cfg_resp.json()
            live_cfg = live_raw.get("config") if isinstance(live_raw.get("config"), dict) else live_raw
            live_kanban = (live_cfg.get("kanban") or {}) if isinstance(live_cfg, dict) else {}
            if (
                live_kanban.get("dispatch_profiles") != desired["dispatch_profiles"]
                or live_kanban.get("max_in_progress_per_profile") != desired["max_in_progress_per_profile"]
            ):
                drifted = True
                should_apply = True

        if should_apply:
            payload: dict[str, Any] = {"config": {"kanban": desired}}
            resp = requests.put(f"{api_url}/api/config", json=payload, headers=headers, timeout=15)
            resp.raise_for_status()
            applied = healthy_count
            ticks_since_reconcile = 0
            changed = True

    new_state = {
        "streak_count_val": healthy_count,
        "streak": streak,
        "applied_healthy_count": applied,
        "ticks_since_reconcile": ticks_since_reconcile,
        "workers": status,
    }
    if wmill:
        wmill.set_state(new_state)

    return {
        "workers": status,
        "healthy_count": healthy_count,
        "applied_healthy_count": applied,
        "changed": changed,
        "drifted": drifted,
    }
