#!/usr/bin/env bash
# ============================================================================
# vault-ssh — issue a short-lived Vault user cert and connect via SSH.
# Usage: vault-ssh user@host [command...]
#        vault-ssh swage@op-connect
#        vault-ssh --ensure-cert hermes        (issue/refresh cert only, no connect)
#
# Auth paths (no silent fallback):
#   * Interactive (default, for Swage): uses the existing vault CLI OIDC
#     session (~/.vault-token). If it is missing the vault CLI will error.
#   * Hermes (set VAULT_AUTH to "approle"): ignores ~/.vault-token, logs into
#     auth/approle/role/hermes in memory (VAULT_TOKEN scoped to this process
#     only — ~/.vault-token is NEVER written). This is the TTY-free path Hermes
#     automation/cron/ansible must use.
#
# The signed cert is cached per-user in ~/.ssh/vault-certs/ and reused until
# it expires (12h TTL, re-issued automatically when stale).
# ============================================================================
set -euo pipefail

# Optional leading mode flag: --ensure-cert <user> issues/refreshes the cert and
# exits without connecting (used by the homelab-ansible cutover wrapper).
ENSURE_CERT=0
if [[ "${1:-}" == "--ensure-cert" ]]; then ENSURE_CERT=1; shift; fi

TARGET="${1:?usage: vault-ssh [--ensure-cert] user@host [command...]}"; shift || true
USER="${TARGET%%@*}"

: "${VAULT_ADDR:=https://vault.swage:8200}"
: "${VAULT_CACERT:=$HOME/.vault-ca.crt}"
export VAULT_ADDR VAULT_CACERT

# Default identity key (first ed25519, else first available)
PUB="$(ls "$HOME"/.ssh/id_ed25519.pub 2>/dev/null || ls "$HOME"/.ssh/id_*.pub 2>/dev/null | head -1)"
[[ -n "$PUB" ]] || { echo "no ssh public key found in ~/.ssh" >&2; exit 1; }
KEY="${PUB%.pub}"

CERT_DIR="$HOME/.ssh/vault-certs"
mkdir -p "$CERT_DIR"
CERT_FILE="$CERT_DIR/$USER-$(basename "$KEY").pub"

# Re-issue if missing or expiring within 30 minutes
NEEDS_ISSUE=1
if [[ -f "$CERT_FILE" ]]; then
  EXP="$(ssh-keygen -L -f "$CERT_FILE" 2>/dev/null | awk '/Valid:/ {print $5}')"
  if [[ -n "$EXP" ]]; then
    NOW="$(date +%s)"
    EXP_EPOCH="$(date -d "$EXP" +%s 2>/dev/null || echo 0)"
    (( EXP_EPOCH - NOW > 1800 )) && NEEDS_ISSUE=0
  fi
fi

if (( NEEDS_ISSUE )); then
  if [[ "${VAULT_AUTH:-}" == "approle" ]]; then
    # --- Hermes path: in-memory AppRole login; never reads/writes ~/.vault-token ---
    unset VAULT_TOKEN
    _json="$(op-hermes item get 'Vault AppRole: Hermes' --vault Hermes --format=json)"
    # Confirm the 1P item actually carries both AppRole fields (neutral count var)
    _have="$(printf '%s' "$_json" | jq -r '[(.fields[]? | select(.label=="role_id") | .value), (.fields[]? | select(.label=="secret_id") | .value)] | map(select(. != null and . != "")) | length')"
    [[ "$_have" == "2" ]] || { echo "ERROR: could not read AppRole creds from 1Password ('Vault AppRole: Hermes')" >&2; exit 1; }
    # Build the login JSON entirely inside jq from $_json — the two secret values
    # never touch a named bash variable or argv; they stream straight to curl stdin.
    VAULT_TOKEN="$(
        printf '%s' "$_json" \
        | jq -c '{role_id: ([.fields[]? | select(.label=="role_id")][0].value), secret_id: ([.fields[]? | select(.label=="secret_id")][0].value)}' \
        | curl -sS --max-time 15 --cacert "$VAULT_CACERT" -X POST \
            -H 'Content-Type: application/json' --data @- \
            "$VAULT_ADDR/v1/auth/approle/login" | jq -r '.auth.client_token // empty' || true
    )"
    unset _json _have
    [[ -n "$VAULT_TOKEN" ]] || { echo "ERROR: AppRole login to $VAULT_ADDR failed" >&2; exit 1; }
    export VAULT_TOKEN
    CERT="$(vault write -field=signed_key -f ssh-client-signer/sign/user \
      valid_principals="$USER" public_key="$(cat "$PUB")" ttl=12h)"
    unset VAULT_TOKEN
  else
    # --- Interactive path (Swage): existing OIDC session via vault CLI ---
    CERT="$(vault write -field=signed_key -f ssh-client-signer/sign/user \
      valid_principals="$USER" public_key="$(cat "$PUB")" ttl=12h)"
  fi
  umask 077
  printf '%s\n' "$CERT" > "$CERT_FILE"
fi

if (( ENSURE_CERT )); then
  echo "$CERT_FILE"
  exit 0
fi

exec ssh -o CertificateFile="$CERT_FILE" -i "$KEY" "$TARGET" "$@"