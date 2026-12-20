#!/usr/bin/env bash
# ============================================================================
# vault-ssh — issue a short-lived Vault user cert and connect via SSH.
# Usage: vault-ssh user@host [command...]
#        vault-ssh swage@prince
#
# Requires: authenticated vault CLI (OIDC session) + VAULT_ADDR/VAULT_CACERT.
# The signed cert is cached per-user in ~/.ssh/vault-certs/ and reused until
# it expires (12h TTL, re-issued automatically when stale).
# ============================================================================
set -euo pipefail

TARGET="${1:?usage: vault-ssh user@host [command...]}"; shift || true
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
  CERT="$(vault write -field=signed_key -f ssh-client-signer/sign/user \
    valid_principals="$USER" public_key="$(cat "$PUB")" ttl=12h)"
  umask 077
  printf '%s\n' "$CERT" > "$CERT_FILE"
fi

exec ssh -o CertificateFile="$CERT_FILE" -i "$KEY" "$TARGET" "$@"