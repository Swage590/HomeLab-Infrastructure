#!/usr/bin/env bash
# Interactive workstation helper to initialize a TPM2-backed virtual smartcard
# (Windows Hello-style hardware PIN) in /etc/tpm2_pkcs11 and generate a PKINIT
# CSR for FreeIPA `scLogin` signing (Phase 6C).
#
# The private key is generated inside /dev/tpmrm0 and NEVER leaves the TPM chip.
# Your PIN is read interactively (no echo) and never logged or saved to disk.
#
# Usage:
#   sudo freeipa-tpm2-enroll init [username]     # init TPM2 token + RSA-2048 key + CSR
#   sudo freeipa-tpm2-enroll import <cert.pem>   # import signed FreeIPA cert into token
set -euo pipefail

STORE="${TPM2_PKCS11_STORE:-/etc/tpm2_pkcs11}"
export TPM2_PKCS11_STORE="$STORE"
export TPM2_PKCS11_BACKEND="esysdb"

REALM="ID.SWAGES.NET"
MODULE="/usr/lib/pkcs11/libtpm2_pkcs11.so"
CMD="${1:-}"
USER_NAME="${2:-swage}"
TOKEN_LABEL="${USER_NAME}-tpm2"
KEY_LABEL="${USER_NAME}-pkinit"
CSR_OUT="/tmp/${USER_NAME}-pkinit.csr"

if [[ "$(id -u)" -ne 0 ]]; then
  echo "Run as root (e.g. sudo freeipa-tpm2-enroll init ${USER_NAME})" >&2
  exit 1
fi

fix_perms() {
  chown -R root:tss "$STORE"
  chmod 2770 "$STORE"
  find "$STORE" -type f -exec chmod 0660 {} +
}

case "$CMD" in
  init)
    if [[ ! -c /dev/tpmrm0 ]]; then
      echo "ERROR: /dev/tpmrm0 not found." >&2
      exit 1
    fi

    # Prompt interactively for local TPM PIN (never echoed, never saved)
    read -r -s -p "Enter your new local TPM PIN for ${USER_NAME} (min 6 chars): " PIN1
    echo
    if [[ "${#PIN1}" -lt 6 ]]; then
      echo "ERROR: PIN must be at least 6 characters." >&2
      exit 1
    fi
    read -r -s -p "Confirm local TPM PIN: " PIN2
    echo
    if [[ "$PIN1" != "$PIN2" ]]; then
      echo "ERROR: PINs do not match." >&2
      exit 1
    fi
    unset PIN2

    # Generate random SO PIN (never needed day-to-day; re-init if ever reset)
    SOPIN="$(openssl rand -hex 16)"

    mkdir -p "$STORE"
    PRIMARY_ID="$(tpm2_ptool listprimaries --path="$STORE" 2>/dev/null | awk '/^[[:space:]]*id:[[:space:]]*[0-9]+/{print $2; exit}' || true)"
    if [[ -z "$PRIMARY_ID" ]]; then
      # Clear any empty/uninitialized sqlite stub created by an earlier pkcs11-tool probe
      if [[ -f "${STORE}/tpm2_pkcs11.sqlite3" ]] && ! tpm2_ptool listtokens --path="$STORE" >/dev/null 2>&1; then
        rm -f "${STORE}/tpm2_pkcs11.sqlite3"
      fi
      echo "Initializing TPM2 PKCS#11 store primary object at ${STORE}..."
      PRIMARY_ID="$(tpm2_ptool init --path="$STORE" | awk '/^[[:space:]]*id:[[:space:]]*[0-9]+/{print $2; exit}')"
    fi
    if [[ -z "$PRIMARY_ID" ]]; then
      echo "ERROR: Failed to resolve or create TPM2 primary object ID." >&2
      exit 1
    fi

    if ! pkcs11-tool --module "$MODULE" --list-token-slots 2>/dev/null | grep -q "token label.*: ${TOKEN_LABEL}"; then
      echo "Creating TPM2 token '${TOKEN_LABEL}' (pid=${PRIMARY_ID})..."
      tpm2_ptool addtoken --path="$STORE" --pid="$PRIMARY_ID" --label="$TOKEN_LABEL" --sopin="$SOPIN" --userpin="$PIN1"
    else
      echo "Token '${TOKEN_LABEL}' already exists in ${STORE}."
    fi
    unset SOPIN

    if ! pkcs11-tool --module "$MODULE" --token-label "$TOKEN_LABEL" --list-objects --type pubkey 2>/dev/null | grep -q "label:.*${KEY_LABEL}"; then
      echo "Generating RSA-2048 keypair '${KEY_LABEL}' inside hardware TPM2..."
      tpm2_ptool addkey --path="$STORE" --algorithm=rsa2048 --label="$TOKEN_LABEL" --key-label="$KEY_LABEL" --userpin="$PIN1"
    else
      echo "Key '${KEY_LABEL}' already exists in token '${TOKEN_LABEL}'."
    fi

    fix_perms

    # Build OpenSSL config with explicit pkcs11-provider pointing directly at
    # libtpm2_pkcs11.so (avoids p11-kit-proxy/gnome-keyring hangs) and RAM-only
    # PIN file (never exposes PIN in ps argv).
    CNF="$(mktemp /tmp/pkinit-csr.XXXXXX.cnf)"
    PIN_FILE="$(mktemp /dev/shm/tpm2-pin.XXXXXX)"
    chmod 0600 "$PIN_FILE"
    trap 'rm -f "$CNF" "$PIN_FILE"' EXIT
    printf '%s' "$PIN1" > "$PIN_FILE"
    unset PIN1

    cat > "$CNF" <<EOF
openssl_conf = openssl_init

[openssl_init]
providers = provider_sect

[provider_sect]
default = default_sect
pkcs11 = pkcs11_sect

[default_sect]
activate = 1

[pkcs11_sect]
module = /usr/lib/ossl-modules/pkcs11.so
pkcs11-module-path = ${MODULE}
pkcs11-module-token-pin = file:${PIN_FILE}
activate = 1

[req]
distinguished_name = req_dn
req_extensions = v3_req
prompt = no

[req_dn]
CN = ${USER_NAME}

[v3_req]
basicConstraints = CA:FALSE
keyUsage = critical, digitalSignature, nonRepudiation, keyEncipherment
extendedKeyUsage = clientAuth, 1.3.6.1.5.2.3.4
subjectAltName = otherName:1.3.6.1.5.2.2;SEQUENCE:princ_name

[princ_name]
realm = EXP:0, GeneralString:${REALM}
principal_name = EXP:1, SEQUENCE:principal_seq

[principal_seq]
name_type = EXP:0, INTEGER:1
name_string = EXP:1, SEQUENCE:principals

[principals]
princ1 = GeneralString:${USER_NAME}
EOF

    KEY_URI="pkcs11:token=${TOKEN_LABEL};object=${KEY_LABEL};type=private"
    echo "Generating PKINIT CSR at ${CSR_OUT} (signing inside TPM2)..."
    OPENSSL_CONF="$CNF" \
      openssl req -new -provider pkcs11 -provider default \
        -key "$KEY_URI" \
        -config "$CNF" \
        -out "$CSR_OUT"
    rm -f "$PIN_FILE"
    unset KEY_URI
    chmod 0644 "$CSR_OUT"
    fix_perms
    echo "✅ CSR ready at ${CSR_OUT}"
    openssl req -in "$CSR_OUT" -noout -subject -text | grep -A 3 'Subject Alternative Name' || true
    ;;

  import)
    CERT_IN="${2:-}"
    if [[ -z "$CERT_IN" || ! -f "$CERT_IN" ]]; then
      echo "Usage: sudo freeipa-tpm2-enroll import <cert.pem> [username]" >&2
      exit 1
    fi
    USER_NAME="${3:-swage}"
    TOKEN_LABEL="${USER_NAME}-tpm2"
    KEY_LABEL="${USER_NAME}-pkinit"

    KEY_ID="$(pkcs11-tool --module "$MODULE" --token-label "$TOKEN_LABEL" --list-objects --type pubkey \
      | awk -v lbl="$KEY_LABEL" '
          $0 ~ "label:[[:space:]]*" lbl "$" { found=1 }
          found && /ID:/ { print $2; exit }
        ')"
    if [[ -z "$KEY_ID" ]]; then
      echo "ERROR: Could not find key ID for '${KEY_LABEL}' in token '${TOKEN_LABEL}'." >&2
      exit 1
    fi
    echo "Importing signed certificate into token '${TOKEN_LABEL}' (key-id=${KEY_ID})..."
    tpm2_ptool addcert --path="$STORE" --label="$TOKEN_LABEL" --key-id="$KEY_ID" "$CERT_IN"
    fix_perms
    echo "✅ Certificate imported! Current token objects:"
    pkcs11-tool --module "$MODULE" --token-label "$TOKEN_LABEL" --list-objects --type cert
    ;;

  *)
    echo "Usage:" >&2
    echo "  sudo freeipa-tpm2-enroll init [username]" >&2
    echo "  sudo freeipa-tpm2-enroll import <cert.pem> [username]" >&2
    exit 1
    ;;
esac
