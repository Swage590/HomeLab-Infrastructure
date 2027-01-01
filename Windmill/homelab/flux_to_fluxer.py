# requirements:
# requests
"""Windmill webhook bridge: Flux CD (`type: generic`) -> Fluxer rich embed.

Works around Flux notification-controller sending `"icon_url": ""` on its
Slack/Discord payload (which Fluxer's `/slack` validator rejects with 400).
Flux `Provider/discord-flux-chan` (`spec.type: generic`) POSTs raw Flux Event
JSON directly to this script's in-cluster Windmill endpoint:
  http://windmill-app.windmill.svc.cluster.local:8000/api/w/homelab/jobs/run/p/f/homelab/flux_to_fluxer

Reads the Fluxer webhook URL from Vault KV (`kv/homelab/windmill-workflows/flux`,
field `webhook_url`) using the `windmill-worker` Kubernetes SA role.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import requests

VAULT_ADDR = os.environ.get("VAULT_ADDR", "https://vault.swage:8200")
VAULT_K8S_ROLE = "windmill-worker"
VAULT_KV_PATH = "homelab/windmill-workflows/flux"


def _get_vault_ca() -> str | bool:
    env_ca = os.environ.get("VAULT_CACERT")
    for candidate in (
        env_ca,
        "/etc/ssl/swage/ca.crt",
        "/certs/vault-ca/ca.crt",
        "/etc/ssl/certs/ca-certificates.crt",
    ):
        if candidate and Path(candidate).exists():
            return candidate
    return True


def _fetch_webhook_url() -> str:
    jwt_path = Path("/var/run/secrets/kubernetes.io/serviceaccount/token")
    if not jwt_path.exists():
        raise RuntimeError("Missing Kubernetes ServiceAccount token for Vault auth")
    verify = _get_vault_ca()
    jwt = jwt_path.read_text(encoding="utf-8").strip()

    login = requests.post(
        f"{VAULT_ADDR}/v1/auth/kubernetes/login",
        json={"role": VAULT_K8S_ROLE, "jwt": jwt},
        verify=verify,
        timeout=10,
    )
    login.raise_for_status()
    vault_token = login.json()["auth"]["client_token"]

    kv = requests.get(
        f"{VAULT_ADDR}/v1/kv/data/{VAULT_KV_PATH}",
        headers={"X-Vault-Token": vault_token},
        verify=verify,
        timeout=10,
    )
    kv.raise_for_status()
    url = kv.json().get("data", {}).get("data", {}).get("webhook_url", "")
    if not url:
        raise RuntimeError(f"Empty webhook_url at kv/data/{VAULT_KV_PATH}")
    return url


def main(
    involvedObject: dict[str, Any] | None = None,
    severity: str = "info",
    timestamp: str = "",
    message: str = "",
    reason: str = "",
    metadata: dict[str, Any] | None = None,
    reportingController: str = "flux",
    reportingInstance: str = "",
) -> dict[str, Any]:
    webhook_url = _fetch_webhook_url()

    obj = involvedObject if isinstance(involvedObject, dict) else {}
    kind = str(obj.get("kind") or "Resource")
    ns = str(obj.get("namespace") or "")
    name = str(obj.get("name") or "unknown")
    target = f"{ns}/{name}" if ns else name

    sev = str(severity or "info").lower()
    is_error = sev == "error" or "fail" in str(reason).lower()
    color = 0xE05252 if is_error else 0x3BA87A
    icon = "❌" if is_error else "✅"

    fields: list[dict[str, Any]] = [
        {"name": "Object", "value": f"`{kind}/{target}`", "inline": True},
        {"name": "Reason", "value": f"`{reason or 'n/a'}`", "inline": True},
        {"name": "Controller", "value": f"`{reportingController or 'flux'}`", "inline": True},
    ]

    if isinstance(metadata, dict):
        for key, val in list(metadata.items())[:8]:
            if val is None or str(val).strip() == "":
                continue
            fields.append(
                {
                    "name": str(key)[:256],
                    "value": f"`{str(val)[:1000]}`",
                    "inline": len(str(val)) < 48,
                }
            )

    desc = str(message or "").strip()
    if len(desc) > 1800:
        desc = desc[:1800] + "\n…"

    embed: dict[str, Any] = {
        "title": f"{icon} {kind} — {target}"[:256],
        "description": desc or None,
        "color": color,
        "fields": fields,
        "footer": {"text": f"Flux CD • {sev}"},
    }
    if timestamp:
        embed["timestamp"] = timestamp

    payload = {
        "username": reportingController or "Flux CD",
        "embeds": [embed],
    }

    resp = requests.post(webhook_url, json=payload, timeout=10)
    resp.raise_for_status()
    return {
        "sent": True,
        "object": f"{kind}/{target}",
        "severity": sev,
        "http_status": resp.status_code,
    }
