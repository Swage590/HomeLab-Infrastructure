# requirements:
# requests
"""Windmill scheduled script: Automated Hermes Backend Updater.

Schedule: daily at 07:30 UTC (`0 30 7 * * *`, timezone `UTC`) — cleanly inside
the homelab maintenance window: after `apt-daily-upgrade` (06:00–07:00 UTC),
before `hermes` reboot check (08:05 UTC), and well before Vault/DB/k3s reboots
(08:15–09:40 UTC).

Behavior:
  1. Queries Hermes Kanban API (`GET /api/plugins/kanban/board`) for any active
     `running` tasks. If any task is in progress (and `force=False`), defers
     cleanly without touching `hermes-gateway.service`.
  2. Mints an ephemeral 15m Vault SSH certificate (`ssh-client-signer/sign/hermes-updater`,
     principal `hermes-updater`, strict Vault Host CA verification) with zero
     static SSH keys.
  3. Runs `hermes update --check` on `hermes.swage`. If already current, exits
     cleanly.
  4. If a new release is available (and `dry_run=False`), re-verifies no Kanban
     task started, runs `hermes update --yes` (which snapshots state, updates
     code/deps/webapp, and gracefully drains/restarts `hermes-gateway.service`),
     verifies the gateway + API come back healthy, and posts a Fluxer summary.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

import requests

DEFAULT_HERMES_HOST = "hermes.swage"
DEFAULT_HERMES_USER = "swage"
DEFAULT_HERMES_API_URL = "http://hermes.swage:9120"
VAULT_HERMES_KV_PATH = "homelab/windmill-workflows/hermes"
VAULT_NOTIFY_KV_PATH = "homelab/windmill-workflows/notifications"
ACTIVE_KANBAN_COLUMNS = {"running", "in_progress"}


def _log(msg: str) -> None:
    ts = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())
    print(f"[{ts}] {msg}", flush=True)


def _vault_env() -> tuple[str, str | bool]:
    vault_addr = os.environ.get("VAULT_ADDR", "https://vault.swage:8200").rstrip("/")
    for candidate in (
        os.environ.get("VAULT_CACERT"),
        "/etc/ssl/swage/ca.crt",
        "/certs/vault-ca/ca.crt",
        "/etc/ssl/certs/ca-certificates.crt",
    ):
        if candidate and Path(candidate).exists():
            return vault_addr, candidate
    return vault_addr, True


def _vault_login() -> tuple[str, str, str | bool]:
    vault_addr, verify = _vault_env()
    role = os.environ.get("VAULT_AUTH_ROLE", "windmill-worker")
    sa_token = Path("/var/run/secrets/kubernetes.io/serviceaccount/token")
    if sa_token.exists():
        jwt = sa_token.read_text(encoding="utf-8").strip()
        resp = requests.post(
            f"{vault_addr}/v1/auth/kubernetes/login",
            json={"role": role, "jwt": jwt},
            verify=verify,
            timeout=15,
        )
        resp.raise_for_status()
        return resp.json()["auth"]["client_token"], vault_addr, verify

    token = os.environ.get("VAULT_TOKEN") or (
        Path.home().joinpath(".vault-token").read_text(encoding="utf-8").strip()
        if Path.home().joinpath(".vault-token").exists()
        else ""
    )
    if not token:
        raise RuntimeError("No Kubernetes SA token or VAULT_TOKEN available for Vault auth")
    return token, vault_addr, verify


def _vault_read_kv(token: str, vault_addr: str, verify: str | bool, subpath: str, required: bool = True) -> dict[str, Any]:
    resp = requests.get(
        f"{vault_addr}/v1/kv/data/{subpath.lstrip('/')}",
        headers={"X-Vault-Token": token},
        verify=verify,
        timeout=15,
    )
    if not required and resp.status_code == 404:
        return {}
    resp.raise_for_status()
    return resp.json().get("data", {}).get("data", {})


def _get_running_kanban_tasks(api_url: str, token: str) -> list[dict[str, Any]]:
    headers = {"Authorization": f"Bearer {token}"}
    resp = requests.get(f"{api_url}/api/plugins/kanban/board", headers=headers, timeout=15)
    resp.raise_for_status()
    data = resp.json()
    running: list[dict[str, Any]] = []
    columns = data.get("columns") or []
    if isinstance(columns, list):
        for col in columns:
            if not isinstance(col, dict):
                continue
            name = str(col.get("name") or "").strip().lower()
            if name in ACTIVE_KANBAN_COLUMNS:
                for task in col.get("tasks") or []:
                    if isinstance(task, dict):
                        running.append({
                            "id": task.get("id"),
                            "title": task.get("title"),
                            "assignee": task.get("assignee"),
                            "status": task.get("status") or name,
                        })
    elif isinstance(columns, dict):
        for name, tasks in columns.items():
            if str(name).strip().lower() in ACTIVE_KANBAN_COLUMNS and isinstance(tasks, list):
                for task in tasks:
                    if isinstance(task, dict):
                        running.append({
                            "id": task.get("id"),
                            "title": task.get("title"),
                            "assignee": task.get("assignee"),
                            "status": task.get("status") or name,
                        })
    return running


class VaultHermesSSH:
    """Ephemeral Vault-signed SSH client (principal=hermes-updater, strict Host CA)."""

    def __init__(self, vault_token: str, vault_addr: str, verify: str | bool) -> None:
        self._tmpdir = tempfile.TemporaryDirectory(prefix="hermes-updater-ssh-")
        os.chmod(self._tmpdir.name, 0o700)
        self.key_path = Path(self._tmpdir.name) / "id_ed25519"
        self.pub_path = Path(self._tmpdir.name) / "id_ed25519.pub"
        self.cert_path = Path(self._tmpdir.name) / "id_ed25519-cert.pub"
        self.known_hosts_path = Path(self._tmpdir.name) / "known_hosts"

        subprocess.run(
            ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(self.key_path)],
            check=True,
        )
        os.chmod(self.key_path, 0o600)

        pub_key = self.pub_path.read_text(encoding="utf-8").strip()
        sign_resp = requests.post(
            f"{vault_addr}/v1/ssh-client-signer/sign/hermes-updater",
            headers={"X-Vault-Token": vault_token},
            json={
                "public_key": pub_key,
                "valid_principals": "hermes-updater",
                "ttl": "15m",
            },
            verify=verify,
            timeout=15,
        )
        sign_resp.raise_for_status()
        signed_key = sign_resp.json()["data"]["signed_key"]
        self.cert_path.write_text(signed_key, encoding="utf-8")
        os.chmod(self.cert_path, 0o600)

        ca_resp = requests.get(
            f"{vault_addr}/v1/ssh-host-signer/public_key",
            verify=verify,
            timeout=15,
        )
        ca_resp.raise_for_status()
        host_ca = ca_resp.text.strip()
        self.known_hosts_path.write_text(f"@cert-authority * {host_ca}\n", encoding="utf-8")
        os.chmod(self.known_hosts_path, 0o644)

    def close(self) -> None:
        self._tmpdir.cleanup()

    def run(
        self,
        host: str,
        user: str,
        command: str,
        timeout: int = 300,
        check: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        wrapped = (
            'export HOME="/home/' + user + '"; '
            'export HERMES_HOME="$HOME/.hermes"; '
            'export XDG_RUNTIME_DIR="/run/user/$(id -u)"; '
            'export DBUS_SESSION_BUS_ADDRESS="unix:path=$XDG_RUNTIME_DIR/bus"; '
            'export PATH="$HOME/bin:$HOME/.local/bin:$HERMES_HOME/hermes-agent/.hermes/bin:$PATH"; '
            + command
        )
        cmd = [
            "ssh",
            "-n",
            "-o", "BatchMode=yes",
            "-o", "IdentitiesOnly=yes",
            "-o", "IdentityAgent=none",
            "-o", "StrictHostKeyChecking=yes",
            "-o", f"UserKnownHostsFile={self.known_hosts_path}",
            "-o", "GlobalKnownHostsFile=/dev/null",
            "-o", "ConnectTimeout=10",
            "-o", "ServerAliveInterval=15",
            "-o", "ServerAliveCountMax=3",
            "-i", str(self.key_path),
            "-o", f"CertificateFile={self.cert_path}",
            f"{user}@{host}",
            wrapped,
        ]
        res = subprocess.run(cmd, text=True, capture_output=True, timeout=timeout)
        if check and res.returncode != 0:
            raise RuntimeError(
                f"SSH command failed on {user}@{host} (rc={res.returncode}): {command}\n"
                f"stdout: {res.stdout.strip()[-1500:]}\n"
                f"stderr: {res.stderr.strip()[-1500:]}"
            )
        return res


def _parse_version_line(output: str) -> str:
    for line in output.splitlines():
        s = line.strip()
        if s.startswith("Hermes Agent"):
            return s
    return output.strip().splitlines()[0] if output.strip() else "unknown"


def _update_is_available(check_output: str) -> bool:
    low = check_output.lower()
    if "already up to date" in low or "already on the latest" in low or "up to date" in low:
        return False
    return (
        "run `hermes update`" in low
        or "run 'hermes update'" in low
        or "release available" in low
        or "update available" in low
    )


def _wait_for_hermes_ready(
    ssh: VaultHermesSSH,
    host: str,
    user: str,
    api_url: str,
    token: str,
    timeout_seconds: int = 90,
) -> None:
    deadline = time.time() + timeout_seconds
    headers = {"Authorization": f"Bearer {token}"}
    last_err = "unknown"
    while time.time() < deadline:
        svc = ssh.run(
            host,
            user,
            "systemctl --user is-active hermes-gateway.service",
            timeout=20,
            check=False,
        )
        if svc.returncode == 0 and svc.stdout.strip() == "active":
            try:
                r = requests.get(f"{api_url}/api/plugins/kanban/board", headers=headers, timeout=5)
                if r.status_code == 200:
                    return
                last_err = f"API HTTP {r.status_code}"
            except Exception as exc:
                last_err = f"API error: {exc}"
        else:
            last_err = f"systemd state={svc.stdout.strip() or svc.stderr.strip()}"
        time.sleep(3)
    raise RuntimeError(f"Hermes gateway did not become healthy within {timeout_seconds}s ({last_err})")


def _notify_fluxer(webhook_url: str, version_before: str, version_after: str) -> None:
    if not webhook_url:
        return
    payload = {
        "username": "Windmill",
        "embeds": [
            {
                "title": "✅ Hermes Backend Auto-Updated",
                "description": f"**Before:** `{version_before}`\n**After:** `{version_after}`",
                "color": 0x3BA87A,
                "footer": {"text": "windmill.swages.net • f/hermes/hermes_auto_update"},
            }
        ],
    }
    try:
        requests.post(webhook_url, json=payload, timeout=10)
    except Exception as exc:
        _log(f"Warning: Fluxer notification failed: {exc}")


def main(
    hermes_host: str = "hermes.swage",
    hermes_user: str = "swage",
    dry_run: bool = False,
    force: bool = False,
) -> dict[str, Any]:
    hermes_host = hermes_host or DEFAULT_HERMES_HOST
    hermes_user = hermes_user or DEFAULT_HERMES_USER
    vault_token, vault_addr, verify = _vault_login()
    hermes_secrets = _vault_read_kv(vault_token, vault_addr, verify, VAULT_HERMES_KV_PATH)
    notify_secrets = _vault_read_kv(vault_token, vault_addr, verify, VAULT_NOTIFY_KV_PATH, required=False)

    api_url = (hermes_secrets.get("hermes_api_url") or DEFAULT_HERMES_API_URL).rstrip("/")
    api_token = hermes_secrets["hermes_dashboard_token"]
    webhook_url = str(notify_secrets.get("webhook_url") or "")

    # 1. Defer cleanly if any Hermes Kanban task is currently running
    if not force:
        running = _get_running_kanban_tasks(api_url, api_token)
        if running:
            _log(f"Deferring Hermes update: {len(running)} Kanban task(s) in progress.")
            return {
                "status": "deferred",
                "reason": "kanban_tasks_running",
                "running_tasks": running,
            }

    ssh = VaultHermesSSH(vault_token, vault_addr, verify)
    try:
        # 2. Check current version & update availability
        ver_before_res = ssh.run(hermes_host, hermes_user, "hermes --version", timeout=30)
        version_before = _parse_version_line(ver_before_res.stdout)
        _log(f"Current version: {version_before}")

        check_res = ssh.run(hermes_host, hermes_user, "hermes update --check", timeout=60, check=False)
        check_combined = "\n".join(part for part in (check_res.stdout.strip(), check_res.stderr.strip()) if part)
        _log(f"Update check output:\n{check_combined}")

        if check_res.returncode != 0 and not _update_is_available(check_combined):
            raise RuntimeError(f"hermes update --check failed (rc={check_res.returncode}): {check_combined}")

        if not _update_is_available(check_combined):
            return {
                "status": "up_to_date",
                "version": version_before,
                "check_output": check_combined,
            }

        if dry_run:
            return {
                "status": "update_available_dry_run",
                "version_before": version_before,
                "check_output": check_combined,
            }

        # 3. Final race check right before applying update
        if not force:
            running = _get_running_kanban_tasks(api_url, api_token)
            if running:
                _log(f"Deferring Hermes update right before apply: {len(running)} task(s) started.")
                return {
                    "status": "deferred",
                    "reason": "kanban_tasks_running",
                    "running_tasks": running,
                }

        # 4. Run non-interactive update (snapshots state, updates git/deps/webapp, drains & restarts gateway)
        _log("Applying Hermes update (`hermes update --yes`)...")
        update_res = ssh.run(hermes_host, hermes_user, "hermes update --yes", timeout=600)
        update_tail = (update_res.stdout or "")[-2000:].strip()
        _log("hermes update --yes completed; verifying gateway & API readiness...")

        # 5. Wait for gateway systemd unit + HTTP API health
        _wait_for_hermes_ready(ssh, hermes_host, hermes_user, api_url, api_token, timeout_seconds=90)

        ver_after_res = ssh.run(hermes_host, hermes_user, "hermes --version", timeout=30)
        version_after = _parse_version_line(ver_after_res.stdout)
        _log(f"Updated successfully: {version_before} -> {version_after}")

        _notify_fluxer(webhook_url, version_before, version_after)

        return {
            "status": "updated",
            "version_before": version_before,
            "version_after": version_after,
            "update_output_tail": update_tail,
        }
    finally:
        ssh.close()
