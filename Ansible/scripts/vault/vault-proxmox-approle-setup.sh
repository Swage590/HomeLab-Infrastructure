#!/usr/bin/env bash
# ============================================================================
# Bootstrap Vault policy + AppRoles for the 4 Proxmox VE physical hypervisors
# (knight, warrior, paladin, barbarian).
#
# Policy `proxmox-host-agent` grants each Proxmox Vault Agent:
#   - AppRole login + self token renewal
#   - SSH host cert signing (ssh-host-signer/sign/host)
#   - PVE TLS cert issuance (pki_int/issue/proxmox-tls, 90d *.swage)
#
# Idempotent: safe to re-run.
# ============================================================================
set -euo pipefail

VAULT_ADDR="${VAULT_ADDR:-https://vault.swage:8200}"
export VAULT_ADDR
if [[ -z "${VAULT_CACERT:-}" && -f "$HOME/.vault-ca.crt" ]]; then
  export VAULT_CACERT="$HOME/.vault-ca.crt"
fi

PVE_NODES=("knight" "warrior" "paladin" "barbarian")
POLICY_NAME="proxmox-host-agent"

log()  { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
fail() { printf '\033[1;31mERROR:\033[0m %s\n' "$*" >&2; exit 1; }

vault token lookup >/dev/null 2>&1 || fail "Not authenticated to Vault. Run: vault login -method=oidc role=swage-admin"

log "Writing Vault policy ${POLICY_NAME}"
vault policy write "${POLICY_NAME}" - <<'EOF'
# Vault Agent on Proxmox VE hypervisors:
# AppRole login, SSH host cert signing, PVE TLS cert issuance, token self-renewal.
path "auth/approle/login" {
  capabilities = ["create"]
}
path "auth/token/renew-self" {
  capabilities = ["update"]
}
path "ssh-host-signer/sign/host" {
  capabilities = ["create", "update"]
}
path "ssh-host-signer/config/ca" {
  capabilities = ["read"]
}
path "ssh-client-signer/config/ca" {
  capabilities = ["read"]
}
path "pki_int/issue/proxmox-tls" {
  capabilities = ["create", "update"]
}
EOF

for node in "${PVE_NODES[@]}"; do
  log "Ensuring AppRole auth/approle/role/${node} (policy: ${POLICY_NAME})"
  vault write "auth/approle/role/${node}" \
    token_policies="${POLICY_NAME}" \
    token_ttl="24h" \
    token_max_ttl="72h" \
    secret_id_ttl="0s" \
    secret_id_num_uses=0 >/dev/null
done

log "Proxmox Vault policy & AppRoles ready for: ${PVE_NODES[*]}"
