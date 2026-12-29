# Windmill Proxmox VE Rolling Update Workflow

Automates safe, health-gated rolling updates and reboots across the 4-node `Expedition` Proxmox VE + Ceph cluster (`knight`, `warrior`, `paladin`, `barbarian`) directly from **Windmill on k3s**.

## How It Works
1. **Zero static SSH keys:** Each run authenticates to Vault via Kubernetes ServiceAccount JWT (`role=windmill-worker`), generates an ephemeral Ed25519 keypair, signs it for 30m via `ssh-client-signer/sign/pve-updater`, and verifies Proxmox host certs strictly against Vault's SSH Host CA.
2. **Least-privilege host scope:** Only the 4 physical Proxmox nodes accept principal `pve-updater` for `root` (`/etc/ssh/auth_principals/root`, managed by `Ansible/roles/pve_host`).
3. **2-Step Self-Aware HA Flow (`f/proxmox/pve_rolling_update_flow`):**
   - Requires 2 `windmill-workers-default` replicas spread across distinct `shadow-*.swage` k3s nodes (`Kubernetes-Flux/clusters/my-cluster/windmill/windmill-helm.yaml`).
   - **Step 1 (`batch_1_other_nodes`):** Upgrades and reboots the 3 PVE nodes *not* hosting the current Windmill worker pod, one at a time.
   - **Step 2 (`batch_2_final_node`):** Upgrades the 4th PVE node on the peer Windmill worker (if scheduled onto the target node, it cordons, self-evicts, and Windmill's retry dispatches Step 2 to the peer worker on an already-upgraded node).
4. **Per-Node Safety Gates:**
   - Pre-flight: Corosync 4/4 quorate, Ceph `HEALTH_OK`, Vault `vault-1..3.swage` healthy & unsealed, k3s 4/4 `Ready`.
   - Major-version brake: blocks major bumps on `proxmox-ve` or `ceph-mon` unless `allow_major_upgrade=true`.
   - Drain: `ceph osd set noout` → `ha-manager node-maintenance enable` (wait for HA live-migrations) → `kubectl cordon` + `kubectl drain shadow-<node>.swage`.
   - Upgrade & firmware: runs `apt-get dist-upgrade` and (when `include_firmware=true` and `fwupdmgr` is installed via `Ansible/roles/pve_host`) stages LVFS Dell BIOS/UEFI firmware capsules (`fwupdmgr update --assume-yes --no-reboot-check`).
   - Reboot (if needed; uses an extended `900s` timeout when a firmware capsule is staged) → disable maintenance → `ceph osd unset noout` → `kubectl uncordon` → wait until Ceph `HEALTH_OK`, Corosync 4/4, Vault 3/3, and k3s 4/4 `Ready` before continuing.

## Deployment
```bash
chmod +x ./deploy-windmill.sh
./deploy-windmill.sh
```

## Optional Discord Alerts
Store a Discord webhook URL in Vault KV at `kv/homelab/windmill-workflows/proxmox`:
```bash
vault kv put kv/homelab/windmill-workflows/proxmox discord_webhook_url="https://discord.com/api/webhooks/..."
```
