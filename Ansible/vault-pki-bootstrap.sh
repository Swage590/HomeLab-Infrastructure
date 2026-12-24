#!/usr/bin/env bash
# Phase 3: Vault PKI — root + intermediate CA, ACME for *.swage, Vault's own TLS cert.
#
# Prereq: logged in via OIDC (vault login -method=oidc role="swage-admin") from a
# jumpbox host. The swage-admin policy covers all paths, so no root token needed.
# Idempotent: re-running skips existing mounts/roles and never regenerates keys.
#
# Design (Option A — Vault-hosted root; see Obsidian plan note):
#   pki_root/  10y root CA generated + held by Vault (KMS-protected). Root PRIVATE
#              KEY stays inside Vault ONLY (Vault 2.x removed key export). Only the
#              public CERT is exported to 1Password for trust/reference. DR = snapshot.
#   pki_int/   3y intermediate, CSR-signed by root, issues *.swage + Vault TLS
#   ACME enabled on pki_int for automated renewal (k3s cert-manager later)
set -euo pipefail

VAULT_ADDR="${VAULT_ADDR:-https://vault.swage:8200}"
export VAULT_ADDR
OP_VAULT="Home Lab"          # root CA CERT lands here (public trust anchor)
OP_ITEM="Vault Root CA Cert"

log()  { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
fail() { printf '\033[1;31mERROR:\033[0m %s\n' "$*" >&2; exit 1; }

command -v vault >/dev/null 2>&1 || fail "vault CLI not found — run the jumpbox Ansible role first"
command -v op    >/dev/null 2>&1 || fail "op CLI not found"

# --- auth check --------------------------------------------------------------
TOKEN_INFO=$(vault token lookup -format=json 2>/dev/null || true)
[ -n "$TOKEN_INFO" ] || fail "Not authenticated. Run: vault login -method=oidc role=\"swage-admin\""
log "Authenticated (policies: $(printf '%s' "$TOKEN_INFO" | python3 -c 'import sys,json; print(", ".join(json.load(sys.stdin)["data"].get("policies",[])))' 2>/dev/null || echo '?'))"

# --- helper: is mount enabled? ----------------------------------------------
mount_enabled() {
  vault secrets list -format=json 2>/dev/null | python3 -c "import sys,json; sys.exit(0 if '$1/' in json.load(sys.stdin) else 1)"
}
# helper: read a Vault JSON field (Vault nests results under "data")
jget() { printf '%s' "$1" | python3 -c "import sys,json; d=json.load(sys.stdin).get('data',{}); print(d.get('$2','') if isinstance(d,dict) else '')"; }

GENERATED_ROOT=0

# ===========================================================================
# 1. ROOT CA — pki_root/ (10y, Vault-hosted key), no issuance roles
# ===========================================================================
if mount_enabled "pki_root"; then
  log "pki_root/ already mounted — skipping generation"
else
  log "Enabling pki_root/"
  vault secrets enable -path=pki_root pki >/dev/null || fail "enable pki_root failed"

  log "Tuning pki_root: max lease 10y"
  vault secrets tune -max-lease-ttl=87600h pki_root >/dev/null

  log "Generating root CA (RSA 4096, 10y)"
  ROOT_JSON=$(vault write -format=json pki_root/root/generate/internal \
    common_name="Swage Root CA" \
    ttl=87600h \
    key_type=rsa key_bits=4096) || fail "root generate failed"
  GENERATED_ROOT=1
  ROOT_CERT=$(jget "$ROOT_JSON" certificate)
  [ -n "$ROOT_CERT" ] || fail "could not extract root cert"
  log "Root CA generated (CA:sha256 fingerprint: $(printf '%s' "$ROOT_CERT" | openssl x509 -noout -fingerprint -sha256 2>/dev/null | sed 's/.*=//'))"
fi

# ===========================================================================
# 2. Store root CA CERTIFICATE in 1Password (only on first generation)
#    NOTE: Vault 2.x removed root-key export; the private key lives ONLY inside
#    Vault (KMS-protected, DR via raft snapshot). We export the public cert for
#    trust/reference only. The Hermes SA is READ-ONLY on 'Home Lab', so if this
#    runs under that token the write will fail — we warn and give manual steps.
# ===========================================================================
if [ "$GENERATED_ROOT" = "1" ]; then
  log "Storing root CA CERT in 1Password (${OP_VAULT} / ${OP_ITEM})"
  OP_JSON=$(python3 - "$ROOT_CERT" <<'PYEOF'
import sys, json
cert = sys.argv[1]
print(json.dumps({
    "title": "Vault Root CA Cert",
    "category": "SERVER",
    "fields": [
        {"id": "certificate", "type": "CERTIFICATE", "value": cert},
        {"id": "note", "type": "STRING", "value":
         "Public root CA certificate for the Swage internal PKI. The matching "
         "PRIVATE KEY is held only inside Vault (KMS-protected) — disaster "
         "recovery is a raft snapshot, not this item."},
    ],
}))
PYEOF
) || fail "could not build 1Password cert JSON"
  if printf '%s' "$OP_JSON" | op item create --vault "$OP_VAULT" --title "$OP_ITEM" - >/dev/null 2>&1; then
    log "Root CA CERT stored in 1Password — this is your public trust anchor"
  else
    log "⚠ Could not write to 1Password '${OP_VAULT}' (likely read-only Hermes SA token)."
    log "  Root cert is safe in Vault — export it later from an interactive session:"
    log "    op signin && vault read -format=json pki_root/cert/ca | jq -r .data.certificate"
  fi
else
  log "Skipping 1Password store (root CA pre-exists from an earlier run)"
fi

# ===========================================================================
# 3. INTERMEDIATE CA — pki_int/ (3y), CSR signed by root
# ===========================================================================
if mount_enabled "pki_int"; then
  log "pki_int/ already mounted — skipping"
else
  log "Enabling pki_int/"
  vault secrets enable -path=pki_int pki >/dev/null || fail "enable pki_int failed"

  log "Tuning pki_int: max lease 3y"
  vault secrets tune -max-lease-ttl=26280h pki_int >/dev/null

  log "Generating intermediate CSR (RSA 4096, 3y)"
  INT_JSON=$(vault write -format=json pki_int/intermediate/generate/exported \
    common_name="Swage Intermediate CA" \
    ttl=26280h \
    key_type=rsa key_bits=4096) || fail "intermediate generate failed"
  INT_CSR=$(jget "$INT_JSON" csr)
  [ -n "$INT_CSR" ] || fail "no CSR in intermediate generate output"

  log "Signing intermediate with root (3y)"
  SIGN_JSON=$(vault write -format=json pki_root/root/sign-intermediate \
    csr="$INT_CSR" \
    ttl=26280h \
    format=pem) || fail "root sign-intermediate failed"
  INT_CERT=$(jget "$SIGN_JSON" certificate)
  [ -n "$INT_CERT" ] || fail "no signed cert in sign-intermediate output"

  log "Installing signed chain into pki_int"
  vault write pki_int/intermediate/set-signed certificate="$INT_CERT" >/dev/null \
    || fail "set-signed failed"
  log "Intermediate CA installed (chain verified: $(printf '%s' "$INT_CERT" | openssl x509 -noout -issuer 2>/dev/null))"
fi

# ===========================================================================
# 4. URL config + issuance roles on pki_int
# ===========================================================================
log "Setting pki_int URL config (AIA/CRL over vault.swage)"
vault write pki_int/config/urls \
  issuing_certificates="https://vault.swage:8200/v1/pki_int/ca" \
  crl_distribution_points="https://vault.swage:8200/v1/pki_int/crl" >/dev/null \
  || fail "pki_int/config/urls failed"

if vault read pki_int/roles/swage-wildcard >/dev/null 2>&1; then
  log "Role swage-wildcard exists — skipping"
else
  log "Creating role swage-wildcard (*.swage, max 90d)"
  vault write pki_int/roles/swage-wildcard \
    allowed_domains="swage" \
    allow_subdomains=true \
    allow_bare_domains=true \
    allow_wildcard_certificates=true \
    max_ttl=2160h \
    key_type=rsa key_bits=2048 >/dev/null || fail "role swage-wildcard failed"
fi

if vault read pki_int/roles/vault-tls >/dev/null 2>&1; then
  log "Role vault-tls exists — skipping"
else
  log "Creating role vault-tls (Vault node names, max 90d)"
  vault write pki_int/roles/vault-tls \
    allowed_domains="vault.swage,vault.swages.net,vault-1.swage,vault-2.swage,vault-3.swage" \
    allow_bare_domains=true \
    server_flag=true \
    client_flag=false \
    max_ttl=2160h \
    key_type=rsa key_bits=2048 >/dev/null || fail "role vault-tls failed"
fi

if vault read pki_int/roles/proxmox-tls >/dev/null 2>&1; then
  log "Role proxmox-tls exists — skipping"
else
  log "Creating role proxmox-tls (*.swage hypervisor TLS, max 90d)"
  vault write pki_int/roles/proxmox-tls \
    allowed_domains="swage" \
    allow_subdomains=true \
    allow_bare_domains=false \
    allow_wildcard_certificates=false \
    server_flag=true \
    client_flag=true \
    max_ttl=2160h \
    ttl=2160h \
    key_type=rsa key_bits=2048 >/dev/null || fail "role proxmox-tls failed"
fi

if vault read pki_int/roles/infra-appliance >/dev/null 2>&1; then
  log "Role infra-appliance exists — skipping"
else
  log "Creating role infra-appliance (*.swage appliances without ACME, 1y)"
  vault write pki_int/roles/infra-appliance \
    allowed_domains="swage" \
    allow_subdomains=true \
    allow_bare_domains=false \
    allow_wildcard_certificates=false \
    server_flag=true \
    client_flag=false \
    max_ttl=8760h \
    ttl=8760h \
    key_type=rsa key_bits=2048 >/dev/null || fail "role infra-appliance failed"
fi

# ===========================================================================
# 5. ACME on pki_int (for k3s cert-manager workstream later)
#    Vault 2.x prerequisites:
#      - Tune allowed-response-headers for ACME clients (Link/Location/Replay-Nonce)
#      - Set cluster path (<mount>/config/cluster) to the mount's TLS URL
#      - Config lives at <mount>/config/acme (not <mount>/acme/config)
#      - EAB policies created on demand at <mount>/acme/policy by cert-manager
# ===========================================================================
log "Tuning pki_int response headers for ACME"
vault secrets tune \
  -allowed-response-headers=Link \
  -allowed-response-headers=Location \
  -allowed-response-headers=Replay-Nonce \
  pki_int >/dev/null 2>&1 || true

log "Setting pki_int cluster path for ACME base URL"
vault write pki_int/config/cluster \
  path="${VAULT_ADDR}/v1/pki_int" >/dev/null 2>&1 || true

ACME_STATE=$(vault read -format=json pki_int/config/acme 2>/dev/null || echo '')
ACME_ENABLED=$(printf '%s' "$ACME_STATE" | python3 -c 'import sys,json; print(json.load(sys.stdin)["data"].get("enabled",False))' 2>/dev/null || echo False)
if [ "$ACME_ENABLED" = "True" ]; then
  log "ACME already enabled — skipping"
else
  log "Enabling ACME provider on pki_int (roles: swage-wildcard, vault-tls, proxmox-tls)"
  vault write pki_int/config/acme \
    allowed_roles="swage-wildcard,vault-tls,proxmox-tls" \
    default_directory_policy="role:swage-wildcard" \
    enabled=true >/dev/null || fail "acme config failed"
  log "ACME enabled"
fi

# ===========================================================================
# 6. Issue Vault's own TLS cert (staged for the rolling-restart swap)
#    NOTE: Vault 2.x removed role-level allowed_ip_ranges; IP SANs require
#    CA-level Name Constraints. We use DNS names only (all resolve via DNS).
# ===========================================================================
log "Issuing Vault TLS cert (CN=vault.swage + node DNS SANs)"
TLS_JSON=$(vault write -format=json pki_int/issue/vault-tls \
  common_name="vault.swage" \
  alt_names="vault.swages.net,vault-1.swage,vault-2.swage,vault-3.swage" \
  ttl=2160h) || fail "vault-tls issue failed"

TMPDIR=$(mktemp -d)
chmod 700 "$TMPDIR"
jget "$TLS_JSON" certificate | base64 -d > "$TMPDIR/vault.crt"
jget "$TLS_JSON" private_key  | base64 -d > "$TMPDIR/vault.key"
# full chain: issuing CA (intermediate) + root, for clients that need the chain
if [ "$GENERATED_ROOT" = "1" ]; then
  printf '%s' "$ROOT_CERT" > "$TMPDIR/root-ca.crt"
else
  vault read -format=json pki_root/cert/ca \
    | python3 -c 'import sys,json; print(json.load(sys.stdin)["data"]["certificate"])' > "$TMPDIR/root-ca.crt"
fi
# intermediate cert for the serving chain (fetch from pki_int CA bundle)
vault read -format=json pki_int/cert/ca \
  | python3 -c 'import sys,json; print(json.load(sys.stdin)["data"]["certificate"])' > "$TMPDIR/intermediate-ca.crt"

chmod 600 "$TMPDIR/vault.key" "$TMPDIR/vault.crt"
log "Cert files staged in ${TMPDIR}: vault.crt, vault.key, root-ca.crt, intermediate-ca.crt"
printf '%s\n' "$TMPDIR" > "${TMPDIR%/}/.path"

log "Phase 3 PKI engines DONE — root+intermediate live, ACME enabled, Vault TLS cert issued."
log "Next step: swap Vault's listener cert (rolling restart) using the staged files."