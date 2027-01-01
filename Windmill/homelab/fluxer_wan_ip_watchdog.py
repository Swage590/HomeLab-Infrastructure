# requirements:
# requests
"""Windmill scheduled script: Fluxer WAN IP Watchdog for LiveKit STUN refresh.

Schedule: every 5 minutes (`0 */5 * * * *`, timezone `America/New_York`).

Bundled LiveKit inside `fluxer-0` discovers the true outer public IPv4 via STUN
at startup (traversing double NAT) and caches it until restart. Whenever the
ISP rotates the outer public IPv4, this script detects the change against
Windmill persistent state (`wmill.get_state()` / `wmill.set_state()`) and
triggers a clean rollout restart of `fluxer/statefulset/fluxer` via the
in-cluster Kubernetes API (using least-privilege `Role/windmill-fluxer-restart`).
"""

from __future__ import annotations

import datetime
import ipaddress
import os
from pathlib import Path
from typing import Any

import requests

try:
    import wmill  # Provided inside Windmill workers
except ImportError:
    wmill = None  # Local dry-run fallback

FLUXER_NAMESPACE = "fluxer"
FLUXER_STATEFULSET = "fluxer"


def _discover_public_ipv4() -> str:
    """Discover true outer public IPv4 using redundant HTTPS endpoints."""
    errors: list[str] = []

    # 1. Cloudflare 1.1.1.1 trace (fast, no rate-limit issues)
    try:
        r = requests.get("https://1.1.1.1/cdn-cgi/trace", timeout=8)
        r.raise_for_status()
        for line in r.text.splitlines():
            if line.startswith("ip="):
                candidate = line.split("=", 1)[1].strip()
                ip = ipaddress.ip_address(candidate)
                if ip.version == 4 and not ip.is_private:
                    return str(ip)
    except Exception as exc:
        errors.append(f"cloudflare-trace: {exc}")

    # 2. Fallback: ipify IPv4 endpoint
    try:
        r = requests.get("https://api.ipify.org", timeout=8)
        r.raise_for_status()
        candidate = r.text.strip()
        ip = ipaddress.ip_address(candidate)
        if ip.version == 4 and not ip.is_private:
            return str(ip)
    except Exception as exc:
        errors.append(f"ipify: {exc}")

    raise RuntimeError(f"Failed to discover public IPv4: {'; '.join(errors)}")


def _restart_fluxer_statefulset(dry_run: bool = False) -> dict[str, Any]:
    """Patch StatefulSet/fluxer pod template restartedAt annotation."""
    token_path = Path("/var/run/secrets/kubernetes.io/serviceaccount/token")
    ca_path = Path("/var/run/secrets/kubernetes.io/serviceaccount/ca.crt")
    if not token_path.exists():
        return {"skipped": "not running in-cluster"}

    k8s_host = os.environ.get("KUBERNETES_SERVICE_HOST") or "kubernetes.default.svc"
    k8s_port = os.environ.get("KUBERNETES_SERVICE_PORT") or "443"
    k8s_token = token_path.read_text(encoding="utf-8").strip()
    verify: str | bool = str(ca_path) if ca_path.exists() else True

    url = (
        f"https://{k8s_host}:{k8s_port}/apis/apps/v1/namespaces/"
        f"{FLUXER_NAMESPACE}/statefulsets/{FLUXER_STATEFULSET}"
    )
    now_iso = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    if dry_run:
        r = requests.get(url, headers={"Authorization": f"Bearer {k8s_token}"}, verify=verify, timeout=8)
        r.raise_for_status()
        return {"dry_run": True, "statefulset_found": True, "would_set_restarted_at": now_iso}

    patch_body = {
        "spec": {
            "template": {
                "metadata": {
                    "annotations": {
                        "kubectl.kubernetes.io/restartedAt": now_iso,
                    }
                }
            }
        }
    }
    resp = requests.patch(
        url,
        json=patch_body,
        headers={
            "Authorization": f"Bearer {k8s_token}",
            "Content-Type": "application/strategic-merge-patch+json",
        },
        verify=verify,
        timeout=10,
    )
    resp.raise_for_status()
    return {"restarted": True, "restarted_at": now_iso}


def main(dry_run: bool = False, force_restart: bool = False) -> dict[str, Any]:
    current_ip = _discover_public_ipv4()
    state: dict[str, Any] = (wmill.get_state() if wmill else None) or {}
    last_ip = state.get("public_ipv4")

    if not last_ip and not force_restart:
        # First run: seed state without restarting an already-fresh pod
        new_state = {
            "public_ipv4": current_ip,
            "updated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        }
        if wmill and not dry_run:
            wmill.set_state(new_state)
        return {
            "action": "initialized",
            "public_ipv4": current_ip,
            "dry_run": dry_run,
        }

    if current_ip == last_ip and not force_restart:
        return {
            "action": "noop",
            "public_ipv4": current_ip,
        }

    restart_result = _restart_fluxer_statefulset(dry_run=dry_run)
    if wmill and not dry_run:
        wmill.set_state(
            {
                "public_ipv4": current_ip,
                "previous_ipv4": last_ip,
                "updated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            }
        )
    return {
        "action": "restarted" if not dry_run else "would_restart",
        "previous_ipv4": last_ip,
        "public_ipv4": current_ip,
        "force_restart": force_restart,
        "k8s": restart_result,
    }
