#!/usr/bin/env bash
# ============================================================================
# Issue a 1-year TLS certificate from Vault PKI (`infra-appliance` role) for
# the Ubiquiti Cloud Gateway Max (`router.swage` + `unifi.swage`).
#
# Output files (0700 dir, 0600 key):
#   <out_dir>/router.swage.fullchain.pem  (leaf + Swage Intermediate CA)
#   <out_dir>/router.swage.key            (unencrypted RSA 2048 private key)
#
# Upload via UniFi OS Web UI:
#   Control Plane -> Console Settings -> SSL Certificate
#
# Usage:
#   ./scripts/vault/vault-issue-router-cert.sh
#   ./scripts/vault/vault-issue-router-cert.sh --out-dir ~/Downloads/router-cert --ttl 8760h
# ============================================================================
set -euo pipefail

VAULT_ADDR="${VAULT_ADDR:-https://vault.swage:8200}"
export VAULT_ADDR
if [[ -z "${VAULT_CACERT:-}" && -f "$HOME/.vault-ca.crt" ]]; then
  export VAULT_CACERT="$HOME/.vault-ca.crt"
fi

OUT_DIR="${HOME}/.cache/swage-certs/router"
COMMON_NAME="router.swage"
ALT_NAMES="unifi.swage"
TTL="8760h"
ROLE="infra-appliance"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --out-dir) OUT_DIR="$2"; shift 2 ;;
    --cn)      COMMON_NAME="$2"; shift 2 ;;
    --alt)     ALT_NAMES="$2"; shift 2 ;;
    --ttl)     TTL="$2"; shift 2 ;;
    --role)    ROLE="$2"; shift 2 ;;
    -h|--help)
      sed -n '2,18p' "$0"
      exit 0
      ;;
    *) echo "Unknown arg: $1" >&2; exit 1 ;;
  esac
done

log()  { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
fail() { printf '\033[1;31mERROR:\033[0m %s\n' "$*" >&2; exit 1; }

command -v vault   >/dev/null 2>&1 || fail "vault CLI not found"
command -v jq      >/dev/null 2>&1 || fail "jq not found"
command -v openssl >/dev/null 2>&1 || fail "openssl not found"

if ! vault token lookup >/dev/null 2>&1; then
  fail "Not authenticated to Vault. Run: vault login -method=oidc role=swage-admin"
fi

mkdir -p "$OUT_DIR"
chmod 700 "$OUT_DIR"

log "Issuing cert from pki_int/issue/${ROLE} (CN=${COMMON_NAME}, SANs=${ALT_NAMES}, TTL=${TTL})"
RESP="$(vault write -format=json "pki_int/issue/${ROLE}" \
  common_name="${COMMON_NAME}" \
  alt_names="${ALT_NAMES}" \
  ttl="${TTL}")" || fail "Vault PKI issuance failed"

FULLCHAIN="${OUT_DIR}/${COMMON_NAME}.fullchain.pem"
KEYFILE="${OUT_DIR}/${COMMON_NAME}.key"

umask 077
printf '%s\n%s\n' \
  "$(printf '%s' "$RESP" | jq -r '.data.certificate')" \
  "$(printf '%s' "$RESP" | jq -r '.data.issuing_ca')" \
  > "$FULLCHAIN"
printf '%s\n' "$(printf '%s' "$RESP" | jq -r '.data.private_key')" > "$KEYFILE"
chmod 644 "$FULLCHAIN"
chmod 600 "$KEYFILE"

log "Verifying certificate/key pair"
CERT_PUB="$(openssl x509 -in "$FULLCHAIN" -pubkey -noout)"
KEY_PUB="$(openssl pkey -in "$KEYFILE" -pubout)"
[[ "$CERT_PUB" == "$KEY_PUB" ]] || fail "Certificate and private key public keys do not match!"

log "Certificate details:"
openssl x509 -in "$FULLCHAIN" -noout -subject -issuer -dates -ext subjectAltName

cat <<EOF

Files written:
  Certificate (fullchain): ${FULLCHAIN}
  Private Key:             ${KEYFILE}

Next step (UniFi OS 4.1+ — Cloud Gateway Max):
  1. Open https://router.swage -> Control Plane -> Console Settings -> SSL Certificate
  2. Upload ${FULLCHAIN} as the SSL Certificate and ${KEYFILE} as the Private Key.
  3. After verifying https://router.swage is green, you can set allow_insecure = false
     in Terraform/providers.tf (once unifi_api_url uses https://router.swage or https://unifi.swage).
EOF
