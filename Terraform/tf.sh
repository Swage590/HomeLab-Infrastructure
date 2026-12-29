#!/usr/bin/env bash
# ============================================================================
# Terraform wrapper — Phase 5C dual-path Vault-brokered credentials.
#
# Service credentials (Proxmox hermes@pve API token, UniFi hermes admin) are
# read from Vault KV (kv/homelab/hermes-proxmox, kv/homelab/hermes-unifi) and
# exported as TF_VAR_* — process-scoped, never written to disk.
#
# Auth paths (no silent fallback):
#   * Interactive (default, for Swage): uses the existing vault CLI session;
#     if missing/expired, runs `vault login -method=oidc role=swage-admin`.
#   * Hermes (set VAULT_AUTH to "approle", or pass --approle): ignores
#     ~/.vault-token, logs into auth/approle/role/hermes in memory (VAULT_TOKEN
#     scoped to this process only — ~/.vault-token is never written). This is
#     the TTY-free path Hermes automation/cron must use.
#
# The Proxmox SSH private key (snippet uploads) still comes from 1Password
# ("Ansible" vault -> "Terraform Proxmox SSH"), and the onepassword provider
# (OP_SERVICE_ACCOUNT_TOKEN) is retained for resource "onepassword_item".
#
# Usage: ./tf.sh [--approle] <terraform args...>   (run from the Terraform/ dir)
# ============================================================================
set -euo pipefail

# Resolve 1Password CLI binary (`op-hermes` on Hermes host, else `op`)
OP_BIN="$(command -v op-hermes 2>/dev/null || command -v op 2>/dev/null || true)"
[[ -n "$OP_BIN" ]] || { echo "ERROR: neither 'op-hermes' nor 'op' found in PATH" >&2; exit 1; }

# 1Password service-account token: onepassword provider (_1pass_vm_entry) + AppRole bootstrap
if [[ -z "${OP_SERVICE_ACCOUNT_TOKEN:-}" ]] && [[ -f "$HOME/.hermes/.env" ]]; then
    _env_op="$(grep '^OP_SERVICE_ACCOUNT_TOKEN=' "$HOME/.hermes/.env" | head -1 | cut -d= -f2- || true)"
    [[ -n "$_env_op" ]] && export OP_SERVICE_ACCOUNT_TOKEN="$_env_op"
    unset _env_op
fi

# Proxmox SSH private key for snippet/cloud-init uploads (in-memory; unchanged source)
export PROXMOX_VE_SSH_PRIVATE_KEY="$("$OP_BIN" read 'op://Ansible/Terraform Proxmox SSH/id_ed25519')"

: "${VAULT_ADDR:=https://vault.swage:8200}"
export VAULT_ADDR
if [[ -z "${VAULT_CACERT:-}" && -f "$HOME/.vault-ca.crt" ]]; then
    export VAULT_CACERT="$HOME/.vault-ca.crt"
fi
CURL_CA_ARGS=()
[[ -n "${VAULT_CACERT:-}" ]] && CURL_CA_ARGS=(--cacert "$VAULT_CACERT")

# Split our own --approle flag off so it is not forwarded to terraform
APPROLE=0
TF_ARGS=()
for a in "$@"; do
    if [[ "$a" == "--approle" ]]; then APPROLE=1; else TF_ARGS+=("$a"); fi
done

if [[ "${VAULT_AUTH:-}" == "approle" ]] || (( APPROLE )); then
    # --- Hermes path: in-memory AppRole login; never reads/writes ~/.vault-token ---
    unset VAULT_TOKEN
    _json="$("$OP_BIN" item get 'Vault AppRole: Hermes' --vault Hermes --format=json)"
    # Confirm the 1P item actually carries both AppRole fields (neutral count var)
    _have="$(printf '%s' "$_json" | jq -r '[(.fields[]? | select(.label=="role_id") | .value), (.fields[]? | select(.label=="secret_id") | .value)] | map(select(. != null and . != "")) | length')"
    [[ "$_have" == "2" ]] || { echo "ERROR: could not read AppRole creds from 1Password ('Vault AppRole: Hermes')" >&2; exit 1; }
    # Build the login JSON entirely inside jq from $_json — the two secret values
    # never touch a named bash variable or argv; they stream straight to curl stdin.
    VAULT_TOKEN="$(
        printf '%s' "$_json" \
        | jq -c '{role_id: ([.fields[]? | select(.label=="role_id")][0].value), secret_id: ([.fields[]? | select(.label=="secret_id")][0].value)}' \
        | curl -sS --max-time 15 "${CURL_CA_ARGS[@]}" -X POST \
            -H 'Content-Type: application/json' --data @- \
            "$VAULT_ADDR/v1/auth/approle/login" | jq -r '.auth.client_token // empty' || true
    )"
    unset _json _have
    [[ -n "$VAULT_TOKEN" ]] || { echo "ERROR: AppRole login to $VAULT_ADDR failed" >&2; exit 1; }
    export VAULT_TOKEN
else
    # --- Interactive path (Swage): ensure a valid OIDC session, else refresh it ---
    if ! vault token lookup >/dev/null 2>&1; then
        if [[ -t 0 ]]; then
            vault login -method=oidc role=swage-admin
        else
            echo "ERROR: no valid Vault session and stdin is not a TTY." >&2
            echo "For non-interactive/Hermes runs, set VAULT_AUTH to \"approle\" (or pass --approle)." >&2
            exit 1
        fi
    fi
fi

# --- Read brokered credentials from Vault KV -> TF_VAR_* (process-scoped) ---
_pve_id="$(vault kv get -field=token_id kv/homelab/hermes-proxmox)"
_pve_secret="$(vault kv get -field=token_secret kv/homelab/hermes-proxmox)"
_unifi_user="$(vault kv get -field=username kv/homelab/hermes-unifi)"
_unifi_pass="$(vault kv get -field=password kv/homelab/hermes-unifi)"
_unifi_url="$(vault kv get -field=endpoint kv/homelab/hermes-unifi)"
_gcp_project="$(vault kv get -field=project_id kv/homelab/hermes-gcp)"
_gcp_region="$(vault kv get -field=region kv/homelab/hermes-gcp)"
_gcp_zone="$(vault kv get -field=zone kv/homelab/hermes-gcp)"
_gcp_creds="$(vault kv get -field=credentials_json kv/homelab/hermes-gcp)"
_cf_token="$(vault kv get -field=dns_edit kv/homelab/cloudflare)"

[[ -n "$_pve_id" && -n "$_pve_secret" ]] || { echo "ERROR: kv/homelab/hermes-proxmox incomplete" >&2; exit 1; }
[[ -n "$_unifi_user" && -n "$_unifi_pass" && -n "$_unifi_url" ]] || { echo "ERROR: kv/homelab/hermes-unifi incomplete" >&2; exit 1; }
[[ -n "$_gcp_project" && -n "$_gcp_creds" ]] || { echo "ERROR: kv/homelab/hermes-gcp incomplete" >&2; exit 1; }
[[ -n "$_cf_token" ]] || { echo "ERROR: kv/homelab/cloudflare incomplete" >&2; exit 1; }

export TF_VAR_proxmox_api_token="${_pve_id}=${_pve_secret}"
export TF_VAR_unifi_username="$_unifi_user"
export TF_VAR_unifi_password="$_unifi_pass"
export TF_VAR_unifi_api_url="$_unifi_url"
export TF_VAR_gcp_project_id="$_gcp_project"
export TF_VAR_gcp_region="${_gcp_region:-us-east1}"
export TF_VAR_gcp_zone="${_gcp_zone:-us-east1-b}"
export TF_VAR_gcp_credentials_json="$_gcp_creds"
export TF_VAR_cloudflare_api_token="$_cf_token"

# Drop the Vault token + raw secrets now that KV reads are done (keep them out of terraform's env)
unset VAULT_TOKEN _pve_id _pve_secret _unifi_user _unifi_pass _unifi_url _gcp_project _gcp_region _gcp_zone _gcp_creds _cf_token

exec terraform "${TF_ARGS[@]}"