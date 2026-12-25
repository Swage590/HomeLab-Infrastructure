#!/usr/bin/env bash
# Phase 2 closer: register + mount the 1Password Connect secrets engine at
# onepassword/, configured against the Connect server on op-connect.
#
# Runs under your OIDC admin session (swage-admin policy) — NO root token
# needed. Prereqs:
#   - jumpbox host with vault CLI (PR #3 role) and 1Password CLI auth
#   - logged in:  vault login -method=oidc role="swage-admin"
#     (headless: ssh -L 8250:localhost:8250 <host> first, open the printed
#      URL in any browser, the localhost redirect tunnels back to the CLI)
set -euo pipefail

VAULT_ADDR="${VAULT_ADDR:-https://10.59.20.230:8200}"; export VAULT_ADDR
VAULT_FIRST_NODE="${VAULT_FIRST_NODE:-vault-1}"
PLUGIN_NAME="vault-plugin-secrets-onepassword"
PLUGIN_VERSION="1.1.2"
MOUNT_PATH="onepassword"
CONNECT_HOST="http://connect.swage:8080"
OP_TOKEN_ITEM="Homelab Access Token: vault-cluster"
OP_VAULT="Hermes"
SMOKE_VAULT="Hermes"

log()  { printf '==> %s\n' "$*"; }
fail() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

# --- auth check: must be an OIDC admin session, not root ---------------
if ! vault token lookup >/dev/null 2>&1; then
  fail "Not logged in. Run first: vault login -method=oidc role=\"swage-admin\""
fi
POLICIES=$(vault token lookup -format=json | python3 -c 'import sys,json; print(", ".join(json.load(sys.stdin)["data"].get("policies", [])))')
log "Authenticated (policies: ${POLICIES})"

# --- read the Connect access token from 1Password (never echoed) -------
CRED=$(op item get "$OP_TOKEN_ITEM" --vault "$OP_VAULT" \
  --fields label=credential --reveal --format json | python3 -c '
import sys, json
d = json.load(sys.stdin)
fields = d if isinstance(d, list) else d.get("fields", [d])
print(fields[0].get("value", ""))
')
[ -n "$CRED" ] || fail "Could not read 'credential' from 1Password item '${OP_TOKEN_ITEM}' (vault '${OP_VAULT}')"
log "Read Connect access token from 1Password (${#CRED} chars)"

# --- plugin sha256 + catalog name from the binary on the first Vault node --
# Vault's catalog looks up <plugin_dir>/<registered name>, so the name we
# register must match a file that exists. Prefer the canonical unversioned
# name (created by the vault role); fall back to the versioned upstream
# filename until the role re-apply lands it.
PLUGIN_FILE=$(ssh -o ConnectTimeout=8 "$VAULT_FIRST_NODE" "bash -s" <<'EOS'
if [ -e /opt/vault/plugins/vault-plugin-secrets-onepassword ]; then
  echo vault-plugin-secrets-onepassword
else
  echo vault-plugin-secrets-onepassword_v1.1.2
fi
EOS
) || fail "Could not reach ${VAULT_FIRST_NODE} to inspect plugin directory"
SHA=$(ssh -o ConnectTimeout=8 "$VAULT_FIRST_NODE" \
  "sha256sum /opt/vault/plugins/${PLUGIN_FILE} | awk '{print \$1}'") \
  || fail "Could not compute plugin sha256 on ${VAULT_FIRST_NODE}"
log "Plugin binary: ${PLUGIN_FILE} (sha256 ${SHA:0:12}...)"

# --- register (idempotent) --------------------------------------------------
if vault plugin info "$PLUGIN_FILE" >/dev/null 2>&1; then
  log "Plugin '${PLUGIN_FILE}' already registered — skipping"
else
  vault plugin register -sha256="$SHA" secret "$PLUGIN_FILE" >/dev/null \
    || fail "vault plugin register failed"
  log "Registered plugin '${PLUGIN_FILE}' (v${PLUGIN_VERSION})"
fi

# --- mount (idempotent) --------------------------------------------------
if vault secrets list -format=json | python3 -c "import sys,json; sys.exit(0 if '${MOUNT_PATH}/' in json.load(sys.stdin) else 1)"; then
  log "Secrets engine already mounted at '${MOUNT_PATH}/' — skipping"
else
  vault secrets enable -path="$MOUNT_PATH" "$PLUGIN_FILE" >/dev/null \
    || fail "vault secrets enable failed"
  log "Enabled secrets engine at '${MOUNT_PATH}/'"
fi

# --- configure: token via stdin JSON so it never appears in argv/history
printf '{"op_connect_host":"%s","op_connect_token":"%s"}' \
  "$CONNECT_HOST" "$CRED" \
  | vault write "$MOUNT_PATH/config" - >/dev/null \
  || fail "writing ${MOUNT_PATH}/config failed"
log "Configured '${MOUNT_PATH}/' -> ${CONNECT_HOST}"

# --- smoke test: list item names in a real vault (names only, no values)
if vault list "$MOUNT_PATH/vault/$SMOKE_VAULT" >/dev/null 2>&1; then
  log "Smoke test OK — listed items in 1Password vault '${SMOKE_VAULT}' through Vault"
else
  log "WARNING: smoke test (vault list) failed — check Connect reachability from Vault nodes (UFW whitelist) and token scope"
fi

log "Done. Phase 2's last mount is live."
log "Remaining: revoke the root token (UI -> Access -> Tokens), then Phase 3."