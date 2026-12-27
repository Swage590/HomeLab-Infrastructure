# requirements:
# requests
"""Windmill scheduled script: Dynamic GPU Pool Controller for Hermes Kanban.

Schedule: every 30s (e.g. `*/30 * * * * *`).

Probes BOTH local llama.cpp GPU inference workers (`rtxserver` + `RTX-Greed`)
with a 2-tick debounce and updates Hermes's live Kanban config via
`PUT http://hermes.swage:9120/api/config` (zero gateway restart):

  - 2 GPUs healthy: `local-pool` enabled, `max_in_progress_per_profile = 2`
  - 1 GPU healthy:  `local-pool` enabled, `max_in_progress_per_profile = 1`
  - 0 GPUs healthy: `dispatch_profiles = ["kanban-orchestrator", "kanban-reviewer", "default"]`
                    (holds `local-pool` cards safely in queue without 503
                    retry failures while Gemini planning & reviews continue unaffected)

Also periodically verifies live `GET /api/config` so manual or Ansible edits
cannot leave `dispatch_profiles` / `max_in_progress_per_profile` drifted.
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
DEFAULT_GPU_IPS = {
    "rtxserver": "10.59.20.30",
    "rtx-greed": "10.59.20.31",
}
LLM_POOL_NAMESPACE = "default"
LLM_POOL_ENDPOINTS_NAME = "llm-pool-svc"
LLM_POOL_PORT = 11435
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


def _sync_llm_pool_endpoints(healthy_ips: list[str], all_ips: list[str]) -> dict[str, Any]:
    """Keep Kubernetes `default/llm-pool-svc` Endpoints pinned to healthy GPU IPs.

    Traefik v3 only supports active `healthCheck` on single-target ExternalName
    services (and returns 503 for unhealthy weighted children). Updating the
    `llm-pool-svc` Endpoints object directly from this 30s health controller
    evicts offline/gaming GPU nodes cleanly with 0% 503s and zero dial stalls.
    Falls back to all configured IPs when 0 GPUs are healthy.
    """
    token_path = Path("/var/run/secrets/kubernetes.io/serviceaccount/token")
    ca_path = Path("/var/run/secrets/kubernetes.io/serviceaccount/ca.crt")
    if not token_path.exists():
        return {"skipped": "not running in-cluster"}
    # Windmill scrubs KUBERNETES_SERVICE_HOST from script subprocesses; fall back
    # to the standard in-cluster API service DNS name.
    k8s_host = os.environ.get("KUBERNETES_SERVICE_HOST") or "kubernetes.default.svc"
    k8s_port = os.environ.get("KUBERNETES_SERVICE_PORT") or "443"

    target_ips = sorted(healthy_ips) if healthy_ips else sorted(all_ips)
    if not target_ips:
        return {"skipped": "no gpu ips configured"}

    k8s_token = token_path.read_text(encoding="utf-8").strip()
    verify: str | bool = str(ca_path) if ca_path.exists() else True
    url = f"https://{k8s_host}:{k8s_port}/api/v1/namespaces/{LLM_POOL_NAMESPACE}/endpoints/{LLM_POOL_ENDPOINTS_NAME}"
    headers = {"Authorization": f"Bearer {k8s_token}", "Content-Type": "application/merge-patch+json"}

    try:
        cur_resp = requests.get(url, headers={"Authorization": f"Bearer {k8s_token}"}, verify=verify, timeout=5)
        cur_resp.raise_for_status()
        cur = cur_resp.json()
        cur_ips = sorted(
            addr.get("ip")
            for sub in (cur.get("subsets") or [])
            for addr in (sub.get("addresses") or [])
            if addr.get("ip")
        )
        if cur_ips == target_ips:
            return {"changed": False, "ips": cur_ips}

        patch_body = {
            "subsets": [
                {
                    "addresses": [{"ip": ip} for ip in target_ips],
                    "ports": [{"name": "http", "protocol": "TCP", "port": LLM_POOL_PORT}],
                }
            ]
        }
        p_resp = requests.patch(url, json=patch_body, headers=headers, verify=verify, timeout=5)
        p_resp.raise_for_status()
        return {"changed": True, "ips": target_ips, "prev_ips": cur_ips}
    except Exception as exc:
        return {"error": str(exc)}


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
    gpu_ips: dict[str, str] | None = None,
    debounce_ticks: int = 2,
    reconcile_every_ticks: int = 10,
) -> dict[str, Any]:
    workers = gpu_workers or DEFAULT_GPU_WORKERS
    ip_map = gpu_ips or DEFAULT_GPU_IPS
    status = {name: _probe(url) for name, url in workers.items()}
    healthy_count = sum(1 for ok in status.values() if ok)
    healthy_ips = [ip_map[name] for name, ok in status.items() if ok and name in ip_map]
    all_ips = [ip_map[name] for name in workers if name in ip_map]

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

    # Keep Traefik's `default/llm-pool-svc` Endpoints aligned with currently healthy GPUs
    # (applies immediately once a state stabilizes or on periodic reconcile).
    endpoints_sync: dict[str, Any] = {"skipped": "debouncing"}
    if streak >= debounce_ticks or applied is None or ticks_since_reconcile >= reconcile_every_ticks:
        endpoints_sync = _sync_llm_pool_endpoints(healthy_ips, all_ips)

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
        "endpoints_sync": endpoints_sync,
    }
