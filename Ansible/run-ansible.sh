#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

# Parse arguments
SKIP_SYNC=0
SKIP_DEPS=0
ANSIBLE_ARGS=()

LIMIT_ARG=""
ROLE_ARG=""

INVENTORY="./inventory.ini"
PLAYBOOK="main.yml"

while [[ "$#" -gt 0 ]]; do
    case "$1" in
        --skip-sync)
            SKIP_SYNC=1
            shift
            ;;
        --skip-deps)
            SKIP_DEPS=1
            shift
            ;;
        --playbook|-p)
            [[ "$#" -ge 2 ]] || { echo "❌ Missing argument for $1" >&2; exit 1; }
            PLAYBOOK="$2"
            shift 2
            ;;
        --playbook=*)
            PLAYBOOK="${1#*=}"
            shift
            ;;
        -p=*)
            PLAYBOOK="${1#*=}"
            shift
            ;;
        --inventory|-i)
            [[ "$#" -ge 2 ]] || { echo "❌ Missing argument for $1" >&2; exit 1; }
            INVENTORY="$2"
            shift 2
            ;;
        --inventory=*)
            INVENTORY="${1#*=}"
            shift
            ;;
        -i=*)
            INVENTORY="${1#*=}"
            shift
            ;;
        --limit|-l)
            [[ "$#" -ge 2 ]] || { echo "❌ Missing argument for $1" >&2; exit 1; }
            LIMIT_ARG="$2"
            ANSIBLE_ARGS+=("$1" "$2")
            shift 2
            ;;
        --limit=*)
            LIMIT_ARG="${1#*=}"
            ANSIBLE_ARGS+=("$1")
            shift
            ;;
        -l=*)
            LIMIT_ARG="${1#*=}"
            ANSIBLE_ARGS+=("$1")
            shift
            ;;
        --role|-r)
            [[ "$#" -ge 2 ]] || { echo "❌ Missing argument for $1" >&2; exit 1; }
            ROLE_ARG="$2"
            ANSIBLE_ARGS+=("--tags" "$2")
            shift 2
            ;;
        --role=*)
            ROLE_ARG="${1#*=}"
            ANSIBLE_ARGS+=("--tags" "${1#*=}")
            shift
            ;;
        -r=*)
            ROLE_ARG="${1#*=}"
            ANSIBLE_ARGS+=("--tags" "${1#*=}")
            shift
            ;;
        *)
            ANSIBLE_ARGS+=("$1")
            shift
            ;;
    esac
done

# -----------------------------------------------------------------------------
# Dependency Check & Auto-Installation
# -----------------------------------------------------------------------------

resolve_python_with_yaml() {
    if command -v python3 >/dev/null 2>&1 && python3 -c "import yaml" >/dev/null 2>&1; then
        echo "python3"
        return 0
    elif [ -x /usr/bin/python3 ] && /usr/bin/python3 -c "import yaml" >/dev/null 2>&1; then
        echo "/usr/bin/python3"
        return 0
    fi
    return 1
}

missing_collections() {
    local req_file="$SCRIPT_DIR/requirements.yml"
    [ -f "$req_file" ] || return 1

    local installed
    installed="$(ansible-galaxy collection list 2>/dev/null || true)"

    local col
    while IFS= read -r col; do
        [ -n "$col" ] || continue
        if ! awk -v c="$col" '$1 == c { found=1; exit } END { exit !found }' <<< "$installed"; then
            return 0
        fi
    done < <(awk '/^[[:space:]]*-[[:space:]]*name:/ { print $3 }' "$req_file")

    return 1
}

ensure_dependencies() {
    local needs_install=0
    local missing=()

    if ! command -v op >/dev/null 2>&1; then
        missing+=("1password-cli (op)")
        needs_install=1
    fi
    if ! command -v ansible-playbook >/dev/null 2>&1 \
        || ! command -v ansible-vault >/dev/null 2>&1 \
        || ! command -v ansible-galaxy >/dev/null 2>&1; then
        missing+=("ansible")
        needs_install=1
    fi
    if ! resolve_python_with_yaml >/dev/null 2>&1; then
        missing+=("python-yaml")
        needs_install=1
    fi
    if [ "$needs_install" -eq 0 ] && missing_collections; then
        missing+=("ansible collections (requirements.yml)")
        needs_install=1
    fi

    if [ "$needs_install" -eq 1 ]; then
        echo "📦 Missing dependencies detected: ${missing[*]}"
        echo "🔧 Running install-dependencies.sh..."
        "$SCRIPT_DIR/install-dependencies.sh" --cli-only
    fi

    # Re-verify required binaries/modules after install
    for cmd in op ansible-playbook ansible-vault ansible-galaxy; do
        if ! command -v "$cmd" >/dev/null 2>&1; then
            echo "❌ Required command '$cmd' is still not available in PATH." >&2
            exit 1
        fi
    done

    if ! PYTHON_BIN="$(resolve_python_with_yaml)"; then
        echo "❌ Python 3 with PyYAML ('yaml') is required for sync-vars.py." >&2
        exit 1
    fi
}

# -----------------------------------------------------------------------------
# 1Password Authentication
# -----------------------------------------------------------------------------

ensure_op_auth() {
    # Clear empty OP_SERVICE_ACCOUNT_TOKEN so it doesn't interfere with CLI auth
    if [ -z "${OP_SERVICE_ACCOUNT_TOKEN:-}" ]; then
        unset OP_SERVICE_ACCOUNT_TOKEN
    fi

    # `op whoami` checks actual authentication (works with OP_SERVICE_ACCOUNT_TOKEN,
    # OP_SESSION_*, and 1Password desktop app CLI integration).
    # NOTE: `op account list` only lists local accounts and exits 0 even when signed out!
    local whoami_err=""
    if whoami_err="$(op whoami 2>&1 >/dev/null)"; then
        echo "✅ Already authenticated with 1Password."
        return 0
    fi

    # When OP_SERVICE_ACCOUNT_TOKEN is set, `op signin` is a no-op (exits 0 with no output).
    # Surface the actual `op whoami` error instead of silently falling into a broken sign-in loop.
    if [ -n "${OP_SERVICE_ACCOUNT_TOKEN:-}" ]; then
        echo "❌ OP_SERVICE_ACCOUNT_TOKEN is set, but 1Password authentication failed:" >&2
        [ -n "$whoami_err" ] && echo "   $whoami_err" >&2
        echo "   Re-run 'source ../inject-op-token.sh' with a valid token, or run 'unset OP_SERVICE_ACCOUNT_TOKEN' to use desktop/interactive sign-in." >&2
        exit 1
    fi

    if [ ! -t 0 ]; then
        echo "❌ 1Password CLI is not authenticated and stdin is non-interactive." >&2
        echo "   Run interactively to sign in, or set OP_SERVICE_ACCOUNT_TOKEN." >&2
        exit 1
    fi

    echo "🔒 1Password CLI is not authenticated. Starting sign-in..."

    local accounts_json op_signin_out
    accounts_json="$(op account list --format=json 2>/dev/null || echo '[]')"

    if ! grep -q '"account_uuid"' <<< "$accounts_json"; then
        echo "ℹ️  No 1Password CLI account is configured yet."
        echo "   (Tip: You can also enable 'Integrate with 1Password CLI' in 1Password Desktop > Settings > Developer.)"
        echo "🔑 Starting interactive 1Password account setup & sign-in..."
        if op_signin_out="$(op account add --signin)"; then
            if [ -n "$op_signin_out" ]; then
                eval "$op_signin_out"
            fi
        else
            echo "❌ 1Password account setup/sign-in failed or was cancelled." >&2
            exit 1
        fi
    else
        if op_signin_out="$(op signin)"; then
            if [ -n "$op_signin_out" ]; then
                eval "$op_signin_out"
            fi
        else
            echo "❌ Authentication failed or was cancelled." >&2
            exit 1
        fi
    fi

    if whoami_err="$(op whoami 2>&1 >/dev/null)"; then
        echo "✅ Successfully authenticated with 1Password!"
    else
        echo "❌ 1Password authentication could not be verified." >&2
        [ -n "$whoami_err" ] && echo "   $whoami_err" >&2
        exit 1
    fi
}

# -----------------------------------------------------------------------------
# Main Execution
# -----------------------------------------------------------------------------

if [ -n "$ROLE_ARG" ]; then
    echo "🎯 Limiting execution to role/tag: $ROLE_ARG"
fi

PYTHON_BIN=""
if [ "$SKIP_DEPS" -eq 0 ]; then
    ensure_dependencies
else
    PYTHON_BIN="$(resolve_python_with_yaml || echo "python3")"
fi

ensure_op_auth

if [ "$SKIP_SYNC" -eq 0 ]; then
    if [ -n "$LIMIT_ARG" ]; then
        echo "🔄 Running sync-vars.py with limit: $LIMIT_ARG..."
        "$PYTHON_BIN" ./sync-vars.py -i "$INVENTORY" --limit "$LIMIT_ARG"
    else
        echo "🔄 Running sync-vars.py..."
        "$PYTHON_BIN" ./sync-vars.py -i "$INVENTORY"
    fi
else
    echo "⏭️  Skipping python sync script (--skip-sync provided)..."
fi

# Ensure cleanup always removes the ephemeral RAM static key dir on exit/interrupt
STATIC_KEY_DIR=""
cleanup() {
    if [ -n "${STATIC_KEY_DIR:-}" ] && [ -d "$STATIC_KEY_DIR" ]; then
        echo "🧹 Cleaning up ephemeral RAM static SSH key..."
        rm -rf "$STATIC_KEY_DIR"
    fi
}
trap cleanup EXIT

if ! command -v vault >/dev/null 2>&1; then
    echo "❌ HashiCorp 'vault' CLI is required for Vault SSH certificate authentication." >&2
    exit 1
fi

VAULT_SSH_USER="${ANSIBLE_VAULT_SSH_USER:-swage}"
echo "🔐 Ensuring RAM-only Vault SSH certificate for ${VAULT_SSH_USER}..."
eval "$("$SCRIPT_DIR/scripts/vault/vault-ssh.sh" --ensure-env "$VAULT_SSH_USER")"

if [[ -n "${XDG_RUNTIME_DIR:-}" && -d "$XDG_RUNTIME_DIR" && -w "$XDG_RUNTIME_DIR" ]]; then
    STATIC_KEY_DIR="$(mktemp -d "$XDG_RUNTIME_DIR/ansible-ssh.XXXXXX")"
elif [[ -d /dev/shm && -w /dev/shm ]]; then
    STATIC_KEY_DIR="$(mktemp -d "/dev/shm/ansible-ssh-$(id -u).XXXXXX")"
else
    echo "❌ Neither XDG_RUNTIME_DIR nor /dev/shm is writable; refusing to write SSH key to disk." >&2
    exit 1
fi
chmod 700 "$STATIC_KEY_DIR"
STATIC_KEY_FILE="$STATIC_KEY_DIR/static_key"

echo "🔑 Fetching ephemeral static SSH key into RAM (for pve_hosts & ranger)..."
(
    umask 077
    _key_material="$(op read "op://Home Lab/Github SSH Key/private key?ssh-format=openssh")"
    printf '%s\n' "$_key_material" > "$STATIC_KEY_FILE"
    unset _key_material
)
chmod 600 "$STATIC_KEY_FILE"

echo "🚀 Starting Ansible Playbook..."
ansible-playbook "$PLAYBOOK" \
    -i "$INVENTORY" \
    --vault-password-file ./vault-password.sh \
    --private-key "$VAULT_SSH_KEY" \
    -e "ansible_vault_ssh_cert_file=${VAULT_SSH_CERT}" \
    -e "ansible_static_ssh_key_file=${STATIC_KEY_FILE}" \
    "${ANSIBLE_ARGS[@]}"
