# requirements:
# requests
"""Windmill script: Health-gated, Ceph/HA/Vault/k3s-aware Proxmox VE rolling updater.

Designed to run inside Windmill's `default` worker group (2 replicas spread
across the 4 `shadow-*.swage` k3s worker nodes) via a 2-step Windmill Flow:

  Step 1 (`mode="other_nodes"`):
    - Detects which PVE host this Windmill worker pod sits on (`K8S_NODE_NAME`).
    - Upgrades & reboots the OTHER 3 PVE nodes sequentially (`serial: 1`), gating
      every node on:
        * Corosync quorum (4/4 votes)
        * Ceph `HEALTH_OK` (all OSDs up & in, 0 degraded PGs)
        * Vault Raft HA (vault-1..3.swage unsealed & healthy)
        * k3s nodes (all 4 `shadow-*.swage` nodes Ready)
        * Major-version safety brake (`proxmox-ve` / `ceph-mon` major jumps blocked
          unless `allow_major_upgrade=True`)
    - Before each live reboot: sets `ceph osd set noout`, enables Proxmox HA
      node-maintenance (live-migrates HA VMs/LXCs off the node), cordons + drains
      the node's pinned `shadow-<node>.swage` k3s worker, runs `apt-get dist-upgrade`
      and (optionally) `fwupdmgr update` to stage LVFS BIOS/UEFI firmware capsules,
      reboots if needed (with an extended timeout when firmware is staged), then
      disables maintenance, unsets `noout`, uncordons k3s, and waits for full
      cluster recovery before moving to the next node.
    - Returns `deferred_self_node` so Step 2 handles the final node safely.

  Step 2 (`mode="specific_nodes"`, `nodes=[deferred_self_node]`, Flow retries=2):
    - If Windmill schedules Step 2 onto the peer worker (already running on one
      of the 3 freshly-upgraded nodes), it upgrades & reboots the 4th node cleanly.
    - If Windmill schedules Step 2 back onto the worker sitting on `deferred_self_node`,
      it verifies a peer worker is Ready on another node, cordons `shadow-<self>`,
      deletes its own pod, and raises so Windmill's Flow retry dispatches Step 2 to
      the surviving peer worker.

Authentication:
  Zero static SSH keys. Mints an ephemeral Ed25519 keypair in a 0700 temp dir,
  signs it for 30m via Vault Kubernetes auth (`ssh-client-signer/sign/pve-updater`),
  and verifies Proxmox host certs strictly against Vault's SSH Host CA.
"""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

import requests

ALL_PVE_NODES = ["knight", "warrior", "paladin", "barbarian"]
PVE_TO_K8S = {n: f"shadow-{n}.swage" for n in ALL_PVE_NODES}
K8S_TO_PVE = {v: k for k, v in PVE_TO_K8S.items()}
VAULT_PEERS = [
    "https://vault-1.swage:8200/v1/sys/health",
    "https://vault-2.swage:8200/v1/sys/health",
    "https://vault-3.swage:8200/v1/sys/health",
]
MAJOR_GUARD_PACKAGES = ("proxmox-ve", "ceph-mon", "ceph-base")
REBOOT_TRIGGER_PREFIXES = (
    "proxmox-kernel",
    "pve-kernel",
    "pve-cluster",
    "corosync",
    "ceph-",
    "systemd",
    "libc6",
    "pve-qemu-kvm",
    "intel-microcode",
    "amd64-microcode",
)


def _log(msg: str) -> None:
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{ts}] {msg}", flush=True)


def _vault_env() -> tuple[str, str | bool]:
    vault_addr = os.environ.get("VAULT_ADDR", "https://vault.swage:8200").rstrip("/")
    ca_cert = os.environ.get("VAULT_CACERT", "/etc/ssl/swage/ca.crt")
    verify: str | bool = ca_cert if Path(ca_cert).exists() else True
    return vault_addr, verify


def _vault_login() -> tuple[str, str, str | bool]:
    vault_addr, verify = _vault_env()
    role = os.environ.get("VAULT_AUTH_ROLE", "windmill-worker")
    sa_token_path = Path("/var/run/secrets/kubernetes.io/serviceaccount/token")
    if sa_token_path.exists():
        jwt = sa_token_path.read_text(encoding="utf-8").strip()
        resp = requests.post(
            f"{vault_addr}/v1/auth/kubernetes/login",
            json={"role": role, "jwt": jwt},
            verify=verify,
            timeout=15,
        )
        resp.raise_for_status()
        return resp.json()["auth"]["client_token"], vault_addr, verify

    # Local dev/CLI fallback using ambient VAULT_TOKEN
    token = os.environ.get("VAULT_TOKEN") or (
        Path.home().joinpath(".vault-token").read_text(encoding="utf-8").strip()
        if Path.home().joinpath(".vault-token").exists()
        else ""
    )
    if not token:
        raise RuntimeError("No Kubernetes SA token or VAULT_TOKEN available for Vault auth")
    return token, vault_addr, verify


def _vault_kv_optional(token: str, vault_addr: str, verify: str | bool, kv_path: str) -> dict[str, Any]:
    try:
        resp = requests.get(
            f"{vault_addr}/v1/kv/data/{kv_path.lstrip('/')}",
            headers={"X-Vault-Token": token},
            verify=verify,
            timeout=10,
        )
        if resp.status_code == 200:
            return resp.json().get("data", {}).get("data", {})
    except Exception:
        pass
    return {}


def _notify_discord(webhook_url: str, title: str, lines: list[str], is_error: bool = False) -> None:
    if not webhook_url:
        return
    prefix = "❌" if is_error else "✅"
    body = f"**{prefix} {title}**\n" + "\n".join(lines)
    try:
        requests.post(webhook_url, json={"content": body[:1950]}, timeout=10)
    except Exception as exc:
        _log(f"Warning: Discord notification failed: {exc}")


class VaultSSHClient:
    """Ephemeral Vault-signed SSH client (principal=pve-updater, strict Host CA)."""

    def __init__(self, vault_token: str, vault_addr: str, verify: str | bool) -> None:
        self._tmpdir = tempfile.TemporaryDirectory(prefix="pve-updater-ssh-")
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

        # Mint short-lived pve-updater user cert
        pub_key = self.pub_path.read_text(encoding="utf-8").strip()
        sign_resp = requests.post(
            f"{vault_addr}/v1/ssh-client-signer/sign/pve-updater",
            headers={"X-Vault-Token": vault_token},
            json={
                "public_key": pub_key,
                "valid_principals": "pve-updater",
                "ttl": "30m",
            },
            verify=verify,
            timeout=15,
        )
        sign_resp.raise_for_status()
        signed_key = sign_resp.json()["data"]["signed_key"]
        self.cert_path.write_text(signed_key, encoding="utf-8")
        os.chmod(self.cert_path, 0o600)

        # Fetch Vault SSH Host CA for strict host verification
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

    def run(self, node: str, command: str, timeout: int = 300, check: bool = True) -> subprocess.CompletedProcess[str]:
        fqdn = f"{node}.swage"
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
            f"root@{fqdn}",
            command,
        ]
        res = subprocess.run(cmd, text=True, capture_output=True, timeout=timeout)
        if check and res.returncode != 0:
            raise RuntimeError(
                f"SSH command failed on {fqdn} (rc={res.returncode}): {command}\n"
                f"stdout: {res.stdout.strip()}\nstderr: {res.stderr.strip()}"
            )
        return res


def _kubectl(args: list[str], timeout: int = 180, check: bool = True) -> subprocess.CompletedProcess[str]:
    base_cmd = ["kubectl"]
    sa_dir = Path("/var/run/secrets/kubernetes.io/serviceaccount")
    sa_token = sa_dir / "token"
    sa_ca = sa_dir / "ca.crt"
    if sa_token.exists() and sa_ca.exists():
        # Windmill strips KUBERNETES_SERVICE_HOST/PORT from script subprocesses;
        # bind directly to the in-cluster API service DNS name + mounted SA creds.
        token = sa_token.read_text(encoding="utf-8").strip()
        base_cmd.extend([
            "--server=https://kubernetes.default.svc",
            f"--certificate-authority={sa_ca}",
            f"--token={token}",
        ])
    res = subprocess.run([*base_cmd, *args], text=True, capture_output=True, timeout=timeout)
    if check and res.returncode != 0:
        raise RuntimeError(
            f"kubectl {' '.join(args)} failed (rc={res.returncode}):\n"
            f"stdout: {res.stdout.strip()}\nstderr: {res.stderr.strip()}"
        )
    return res


def _detect_self_pve_node() -> tuple[str | None, str | None, str | None]:
    k8s_node = os.environ.get("K8S_NODE_NAME", "").strip().lower()
    pod_name = (
        os.environ.get("K8S_POD_NAME", "").strip()
        or os.environ.get("HOSTNAME", "").strip()
        or socket.gethostname().strip()
    )
    wm_worker = os.environ.get("WM_WORKER_NAME", "").strip()

    # Fallback: query windmill default worker pods via kubectl (works even if Windmill
    # filters Downward API env vars from script subprocesses)
    if not k8s_node:
        res = _kubectl(
            ["get", "pods", "-n", "windmill", "-l", "app=windmill-workers,workerGroup=default", "-o", "json"],
            check=False,
        )
        if res.returncode == 0 and res.stdout.strip():
            pods = json.loads(res.stdout).get("items", [])
            worker_suffix = wm_worker.split("-")[-1] if wm_worker else ""
            for p in pods:
                pname = p.get("metadata", {}).get("name", "")
                nname = (p.get("spec", {}).get("nodeName") or "").lower()
                if pname == pod_name or (worker_suffix and pname.endswith(f"-{worker_suffix}")):
                    pod_name = pname
                    k8s_node = nname
                    break

    if k8s_node in K8S_TO_PVE:
        return K8S_TO_PVE[k8s_node], k8s_node, pod_name
    for k, v in K8S_TO_PVE.items():
        if k8s_node and k.startswith(k8s_node):
            return v, k, pod_name
    return None, (k8s_node or None), (pod_name or None)


def _check_vault_ha(verify: str | bool) -> dict[str, Any]:
    results: dict[str, int | str] = {}
    all_ok = True
    for url in VAULT_PEERS:
        try:
            r = requests.get(url, verify=verify, timeout=5)
            results[url] = r.status_code
            if r.status_code not in (200, 429):
                all_ok = False
        except Exception as exc:
            results[url] = f"error:{exc}"
            all_ok = False
    return {"ok": all_ok, "peers": results}


def _check_k8s_nodes() -> dict[str, Any]:
    res = _kubectl(["get", "nodes", "-o", "json"], check=True)
    data = json.loads(res.stdout)
    statuses: dict[str, dict[str, Any]] = {}
    all_ok = True
    for item in data.get("items", []):
        name = item["metadata"]["name"]
        conds = {c["type"]: c["status"] for c in item.get("status", {}).get("conditions", [])}
        unsched = bool(item.get("spec", {}).get("unschedulable", False))
        ready = conds.get("Ready") == "True"
        statuses[name] = {"ready": ready, "unschedulable": unsched}
        if not ready:
            all_ok = False
    for expected in PVE_TO_K8S.values():
        if expected not in statuses or not statuses[expected]["ready"]:
            all_ok = False
    return {"ok": all_ok, "nodes": statuses}


def _check_pve_and_ceph(ssh: VaultSSHClient, probe_node: str) -> dict[str, Any]:
    out = ssh.run(
        probe_node,
        "set -e; echo '===CEPH==='; ceph health; echo '===PVECM==='; pvecm status",
        timeout=30,
    ).stdout
    ceph_line = ""
    quorate = False
    total_votes = 0
    in_ceph = False
    for line in out.splitlines():
        s = line.strip()
        if s == "===CEPH===":
            in_ceph = True
            continue
        if s == "===PVECM===":
            in_ceph = False
            continue
        if in_ceph and s and not ceph_line:
            ceph_line = s
        if s.startswith("Quorate:") and "Yes" in s:
            quorate = True
        if s.startswith("Total votes:"):
            try:
                total_votes = int(s.split(":", 1)[1].strip())
            except ValueError:
                pass
    ceph_ok = ceph_line.startswith("HEALTH_OK")
    pvecm_ok = quorate and total_votes >= len(ALL_PVE_NODES)
    return {
        "ok": ceph_ok and pvecm_ok,
        "ceph_health": ceph_line,
        "pvecm_quorate": quorate,
        "pvecm_total_votes": total_votes,
    }


def _assert_cluster_healthy(ssh: VaultSSHClient, probe_node: str, verify: str | bool, phase: str) -> dict[str, Any]:
    pve_ceph = _check_pve_and_ceph(ssh, probe_node)
    vault_ha = _check_vault_ha(verify)
    k8s = _check_k8s_nodes()
    summary = {"pve_ceph": pve_ceph, "vault_ha": vault_ha, "k8s": k8s}
    if not (pve_ceph["ok"] and vault_ha["ok"] and k8s["ok"]):
        raise RuntimeError(f"Cluster health gate failed ({phase}): {json.dumps(summary)}")
    return summary


def _wait_cluster_healthy(
    ssh: VaultSSHClient,
    probe_node: str,
    verify: str | bool,
    timeout_s: int,
) -> dict[str, Any]:
    deadline = time.time() + timeout_s
    last_err = ""
    while time.time() < deadline:
        try:
            return _assert_cluster_healthy(ssh, probe_node, verify, "post-reboot")
        except Exception as exc:
            last_err = str(exc)
            _log(f"Waiting for cluster recovery... ({last_err[:180]})")
            time.sleep(15)
    raise RuntimeError(f"Cluster failed to recover within {timeout_s}s: {last_err}")


def _inspect_node_updates(ssh: VaultSSHClient, node: str, refresh_apt: bool) -> dict[str, Any]:
    cmd = (
        ("apt-get update -qq && " if refresh_apt else "")
        + "echo '===UPGRADABLE==='; apt list --upgradable 2>/dev/null | tail -n +2; "
        + "echo '===REBOOT==='; test -f /var/run/reboot-required && echo YES || echo NO; "
        + "echo '===BIOS_REBOOT==='; "
        + "test -r /sys/class/firmware-attributes/dell-wmi-sysman/attributes/pending_reboot "
        + "&& grep -qx 1 /sys/class/firmware-attributes/dell-wmi-sysman/attributes/pending_reboot "
        + "&& echo YES || echo NO"
    )
    out = ssh.run(node, cmd, timeout=120).stdout
    upgradable: list[dict[str, str]] = []
    reboot_required = False
    bios_pending_reboot = False
    section = ""
    pat = re.compile(r"^([^/\s]+)/\S+\s+(\S+)\s+\S+\s+\[upgradable from:\s+([^\]]+)\]")
    for line in out.splitlines():
        s = line.strip()
        if s == "===UPGRADABLE===":
            section = "up"
            continue
        if s == "===REBOOT===":
            section = "rb"
            continue
        if s == "===BIOS_REBOOT===":
            section = "bios_rb"
            continue
        if section == "up" and s:
            m = pat.match(s)
            if m:
                upgradable.append({"pkg": m.group(1), "new": m.group(2), "old": m.group(3)})
        elif section == "rb" and s == "YES":
            reboot_required = True
        elif section == "bios_rb" and s == "YES":
            bios_pending_reboot = True

    major_bumps: list[dict[str, str]] = []
    triggers_reboot = reboot_required or bios_pending_reboot
    for u in upgradable:
        pkg = u["pkg"]
        if pkg in MAJOR_GUARD_PACKAGES:
            old_maj = re.sub(r"^\d+:", "", u["old"]).split(".")[0]
            new_maj = re.sub(r"^\d+:", "", u["new"]).split(".")[0]
            if old_maj != new_maj:
                major_bumps.append(u)
        if any(pkg.startswith(pref) for pref in REBOOT_TRIGGER_PREFIXES):
            triggers_reboot = True

    return {
        "upgradable_count": len(upgradable),
        "upgradable_sample": [f"{u['pkg']} {u['old']}->{u['new']}" for u in upgradable[:15]],
        "reboot_required_file": reboot_required,
        "bios_pending_reboot": bios_pending_reboot,
        "will_reboot": triggers_reboot,
        "major_bumps": major_bumps,
    }


def _inspect_firmware_updates(ssh: VaultSSHClient, node: str, refresh_fwupd: bool) -> dict[str, Any]:
    """Query LVFS hardware firmware updates via fwupdmgr (safe & read-only)."""
    has_fwupd = ssh.run(node, "command -v fwupdmgr >/dev/null 2>&1 && echo YES || echo NO", timeout=15).stdout.strip()
    if has_fwupd != "YES":
        return {
            "installed": False,
            "update_count": 0,
            "updates": [],
            "updates_sample": [],
            "pending_reboot": False,
            "will_reboot": False,
        }

    refresh_warning: str | None = None
    if refresh_fwupd:
        ref_res = ssh.run(
            node,
            "fwupdmgr refresh --no-unreported-check >/dev/null 2>&1; rc=$?; echo $rc",
            timeout=120,
            check=False,
        )
        ref_rc = ref_res.stdout.strip().splitlines()[-1] if ref_res.stdout.strip() else "1"
        if ref_rc not in ("0", "2"):
            refresh_warning = f"fwupdmgr refresh exited rc={ref_rc}; using cached LVFS metadata"
            _log(f"{node}: warning: {refresh_warning}")

    upd_res = ssh.run(
        node,
        "fwupdmgr get-updates --no-unreported-check --no-metadata-check --json",
        timeout=60,
        check=False,
    )
    updates: list[dict[str, Any]] = []
    if upd_res.returncode == 0 and upd_res.stdout.strip():
        data = json.loads(upd_res.stdout)
        for dev in data.get("Devices", []):
            flags = dev.get("Flags") or []
            releases = dev.get("Releases") or []
            if "updatable" not in flags or not releases or dev.get("UpdateError"):
                continue
            updates.append(
                {
                    "device": dev.get("Name", "unknown"),
                    "current": dev.get("Version", ""),
                    "new": releases[0].get("Version", ""),
                    "needs_reboot": "needs-reboot" in flags,
                }
            )
    elif upd_res.returncode != 2:
        raise RuntimeError(
            f"fwupdmgr get-updates failed on {node} (rc={upd_res.returncode}): "
            f"{upd_res.stderr.strip() or upd_res.stdout.strip()}"
        )

    pending_res = ssh.run(
        node,
        "fwupdmgr get-devices --no-unreported-check 2>/dev/null | grep -qi 'Update State:.*Needs reboot' && echo YES || echo NO",
        timeout=30,
        check=False,
    )
    pending_reboot = pending_res.stdout.strip() == "YES"

    report: dict[str, Any] = {
        "installed": True,
        "update_count": len(updates),
        "updates": updates,
        "updates_sample": [f"{u['device']} {u['current']}->{u['new']}" for u in updates],
        "pending_reboot": pending_reboot,
        "will_reboot": pending_reboot or any(u["needs_reboot"] for u in updates),
    }
    if refresh_warning:
        report["refresh_warning"] = refresh_warning
    return report


def _apply_firmware_updates(ssh: VaultSSHClient, node: str) -> dict[str, Any]:
    """Download and stage LVFS firmware capsules without triggering an immediate reboot."""
    res = ssh.run(
        node,
        "fwupdmgr update --assume-yes --no-reboot-check --no-unreported-check --no-metadata-check --no-security-fix --json",
        timeout=300,
        check=False,
    )
    if res.returncode not in (0, 2):
        raise RuntimeError(
            f"fwupdmgr update failed on {node} (rc={res.returncode}):\n"
            f"stdout: {res.stdout.strip()}\nstderr: {res.stderr.strip()}"
        )

    pending_res = ssh.run(
        node,
        "fwupdmgr get-devices --no-unreported-check 2>/dev/null | grep -qi 'Update State:.*Needs reboot' && echo YES || echo NO",
        timeout=30,
        check=False,
    )
    return {
        "applied": res.returncode == 0,
        "needs_reboot": (res.returncode == 0) or (pending_res.stdout.strip() == "YES"),
    }


def _wait_ha_drained(ssh: VaultSSHClient, node: str, timeout_s: int = 300) -> None:
    deadline = time.time() + timeout_s
    on_node_pat = re.compile(rf"^service\s+\S+\s+\({re.escape(node)},")
    transitioning_pat = re.compile(r"^service\s+\S+\s+\([^,]+,\s*(?:migrate|relocate|starting|stopping|fence)\b")
    while time.time() < deadline:
        out = ssh.run(node, "ha-manager status", timeout=30).stdout
        remaining = [
            line.strip()
            for line in out.splitlines()
            if on_node_pat.match(line.strip()) or transitioning_pat.match(line.strip())
        ]
        if not remaining:
            _log(f"{node}: all Proxmox HA services migrated off node and started")
            return
        _log(f"{node}: waiting for {len(remaining)} HA service(s) to finish migrating: {remaining}")
        time.sleep(10)
    raise RuntimeError(f"{node}: HA services failed to migrate within {timeout_s}s")


def _wait_k8s_api(timeout_s: int = 120) -> None:
    """Wait until the k3s API is reachable (handles brief k3s-lb / mariadb HA relocations)."""
    deadline = time.time() + timeout_s
    last_err = ""
    while time.time() < deadline:
        res = _kubectl(["get", "nodes", "-o", "name"], timeout=20, check=False)
        if res.returncode == 0:
            return
        last_err = (res.stderr or res.stdout).strip()[:160]
        _log(f"Waiting for k3s API after HA transition... ({last_err})")
        time.sleep(5)
    raise RuntimeError(f"k3s API did not become reachable within {timeout_s}s: {last_err}")


def _wait_node_reboot(ssh: VaultSSHClient, node: str, timeout_s: int) -> None:
    old_boot_id = ssh.run(node, "cat /proc/sys/kernel/random/boot_id", timeout=15).stdout.strip()
    _log(f"{node}: triggering reboot (old boot_id={old_boot_id})")
    ssh.run(node, "nohup sh -c 'sleep 2 && systemctl reboot' >/dev/null 2>&1 &", timeout=20)
    time.sleep(20)
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        res = ssh.run(
            node,
            "b=$(cat /proc/sys/kernel/random/boot_id 2>/dev/null) && "
            "systemctl is-active pve-cluster pvedaemon pveproxy vault-agent >/dev/null && "
            "echo READY:$b",
            timeout=15,
            check=False,
        )
        if res.returncode == 0 and "READY:" in res.stdout:
            new_boot_id = res.stdout.strip().split("READY:", 1)[1].strip()
            if new_boot_id and new_boot_id != old_boot_id:
                _log(f"{node}: back online on new boot_id={new_boot_id} with pve-cluster, pvedaemon, pveproxy, vault-agent active")
                return
            _log(f"{node}: still shutting down on old boot_id={old_boot_id}, waiting...")
        time.sleep(10)
    raise RuntimeError(f"{node}: did not return on a new boot_id within {timeout_s}s after reboot")


def _check_peer_worker_ready(self_k8s_node: str) -> bool:
    res = _kubectl(
        ["get", "pods", "-n", "windmill", "-l", "app=windmill-workers,workerGroup=default", "-o", "json"],
        check=True,
    )
    pods = json.loads(res.stdout).get("items", [])
    for p in pods:
        node = (p.get("spec", {}).get("nodeName") or "").lower()
        if not node or node == self_k8s_node:
            continue
        conds = {c["type"]: c["status"] for c in p.get("status", {}).get("conditions", [])}
        if conds.get("Ready") == "True":
            return True
    return False


def main(
    nodes: list[str] | None = None,
    mode: str = "other_nodes",
    dry_run: bool = True,
    allow_major_upgrade: bool = False,
    include_firmware: bool = True,
    refresh_apt: bool = True,
    reboot_timeout_s: int = 600,
    firmware_reboot_timeout_s: int = 900,
    recovery_timeout_s: int = 600,
    discord_webhook_vault_path: str = "homelab/windmill-workflows/proxmox",
) -> dict[str, Any]:
    """Execute health-gated rolling updates across Proxmox VE nodes.

    Args:
        nodes: Target PVE nodes (default: knight, warrior, paladin, barbarian).
        mode:
          - "other_nodes": upgrade all target nodes EXCEPT the PVE host hosting
            this Windmill worker pod, returning `deferred_self_node` for Flow Step 2.
          - "specific_nodes": upgrade the exact `nodes` list (auto-hands off to peer
            worker if scheduled onto the node being rebooted).
          - "all": upgrade all `nodes` in order (only safe outside k3s or in dry_run).
        dry_run: If True, run full pre-flight & update inspection without draining/upgrading/rebooting.
        allow_major_upgrade: If False, abort if proxmox-ve or ceph-mon has a major version bump.
        include_firmware: If True, inspect and stage LVFS hardware firmware updates via fwupdmgr.
        refresh_apt: Run `apt-get update` and `fwupdmgr refresh` during inspection (read-only).
        reboot_timeout_s: Max seconds to wait for a standard rebooted PVE host to return.
        firmware_reboot_timeout_s: Max seconds to wait when a BIOS/UEFI firmware capsule is staged.
        recovery_timeout_s: Max seconds to wait for Ceph/Corosync/Vault/k3s recovery after reboot.
        discord_webhook_vault_path: Optional Vault KV path holding `discord_webhook_url`.
    """
    target_nodes = list(nodes or ALL_PVE_NODES)
    for n in target_nodes:
        if n not in ALL_PVE_NODES:
            raise ValueError(f"Unknown Proxmox node '{n}' (expected subset of {ALL_PVE_NODES})")

    include_firmware = True if include_firmware is None else bool(include_firmware)
    self_pve, self_k8s, self_pod = _detect_self_pve_node()
    _log(
        f"Starting PVE rolling update: mode={mode} dry_run={dry_run} "
        f"self_pve={self_pve} ({self_k8s}, pod={self_pod}) targets={target_nodes}"
    )

    deferred_self_node: str | None = None
    if mode == "other_nodes":
        if self_pve and self_pve in target_nodes:
            deferred_self_node = self_pve
            run_nodes = [n for n in target_nodes if n != self_pve]
        else:
            run_nodes = target_nodes
    elif mode == "specific_nodes":
        run_nodes = target_nodes
        if not dry_run and self_pve and self_pve in run_nodes:
            k8s_node = PVE_TO_K8S[self_pve]
            _log(f"Landed on self node {self_pve} ({k8s_node}) in specific_nodes mode — verifying peer worker for handoff")
            if not _check_peer_worker_ready(k8s_node):
                raise RuntimeError(
                    f"Cannot hand off {self_pve}: no Ready peer windmill-workers-default pod found on another k3s node"
                )
            _kubectl(["cordon", k8s_node], check=True)
            if self_pod:
                _log(f"Deleting self pod {self_pod} so Windmill retry dispatches to peer worker on an upgraded node")
                _kubectl(["delete", "pod", "-n", "windmill", self_pod, "--wait=false"], check=False)
            raise RuntimeError(f"Handing off {self_pve} upgrade from {self_pod} to peer Windmill worker (retry expected)")
    elif mode == "all":
        run_nodes = target_nodes
    else:
        raise ValueError(f"Invalid mode '{mode}' (expected other_nodes, specific_nodes, or all)")

    vault_token, vault_addr, verify = _vault_login()
    kv_cfg = _vault_kv_optional(vault_token, vault_addr, verify, discord_webhook_vault_path)
    discord_webhook = kv_cfg.get("discord_webhook_url", "")

    ssh = VaultSSHClient(vault_token, vault_addr, verify)
    node_reports: dict[str, Any] = {}
    try:
        if not run_nodes:
            _log("No nodes to process in this step.")
            return {
                "dry_run": dry_run,
                "mode": mode,
                "self_pve_node": self_pve,
                "deferred_self_node": deferred_self_node,
                "nodes": node_reports,
            }

        # Global pre-flight check using the first target node
        preflight = _assert_cluster_healthy(ssh, run_nodes[0], verify, "initial pre-flight")
        _log(f"Initial pre-flight PASSED: Ceph={preflight['pve_ceph']['ceph_health']}, votes={preflight['pve_ceph']['pvecm_total_votes']}")

        for node in run_nodes:
            _log(f"=== Processing Proxmox node: {node} ===")
            _assert_cluster_healthy(ssh, node, verify, f"pre-{node}")
            info = _inspect_node_updates(ssh, node, refresh_apt=refresh_apt)
            fw_info = (
                _inspect_firmware_updates(ssh, node, refresh_fwupd=refresh_apt)
                if include_firmware
                else {
                    "installed": False,
                    "update_count": 0,
                    "updates": [],
                    "updates_sample": [],
                    "pending_reboot": False,
                    "will_reboot": False,
                }
            )
            node_reports[node] = {"inspect": info, "firmware": fw_info}

            if info["major_bumps"] and not allow_major_upgrade:
                msg = f"{node}: blocked by major-version safety brake: {info['major_bumps']}"
                _log(msg)
                node_reports[node]["action"] = "blocked_major_upgrade"
                _notify_discord(discord_webhook, "Proxmox Rolling Update Blocked (Major Version)", [msg], is_error=True)
                if not dry_run:
                    raise RuntimeError(msg)
                continue

            has_apt_work = info["upgradable_count"] > 0 or info["reboot_required_file"] or info["bios_pending_reboot"]
            has_fw_work = include_firmware and (fw_info["update_count"] > 0 or fw_info["pending_reboot"])

            if not has_apt_work and not has_fw_work:
                _log(f"{node}: OS & firmware already up to date and no reboot required — skipping")
                node_reports[node]["action"] = "up_to_date"
                continue

            planned_reboot = info["will_reboot"] or (include_firmware and fw_info["will_reboot"])
            if dry_run:
                _log(
                    f"[DRY-RUN] {node}: would upgrade {info['upgradable_count']} apt package(s), "
                    f"{fw_info['update_count']} firmware update(s) {fw_info['updates_sample']}, "
                    f"will_reboot={planned_reboot}"
                )
                node_reports[node]["action"] = "dry_run_would_upgrade"
                continue

            k8s_node = PVE_TO_K8S[node]
            noout_set = False
            maint_enabled = False
            k8s_cordoned = False
            try:
                _log(f"{node}: setting Ceph noout + Proxmox HA node-maintenance")
                ssh.run(node, "ceph osd set noout", timeout=30)
                noout_set = True
                ssh.run(node, f"ha-manager crm-command node-maintenance enable {node}", timeout=30)
                maint_enabled = True
                _wait_ha_drained(ssh, node, timeout_s=300)
                _wait_k8s_api(timeout_s=120)

                _log(f"{node}: cordoning & draining k3s node {k8s_node}")
                _kubectl(["cordon", k8s_node], check=True)
                k8s_cordoned = True
                _kubectl(
                    [
                        "drain", k8s_node,
                        "--ignore-daemonsets",
                        "--delete-emptydir-data",
                        "--force",
                        "--timeout=180s",
                    ],
                    timeout=210,
                    check=True,
                )

                if info["upgradable_count"] > 0:
                    _log(f"{node}: running apt-get dist-upgrade -y ({info['upgradable_count']} packages)")
                    ssh.run(
                        node,
                        "DEBIAN_FRONTEND=noninteractive apt-get dist-upgrade -y "
                        "-o Dpkg::Options::=--force-confold -o Dpkg::Options::=--force-confdef",
                        timeout=900,
                    )

                fw_staged_reboot = False
                if include_firmware and fw_info["update_count"] > 0:
                    _log(f"{node}: staging {fw_info['update_count']} LVFS firmware update(s): {fw_info['updates_sample']}")
                    fw_apply = _apply_firmware_updates(ssh, node)
                    node_reports[node]["firmware_apply"] = fw_apply
                    fw_staged_reboot = fw_apply["needs_reboot"]

                # Re-check whether reboot is needed after dist-upgrade / fwupdmgr
                rb_check = ssh.run(
                    node,
                    "test -f /var/run/reboot-required && echo YES || echo NO",
                    timeout=20,
                ).stdout.strip()
                needs_reboot = (
                    info["will_reboot"]
                    or (rb_check == "YES")
                    or fw_staged_reboot
                    or (include_firmware and fw_info["pending_reboot"])
                )

                if needs_reboot:
                    effective_reboot_timeout = (
                        max(reboot_timeout_s, firmware_reboot_timeout_s)
                        if (fw_staged_reboot or (include_firmware and fw_info["pending_reboot"]))
                        else reboot_timeout_s
                    )
                    _wait_node_reboot(ssh, node, timeout_s=effective_reboot_timeout)
                    node_reports[node]["rebooted"] = True
                else:
                    node_reports[node]["rebooted"] = False

                _log(f"{node}: disabling HA maintenance, unsetting Ceph noout, uncordoning {k8s_node}")
                ssh.run(node, f"ha-manager crm-command node-maintenance disable {node}", timeout=30)
                maint_enabled = False
                ssh.run(node, "ceph osd unset noout", timeout=30)
                noout_set = False
                _wait_k8s_api(timeout_s=120)
                _kubectl(["uncordon", k8s_node], check=True)
                k8s_cordoned = False

                _wait_cluster_healthy(ssh, node, verify, timeout_s=recovery_timeout_s)
                node_reports[node]["action"] = "upgraded_and_verified"
                _log(f"{node}: upgrade & full cluster recovery PASSED")
            except Exception as exc:
                # Best-effort cleanup of Ceph noout if the node is reachable, then halt immediately
                if noout_set:
                    probe = next((n for n in ALL_PVE_NODES if n != node), node)
                    try:
                        ssh.run(probe, "ceph osd unset noout", timeout=20, check=False)
                    except Exception:
                        pass
                _notify_discord(
                    discord_webhook,
                    f"Proxmox Rolling Update FAILED on {node}",
                    [
                        f"Error: {exc}",
                        f"State flags: noout_was_set={noout_set}, maint_enabled={maint_enabled}, k8s_cordoned={k8s_cordoned}",
                        "Rolling update HALTED — remaining nodes untouched.",
                    ],
                    is_error=True,
                )
                raise

        # If we deferred self_pve for Flow Step 2 in live mode, cordon it now so peer worker stays isolated
        if deferred_self_node and not dry_run:
            _log(f"Pre-cordoning {PVE_TO_K8S[deferred_self_node]} ahead of Flow Step 2 handoff")
            _kubectl(["cordon", PVE_TO_K8S[deferred_self_node]], check=True)

        summary_lines = [
            f"- `{n}`: {r.get('action')} ({r.get('inspect', {}).get('upgradable_count', 0)} pkgs, "
            f"{r.get('firmware', {}).get('update_count', 0)} fw, "
            f"reboot={r.get('rebooted', r.get('inspect', {}).get('will_reboot') or r.get('firmware', {}).get('will_reboot'))})"
            for n, r in node_reports.items()
        ]
        if not dry_run:
            _notify_discord(
                discord_webhook,
                f"Proxmox Rolling Update ({mode}) Complete",
                summary_lines,
                is_error=False,
            )

        return {
            "dry_run": dry_run,
            "mode": mode,
            "self_pve_node": self_pve,
            "deferred_self_node": deferred_self_node,
            "preflight": preflight,
            "nodes": node_reports,
        }
    finally:
        ssh.close()
