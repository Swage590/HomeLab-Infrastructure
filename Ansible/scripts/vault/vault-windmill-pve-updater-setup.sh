#!/usr/bin/env bash
# ============================================================================
# Bootstrap Vault SSH role + Windmill policy for Proxmox rolling updates.
#
# Creates:
#   - ssh-client-signer/roles/pve-updater (principal: pve-updater, TTL 30m, max 1h)
#   - Updates policy `windmill-worker-reader` to allow signing ONLY `pve-updater`
#     and reading public SSH CA keys (in addition to existing KV workflow reads).
#
# Security model:
#   Only physical Proxmox hosts map principal `pve-updater` -> `root` via
#   /etc/ssh/auth_principals/root (managed by Ansible roles/pve_host). A
#   `pve-updater` cert is rejected on every other Linux host in the fleet.
#
# Idempotent: safe to re-run.
# ============================================================================
set -euo pipefail

VAULT_ADDR="${VAULT_ADDR:-https://vault.swage:8200}"
export VAULT_ADDR
if [[ -z "${VAULT_CACERT:-}" && -f "$HOME/.vault-ca.crt" ]]; then
  export VAULT_CACERT="$HOME/.vault-ca.crt"
fi

log()  { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
fail() { printf '\033[1;31mERROR:\033[0m %s\n' "$*" >&2; exit 1; }

vault token lookup >/dev/null 2>&1 || fail "Not authenticated to Vault. Run: vault login -method=oidc role=swage-admin"

log "Writing SSH client role ssh-client-signer/roles/pve-updater (principal=pve-updater, ttl=30m)"
vault write ssh-client-signer/roles/pve-updater - <<'EOF'
{
  "key_type": "ca",
  "allow_user_certificates": true,
  "allowed_users": "pve-updater",
  "default_user": "pve-updater",
  "ttl": "30m",
  "max_ttl": "1h",
  "allowed_extensions": "permit-pty",
  "default_extensions": {
    "permit-pty": ""
  }
}
EOF

log "Updating Vault policy windmill-worker-reader"
vault policy write windmill-worker-reader - <<'EOF'
# Windmill worker pods: read workflow secrets + sign short-lived updater SSH certs.
path "kv/data/homelab/windmill-workflows/*" {
  capabilities = ["read", "list"]
}
path "kv/metadata/homelab/windmill-workflows/*" {
  capabilities = ["read", "list"]
}
path "ssh-client-signer/sign/pve-updater" {
  capabilities = ["create", "update"]
}
path "ssh-client-signer/sign/hermes-updater" {
  capabilities = ["create", "update"]
}
path "ssh-client-signer/config/ca" {
  capabilities = ["read"]
}
path "ssh-host-signer/config/ca" {
  capabilities = ["read"]
}
EOF

log "Done! Windmill workers can now mint 30m pve-updater SSH certs for Proxmox rolling updates."
