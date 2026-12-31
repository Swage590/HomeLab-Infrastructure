#!/usr/bin/env bash
# Phase 2 Vault bootstrap: swage-admin policy + Authentik OIDC auth method.
#
# Run from a jumpbox host (hermes / greed / lust) provisioned by the Ansible
# `jumpbox` role, which installs the vault CLI and trusts the cluster's
# bootstrap CA. Idempotent: safe to re-run.
#
# The Vault root token is prompted for once, kept only in this shell's
# environment, and never written to disk. 1Password client credentials are
# read from the Hermes vault (service-account token or an interactive signin).
set -euo pipefail

VAULT_ADDR="${VAULT_ADDR:-https://10.59.20.230:8200}"
export VAULT_ADDR
OIDC_ISSUER="https://auth.swages.net/application/o/vault/"
OP_VAULT="Hermes"
OP_ITEM="Vault OIDC Client"

log()  { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
fail() { printf '\033[1;31mERROR:\033[0m %s\n' "$*" >&2; exit 1; }

command -v vault >/dev/null 2>&1 || fail "vault CLI not found — run the jumpbox Ansible role first"
command -v op    >/dev/null 2>&1 || fail "1Password CLI (op) not found — run the jumpbox Ansible role first"

# Non-interactive 1Password access when the Hermes service-account token is available
if [[ -z "${OP_SERVICE_ACCOUNT_TOKEN:-}" && -f "$HOME/.hermes/.env" ]]; then
  set -a; source "$HOME/.hermes/.env"; set +a
fi

op_field() {
  # NOTE: with --format json, op returns a FLAT object for one field filter and a
  # BARE ARRAY for multiple — never wrapped in {"fields": ...}. Handle all shapes.
  local out
  if ! out="$(op item get "$OP_ITEM" --vault "$OP_VAULT" --fields "label=$1" --reveal --format json 2>&1)"; then
    printf 'op failed: %s\n' "$out" >&2
    return 1
  fi
  printf '%s' "$out" | python3 -c '
import json, sys
d = json.load(sys.stdin)
if isinstance(d, list):
    d = next((f for f in d if f.get("id") == sys.argv[1]), None)
if not isinstance(d, dict) or "value" not in d:
    sys.exit("field '"'"'$1'"'"' not found on item")
print(d["value"], end="")' "$1"
}

log "Reading OIDC client credentials from $OP_VAULT/$OP_ITEM"
CID="$(op_field client_id)"    || fail "could not read client_id — run 'op signin' or load the Hermes env"
CSEC="$(op_field client_secret)" || fail "could not read client_secret"

log "Checking Vault at $VAULT_ADDR"
if ! vault status >/dev/null 2>&1; then
  vault status || true
  fail "Vault not usable — check TLS trust (bootstrap CA) and network"
fi

read -rsp "Vault root token (hidden, kept only in this shell): " ROOT_TOKEN; echo
[[ -n "$ROOT_TOKEN" ]] || fail "empty token"
export VAULT_TOKEN="$ROOT_TOKEN"
trap 'unset VAULT_TOKEN ROOT_TOKEN CID CSEC' EXIT

vault token lookup >/dev/null 2>&1 || fail "root token rejected by Vault"

log "Writing policy swage-admin"
vault policy write swage-admin - <<'EOF'
path "*" {
  capabilities = ["sudo", "read", "list", "create", "update", "delete", "patch"]
}
EOF

if vault auth list 2>/dev/null | awk '{print $1}' | grep -qx 'oidc/'; then
  log "OIDC auth method already enabled"
else
  log "Enabling OIDC auth method"
  vault auth enable oidc || fail "'vault auth enable oidc' failed"
fi

log "Configuring OIDC auth method (issuer: $OIDC_ISSUER)"
vault write auth/oidc/config \
  oidc_discovery_url="$OIDC_ISSUER" \
  bound_issuer="$OIDC_ISSUER" \
  oidc_client_id="$CID" \
  oidc_client_secret="$CSEC" \
  default_role="swage-admin" \
  || fail "auth/oidc/config write failed"

log "Writing role swage-admin (delete+create — Vault role writes MERGE fields, so a stale groups_claim would persist)"
# Delete first so any fields from an older revision (e.g. groups_claim) are gone;
# a plain `vault write` would keep them. Missing role on first run is fine.
vault delete auth/oidc/role/swage-admin >/dev/null 2>&1 || true
vault write auth/oidc/role/swage-admin \
  user_claim="preferred_username" \
  oidc_scopes="profile,email" \
  bound_audiences="$CID" \
  allowed_redirect_uris="https://vault.swage:8200/ui/vault/auth/oidc/oidc/callback,https://vault.swages.net/ui/vault/auth/oidc/oidc/callback,http://localhost:8250/oidc/callback" \
  token_policies="swage-admin" \
  || fail "auth/oidc/role/swage-admin write failed"
# NOTE: groups_claim intentionally unset — Authentik's profile/groups claims are
# scope-gated (UserInfoView.get_claims filters by granted scopes) and Vault's
# login request did not carry the profile scope (observed: no preferred_username
# in the ID token), so those claims never reach it; Vault hard-fails on a missing
# configured claim. Re-add once a custom openid-scope mapping emits groups.

log "Bootstrap complete. Next steps:"
cat <<'NEXT'
  1. Browser UI login: https://vault.swage:8200/ui/  -> choose OIDC, log in as 'swage'
  2. CLI login:        export VAULT_ADDR=https://vault.swage:8200
                       vault login -method=oidc
                       (headless host: it prints an auth URL — open it in any
                       browser, then paste the localhost:8250 redirect URL back)
  3. Verify identity:  vault token lookup
  4. Once OIDC login works from your account, revoke the root token
     (Access -> Tokens -> revoke, or 'vault token revoke' with the root
     accessor). Recovery keys stay in your personal 1Password vault.

  Note: only subjects bound in the role can obtain tokens; 'akadmin' and any
  other Authentik user will be rejected by bound_subjects=swage.
NEXT