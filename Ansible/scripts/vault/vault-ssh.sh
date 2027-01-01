#!/usr/bin/env bash
# ============================================================================
# vault-ssh — issue a short-lived Vault user cert and connect via SSH.
# Usage: vault-ssh user@host [ssh-args...]
#        vault-ssh swage@op-connect
#        vault-ssh --ensure-cert hermes   (print cert path only; no connect)
#        vault-ssh --ensure-env swage     (print VAULT_SSH_KEY/CERT exports)
#
# Auth paths (no silent fallback):
#   * Interactive (default, for Swage): ZERO live credentials on local disk.
#     Stores an ephemeral Ed25519 keypair, 12h Vault SSH cert, and short-lived
#     Authentik OIDC Vault token strictly in RAM ($XDG_RUNTIME_DIR/vault-ssh or
#     /dev/shm, tmpfs 0700). Never writes ~/.vault-token or persistent SSH keys.
#   * Hermes (VAULT_AUTH=approle): ignores ~/.vault-token, logs into
#     auth/approle/role/hermes in memory (VAULT_TOKEN scoped to this process
#     only — ~/.vault-token is NEVER written) and signs ~/.ssh/id_ed25519.pub.
# ============================================================================
set -euo pipefail

MODE="connect"
case "${1:-}" in
  --ensure-cert) MODE="ensure-cert"; shift ;;
  --ensure-env)  MODE="ensure-env";  shift ;;
esac

TARGET="${1:?usage: vault-ssh [--ensure-cert|--ensure-env] user[@host] [ssh-args...]}"; shift || true
USER="${TARGET%%@*}"

: "${VAULT_ADDR:=https://vault.swage:8200}"
: "${VAULT_SSH_TTL:=12h}"
export VAULT_ADDR

# Respect explicit VAULT_CACERT, else use ~/.vault-ca.crt if present; otherwise
# rely on the OS system CA trust store (managed by Ansible roles/certificates).
if [[ -n "${VAULT_CACERT:-}" ]]; then
  export VAULT_CACERT
elif [[ -f "$HOME/.vault-ca.crt" ]]; then
  export VAULT_CACERT="$HOME/.vault-ca.crt"
fi

cert_is_fresh() {
  local cert_file="$1"
  [[ -f "$cert_file" ]] || return 1
  local exp now exp_epoch
  exp="$(ssh-keygen -L -f "$cert_file" 2>/dev/null | awk '/Valid:/ {print $5}')"
  [[ -n "$exp" ]] || return 1
  now="$(date +%s)"
  exp_epoch="$(date -d "$exp" +%s 2>/dev/null || echo 0)"
  (( exp_epoch - now > 1800 ))
}

if [[ "${VAULT_AUTH:-}" == "approle" ]]; then
  # --- Hermes headless path: persistent key + AppRole in-memory login --------
  PUB="$(ls "$HOME"/.ssh/id_ed25519.pub 2>/dev/null || ls "$HOME"/.ssh/id_*.pub 2>/dev/null | head -1)"
  [[ -n "$PUB" ]] || { echo "no ssh public key found in ~/.ssh" >&2; exit 1; }
  KEY="${PUB%.pub}"

  CERT_DIR="$HOME/.ssh/vault-certs"
  mkdir -p "$CERT_DIR"
  CERT_FILE="$CERT_DIR/$USER-$(basename "$KEY").pub"

  if ! cert_is_fresh "$CERT_FILE"; then
    unset VAULT_TOKEN
    _json="$(op-hermes item get 'Vault AppRole: Hermes' --vault Hermes --format=json)"
    _have="$(printf '%s' "$_json" | jq -r '[(.fields[]? | select(.label=="role_id") | .value), (.fields[]? | select(.label=="secret_id") | .value)] | map(select(. != null and . != "")) | length')"
    [[ "$_have" == "2" ]] || { echo "ERROR: could not read AppRole creds from 1Password ('Vault AppRole: Hermes')" >&2; exit 1; }
    _curl_ca=()
    [[ -n "${VAULT_CACERT:-}" ]] && _curl_ca=(--cacert "$VAULT_CACERT")
    VAULT_TOKEN="$(
        printf '%s' "$_json" \
        | jq -c '{role_id: ([.fields[]? | select(.label=="role_id")][0].value), secret_id: ([.fields[]? | select(.label=="secret_id")][0].value)}' \
        | curl -sS --max-time 15 "${_curl_ca[@]}" -X POST \
            -H 'Content-Type: application/json' --data @- \
            "$VAULT_ADDR/v1/auth/approle/login" | jq -r '.auth.client_token // empty' || true
    )"
    unset _json _have _curl_ca
    [[ -n "$VAULT_TOKEN" ]] || { echo "ERROR: AppRole login to $VAULT_ADDR failed" >&2; exit 1; }
    export VAULT_TOKEN
    CERT="$(vault write -field=signed_key -f ssh-client-signer/sign/user \
      valid_principals="$USER" public_key="$(cat "$PUB")" ttl="$VAULT_SSH_TTL")"
    unset VAULT_TOKEN
    umask 077
    printf '%s\n' "$CERT" > "$CERT_FILE"
  fi
  SSH_EXTRA_ARGS=()
else
  # --- Interactive path (Swage): RAM-only ephemeral keypair + OIDC token -----
  if [[ -n "${XDG_RUNTIME_DIR:-}" && -d "$XDG_RUNTIME_DIR" && -w "$XDG_RUNTIME_DIR" ]]; then
    RUNTIME_DIR="$XDG_RUNTIME_DIR/vault-ssh"
  elif [[ -d /dev/shm && -w /dev/shm ]]; then
    RUNTIME_DIR="/dev/shm/vault-ssh-$(id -u)"
  else
    echo "ERROR: neither XDG_RUNTIME_DIR nor /dev/shm is writable; refusing to write ephemeral key to disk" >&2
    exit 1
  fi

  umask 077
  mkdir -p "$RUNTIME_DIR"
  chmod 700 "$RUNTIME_DIR"

  KEY="$RUNTIME_DIR/${USER}-ephemeral-ed25519"
  PUB="${KEY}.pub"
  CERT_FILE="${KEY}-cert.pub"
  TOKEN_FILE="$RUNTIME_DIR/vault-token"

  if [[ ! -f "$KEY" || ! -f "$PUB" ]] || ! cert_is_fresh "$CERT_FILE"; then
    # Resolve a valid Vault token strictly in memory / tmpfs (never ~/.vault-token)
    _have_token=0
    if [[ -n "${VAULT_TOKEN:-}" ]] && vault token lookup >/dev/null 2>&1; then
      _have_token=1
    elif [[ -f "$TOKEN_FILE" ]]; then
      VAULT_TOKEN="$(tr -d '[:space:]' < "$TOKEN_FILE")"
      export VAULT_TOKEN
      if [[ -n "$VAULT_TOKEN" ]] && vault token lookup >/dev/null 2>&1; then
        _have_token=1
      else
        unset VAULT_TOKEN
        rm -f "$TOKEN_FILE"
      fi
    fi

    if (( ! _have_token )); then
      echo "🔐 Authenticating with Vault via Authentik OIDC (RAM-only token)..." >&2
      VAULT_TOKEN="$(vault login -method=oidc -token-only | tail -n1 | tr -d '[:space:]')"
      [[ -n "$VAULT_TOKEN" ]] || { echo "ERROR: Vault OIDC login failed" >&2; exit 1; }
      export VAULT_TOKEN
      printf '%s\n' "$VAULT_TOKEN" > "$TOKEN_FILE"
      chmod 600 "$TOKEN_FILE"
    fi

    rm -f "$KEY" "$PUB" "$CERT_FILE"
    ssh-keygen -t ed25519 -N "" -C "vault-ephemeral-${USER}" -f "$KEY" -q
    chmod 600 "$KEY" "$PUB"

    if ! CERT="$(vault write -field=signed_key -f ssh-client-signer/sign/user \
        valid_principals="$USER" public_key="$(cat "$PUB")" ttl="$VAULT_SSH_TTL")"; then
      rm -f "$KEY" "$PUB" "$CERT_FILE"
      unset VAULT_TOKEN
      exit 1
    fi
    unset VAULT_TOKEN
    printf '%s\n' "$CERT" > "$CERT_FILE"
    chmod 600 "$CERT_FILE"
  fi
  SSH_EXTRA_ARGS=(-o IdentityAgent=none -o IdentitiesOnly=yes)
fi

case "$MODE" in
  ensure-cert)
    echo "$CERT_FILE"
    exit 0
    ;;
  ensure-env)
    printf 'VAULT_SSH_KEY=%q\nVAULT_SSH_CERT=%q\n' "$KEY" "$CERT_FILE"
    exit 0
    ;;
esac

exec ssh "${SSH_EXTRA_ARGS[@]}" -o CertificateFile="$CERT_FILE" -i "$KEY" "$TARGET" "$@"
