# HashiCorp Vault Raft HA Role (`Vault-1`, `Vault-2`, `Vault-3`)

Deploys a 3-node HashiCorp Vault Integrated Raft cluster with:
- **GCP Cloud KMS** auto-unseal
- **Keepalived floating VIP** (`10.59.20.230` → `vault.swage`) tracking the active Raft leader
- **`vault-plugin-secrets-onepassword` v1.1.2** (connects to 1Password Connect on `op-connect`)
- **Daily `00:00` Raft snapshot backups** to `/mnt/sharedrive/Backups/vault/`
- **Staggered `auto_reboot_time`** (`03:00`, `03:20`, `03:40`) so Raft quorum is preserved during patching

## Phase 2 One-Time Initialization (Run on `Vault-1` after Phase 1 Apply)

```bash
export VAULT_ADDR="https://10.59.20.231:8200"
export VAULT_CACERT="/opt/vault/tls/ca.crt"

# 1. Initialize Vault (auto-unseals immediately via GCP KMS; save recovery keys & root token in personal 1Password!)
vault operator init -recovery-shares=5 -recovery-threshold=3

# 2. Log in with the initial root token and verify all 3 Raft peers joined & unsealed
vault login
vault operator raft list-peers

# 3. Enable file audit logging
vault audit enable file file_path=/var/log/vault/audit.log

# 4. Register and enable the 1Password Connect secrets engine
PLUGIN_SHA=$(sha256sum /opt/vault/plugins/vault-plugin-secrets-onepassword | awk '{print $1}')
vault plugin register -sha256="${PLUGIN_SHA}" secret vault-plugin-secrets-onepassword
vault secrets enable -path=onepassword vault-plugin-secrets-onepassword
vault write onepassword/config \
  op_connect_host="http://connect.swage:8080" \
  op_connect_token="<vault-cluster-connect-token>"

# 5. Provision a least-privilege token for daily Raft snapshot backups (copy token to /etc/vault.d/backup-token on all 3 nodes)
vault policy write raft-backup - <<'EOF'
path "sys/storage/raft/snapshot" {
  capabilities = ["read"]
}
EOF
vault token create -policy=raft-backup -orphan -period=720h
```
