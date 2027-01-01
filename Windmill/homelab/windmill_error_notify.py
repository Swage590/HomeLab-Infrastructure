# requirements:
# requests
"""Windmill Workspace Error Handler -> Fluxer notification webhook.

Configure in Windmill UI:
  Workspace Settings -> Error Handler -> Custom Script -> f/homelab/windmill_error_notify

Reads the Fluxer webhook URL from HashiCorp Vault KV
(`kv/homelab/windmill-workflows/notifications`, field `webhook_url`) using
the in-cluster Kubernetes ServiceAccount (`windmill-worker` Vault role).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import requests

VAULT_ADDR = os.environ.get("VAULT_ADDR", "https://vault.swage:8200")
VAULT_K8S_ROLE = "windmill-worker"
VAULT_KV_PATH = "homelab/windmill-workflows/notifications"
WINDMILL_PUBLIC_URL = "https://windmill.swages.net"


def _get_vault_ca() -> str | bool:
    env_ca = os.environ.get("VAULT_CACERT")
    for candidate in (env_ca, "/etc/ssl/swage/ca.crt", "/certs/vault-ca/ca.crt", "/etc/ssl/certs/ca-certificates.crt"):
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
    workspace_id: str = "homelab",
    job_id: str = "",
    path: str = "",
    is_flow: bool = False,
    started_at: str = "",
    error: Any = None,
    test_message: str = "",
) -> dict[str, Any]:
    webhook_url = _fetch_webhook_url()

    if test_message:
        payload = {
            "username": "Windmill",
            "embeds": [
                {
                    "title": "Windmill Notification Test",
                    "description": test_message[:1800],
                    "color": 0x3BA87A,
                    "footer": {"text": f"windmill.swages.net • workspace:{workspace_id}"},
                }
            ],
        }
        resp = requests.post(webhook_url, json=payload, timeout=10)
        resp.raise_for_status()
        return {"sent": True, "mode": "test", "http_status": resp.status_code}

    if isinstance(error, dict):
        err_msg = error.get("message") or json.dumps(error)
    elif error is None:
        err_msg = "Unknown error (no details provided)"
    else:
        err_msg = str(error)
    if len(err_msg) > 1200:
        err_msg = err_msg[:1200] + "\n…"

    kind = "Flow" if is_flow else "Script"
    run_url = f"{WINDMILL_PUBLIC_URL}/run/{job_id}?workspace={workspace_id}" if job_id else WINDMILL_PUBLIC_URL

    fields = [
        {"name": kind, "value": f"`{path or 'unknown'}`", "inline": True},
        {"name": "Workspace", "value": f"`{workspace_id}`", "inline": True},
    ]
    if job_id:
        fields.append({"name": "Job Run", "value": f"[View in Windmill]({run_url})", "inline": False})

    payload = {
        "username": "Windmill",
        "embeds": [
            {
                "title": f"❌ Windmill {kind} Failed",
                "description": f"```\n{err_msg}\n```",
                "color": 0xE05252,
                "fields": fields,
                "footer": {"text": f"windmill.swages.net • started {started_at or 'n/a'}"},
            }
        ],
    }

    resp = requests.post(webhook_url, json=payload, timeout=10)
    resp.raise_for_status()
    return {"sent": True, "job_id": job_id, "path": path, "http_status": resp.status_code}
