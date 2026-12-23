#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REQUIREMENTS_FILE="$SCRIPT_DIR/requirements.yml"

CLI_ONLY=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --cli-only)
      CLI_ONLY=1
      shift
      ;;
    -h|--help)
      echo "Usage: $0 [--cli-only]"
      echo "  --cli-only  Install CLI/Ansible dependencies and collections only (skip 1Password desktop GUI & SSH agent config)"
      exit 0
      ;;
    *)
      echo "[-] Unknown argument: $1" >&2
      exit 1
      ;;
  esac
done

# Determine target non-root user and home directory
TARGET_USER="${SUDO_USER:-${USER:-$(id -un)}}"
USER_HOME="$(getent passwd "$TARGET_USER" | cut -d: -f6)"
if [ -z "$USER_HOME" ]; then
  USER_HOME="${HOME:-/root}"
fi

log() {
  echo -e "\033[1;32m[+] $1\033[0m"
}

warn() {
  echo -e "\033[1;33m[!] $1\033[0m" >&2
}

run_sudo() {
  if [ "${EUID:-$(id -u)}" -eq 0 ]; then
    "$@"
  else
    sudo "$@"
  fi
}

run_as_user() {
  if [ "${EUID:-$(id -u)}" -eq 0 ] && [ "$TARGET_USER" != "root" ]; then
    sudo -u "$TARGET_USER" "$@"
  else
    "$@"
  fi
}

has_ansible() {
  command -v ansible-playbook >/dev/null 2>&1 \
    && command -v ansible-vault >/dev/null 2>&1 \
    && command -v ansible-galaxy >/dev/null 2>&1
}

has_pyyaml() {
  (command -v python3 >/dev/null 2>&1 && python3 -c "import yaml" >/dev/null 2>&1) \
    || ([ -x /usr/bin/python3 ] && /usr/bin/python3 -c "import yaml" >/dev/null 2>&1)
}

has_gui_session() {
  [ -n "${DISPLAY:-}" ] || [ -n "${WAYLAND_DISPLAY:-}" ]
}

# 1. Distro Detection
if [ -f /etc/os-release ]; then
  # shellcheck source=/dev/null
  . /etc/os-release
  DISTRO_ID="${ID:-}"
  DISTRO_LIKE="${ID_LIKE:-}"
else
  echo "[-] Cannot identify distribution via /etc/os-release" >&2
  exit 1
fi

# 2. Package Installation
if [[ "$DISTRO_ID" == "ubuntu" || "$DISTRO_ID" == "debian" || "$DISTRO_LIKE" =~ (ubuntu|debian) ]]; then
  NEED_OP=0
  NEED_ANSIBLE=0
  NEED_PYYAML=0
  NEED_DESKTOP=0

  command -v op >/dev/null 2>&1 || NEED_OP=1
  has_ansible || NEED_ANSIBLE=1
  has_pyyaml || NEED_PYYAML=1
  if [ "$CLI_ONLY" -eq 0 ] && has_gui_session; then
    if ! command -v 1password >/dev/null 2>&1 && ! dpkg -s 1password >/dev/null 2>&1; then
      NEED_DESKTOP=1
    fi
  fi

  if [ "$NEED_OP" -eq 1 ] || [ "$NEED_ANSIBLE" -eq 1 ] || [ "$NEED_PYYAML" -eq 1 ] || [ "$NEED_DESKTOP" -eq 1 ]; then
    log "Configuring missing dependencies on Debian/Ubuntu..."

    export DEBIAN_FRONTEND=noninteractive

    # Ensure basic prerequisites are present only when needed
    PREREQS=()
    for pkg in curl gpg ca-certificates; do
      if ! dpkg -s "$pkg" >/dev/null 2>&1; then
        PREREQS+=("$pkg")
      fi
    done

    APT_UPDATED=0
    if [ ${#PREREQS[@]} -gt 0 ]; then
      log "Installing prerequisites: ${PREREQS[*]}..."
      run_sudo apt-get update -y
      APT_UPDATED=1
      run_sudo DEBIAN_FRONTEND=noninteractive apt-get install -y "${PREREQS[@]}"
    fi

    NEEDS_APT_UPDATE=0

    # Configure 1Password APT Repository if op or desktop app is needed
    if [ "$NEED_OP" -eq 1 ] || [ "$NEED_DESKTOP" -eq 1 ]; then
      if [ ! -f /usr/share/keyrings/1password-archive-keyring.gpg ]; then
        log "Adding 1Password GPG key..."
        curl -sS https://downloads.1password.com/linux/keys/1password.asc \
          | run_sudo gpg --dearmor --output /usr/share/keyrings/1password-archive-keyring.gpg
      fi

      APT_1P_FILE="/etc/apt/sources.list.d/1password.list"
      if [ ! -f "$APT_1P_FILE" ]; then
        ARCH="$(dpkg --print-architecture)"
        log "Adding 1Password APT repository ($ARCH)..."
        echo "deb [arch=${ARCH} signed-by=/usr/share/keyrings/1password-archive-keyring.gpg] https://downloads.1password.com/linux/debian/${ARCH} stable main" \
          | run_sudo tee "$APT_1P_FILE" > /dev/null
        NEEDS_APT_UPDATE=1
      fi
    fi

    # Optionally configure Ansible PPA on Ubuntu if Ansible is missing
    if [ "$NEED_ANSIBLE" -eq 1 ] && [[ "$DISTRO_ID" == "ubuntu" ]]; then
      if ! compgen -G "/etc/apt/sources.list.d/*ansible*.sources" >/dev/null && \
         ! compgen -G "/etc/apt/sources.list.d/*ansible*.list" >/dev/null; then
        if command -v add-apt-repository >/dev/null 2>&1; then
          log "Adding Ansible PPA..."
          if run_sudo add-apt-repository --yes --update ppa:ansible/ansible; then
            APT_UPDATED=1
          else
            warn "Could not add ppa:ansible/ansible; falling back to distribution Ansible package."
          fi
        fi
      fi
    fi

    if [ "$NEEDS_APT_UPDATE" -eq 1 ] || [ "$APT_UPDATED" -eq 0 ]; then
      run_sudo apt-get update -y
    fi

    TARGET_PACKAGES=()
    [ "$NEED_OP" -eq 1 ] && TARGET_PACKAGES+=(1password-cli)
    [ "$NEED_DESKTOP" -eq 1 ] && TARGET_PACKAGES+=(1password)
    [ "$NEED_ANSIBLE" -eq 1 ] && TARGET_PACKAGES+=(ansible)
    [ "$NEED_PYYAML" -eq 1 ] && TARGET_PACKAGES+=(python3-yaml)

    if [ ${#TARGET_PACKAGES[@]} -gt 0 ]; then
      log "Installing packages: ${TARGET_PACKAGES[*]}..."
      run_sudo DEBIAN_FRONTEND=noninteractive apt-get install -y "${TARGET_PACKAGES[@]}"
    fi
  else
    log "All required Debian/Ubuntu packages are already installed."
  fi

elif [[ "$DISTRO_ID" == "arch" || "$DISTRO_ID" == "omarchy" || "$DISTRO_LIKE" =~ arch ]]; then
  log "Checking packages on Arch/Omarchy Linux..."

  pacman_install() {
    # Prefer -S without -y to avoid Arch partial upgrades; refresh db only if needed
    if ! run_sudo pacman -S --needed --noconfirm "$@"; then
      run_sudo pacman -Sy --needed --noconfirm "$@"
    fi
  }

  # 1. Ensure core official repo packages are present
  PACMAN_NEEDED=()
  has_ansible || PACMAN_NEEDED+=(ansible)
  has_pyyaml || PACMAN_NEEDED+=(python-yaml)
  command -v git >/dev/null 2>&1 || PACMAN_NEEDED+=(git)
  command -v curl >/dev/null 2>&1 || PACMAN_NEEDED+=(curl)

  if [ ${#PACMAN_NEEDED[@]} -gt 0 ]; then
    log "Installing Arch packages: ${PACMAN_NEEDED[*]}..."
    pacman_install "${PACMAN_NEEDED[@]}"
  else
    log "Core Arch packages (ansible, python-yaml, git, curl) are already installed."
  fi

  # Helper to import 1Password GPG signing key only when building from AUR
  ensure_1password_gpg_key() {
    if ! command -v gpg >/dev/null 2>&1; then
      pacman_install gnupg
    fi
    if ! run_as_user gpg --list-keys 3FEF9748469ADBE15DA7CA80AC2D62742012EA22 >/dev/null 2>&1; then
      log "Importing 1Password GPG signing key..."
      curl -sS https://downloads.1password.com/linux/keys/1password.asc \
        | run_as_user gpg --import
    fi
  }

  # Helper to install a package from pacman repos (e.g. Omarchy repo), AUR helper, or makepkg
  install_arch_or_aur_pkg() {
    local pkg="$1"

    # Prefer configured pacman repos (Omarchy distributes 1password-cli & 1password-beta via pacman)
    if pacman -Si "$pkg" >/dev/null 2>&1; then
      log "Installing $pkg from configured pacman repository..."
      pacman_install "$pkg"
      return 0
    fi

    ensure_1password_gpg_key

    if command -v yay >/dev/null 2>&1; then
      log "Installing $pkg via yay..."
      run_as_user yay -S --needed --noconfirm "$pkg"
      return 0
    fi

    if command -v paru >/dev/null 2>&1; then
      log "Installing $pkg via paru..."
      run_as_user paru -S --needed --noconfirm "$pkg"
      return 0
    fi

    if ! pacman -Qg base-devel >/dev/null 2>&1; then
      log "Installing base-devel for AUR build..."
      pacman_install base-devel
    fi

    log "Cloning and building $pkg from AUR..."
    local build_dir
    build_dir="$(run_as_user mktemp -d "/tmp/${pkg}-build.XXXXXX")"
    (
      trap 'rm -rf "$build_dir"' EXIT
      run_as_user git clone "https://aur.archlinux.org/${pkg}.git" "$build_dir"
      cd "$build_dir"
      run_as_user makepkg -si --noconfirm
    )
  }

  # 2. Ensure 1Password CLI (op) is installed
  if command -v op >/dev/null 2>&1; then
    log "1Password CLI (op) is already installed."
  else
    install_arch_or_aur_pkg "1password-cli"
  fi

  # 3. Optionally ensure 1Password Desktop app is installed (never conflict with 1password-beta on Omarchy)
  if [ "$CLI_ONLY" -eq 0 ] && has_gui_session; then
    if command -v 1password >/dev/null 2>&1 \
      || pacman -Qi 1password >/dev/null 2>&1 \
      || pacman -Qi 1password-beta >/dev/null 2>&1; then
      log "1Password desktop app is already installed."
    else
      if pacman -Si 1password-beta >/dev/null 2>&1; then
        install_arch_or_aur_pkg "1password-beta"
      else
        install_arch_or_aur_pkg "1password"
      fi
    fi
  fi

else
  echo "[-] Unsupported distribution: $DISTRO_ID" >&2
  exit 1
fi

# 3. Ensure Ansible Collections from requirements.yml are installed
if [ ! -f "$REQUIREMENTS_FILE" ]; then
  echo "[-] Ansible requirements file not found: $REQUIREMENTS_FILE" >&2
  exit 1
fi

mapfile -t REQUIRED_COLLECTIONS < <(awk '/^[[:space:]]*-[[:space:]]*name:/ { print $3 }' "$REQUIREMENTS_FILE")
INSTALLED_COLLECTIONS="$(run_as_user ansible-galaxy collection list 2>/dev/null || true)"

MISSING_COLLECTIONS=()
for col in "${REQUIRED_COLLECTIONS[@]}"; do
  if ! awk -v c="$col" '$1 == c { found=1; exit } END { exit !found }' <<< "$INSTALLED_COLLECTIONS"; then
    MISSING_COLLECTIONS+=("$col")
  fi
done

if [ ${#MISSING_COLLECTIONS[@]} -eq 0 ]; then
  log "All required Ansible collections are already installed."
else
  log "Installing missing Ansible collections (${MISSING_COLLECTIONS[*]}) from requirements.yml..."
  run_as_user ansible-galaxy collection install -r "$REQUIREMENTS_FILE"
fi

# 4. Desktop 1Password SSH Agent & ~/.ssh/config Integration (skipped in --cli-only mode)
if [ "$CLI_ONLY" -eq 0 ]; then
  AGENT_DIR="$USER_HOME/.config/1Password/ssh"
  AGENT_FILE="$AGENT_DIR/agent.toml"

  mkdir -p "$AGENT_DIR"
  if [ "${EUID:-$(id -u)}" -eq 0 ]; then
    chown "$TARGET_USER":"$TARGET_USER" "$AGENT_DIR"
  fi

  if [ ! -f "$AGENT_FILE" ] || ! grep -q 'vault = "Home Lab"' "$AGENT_FILE"; then
    log "Ensuring Home Lab vault is configured in $AGENT_FILE..."
    if [ -s "$AGENT_FILE" ]; then
      printf '\n' >> "$AGENT_FILE"
    fi
    cat <<'EOF' >> "$AGENT_FILE"
[[ssh-keys]]
vault = "Home Lab"
EOF
  else
    log "$AGENT_FILE already includes Home Lab vault."
  fi

  if [ "${EUID:-$(id -u)}" -eq 0 ]; then
    chown "$TARGET_USER":"$TARGET_USER" "$AGENT_FILE"
  fi
  chmod 600 "$AGENT_FILE"

  SSH_DIR="$USER_HOME/.ssh"
  SSH_CONFIG="$SSH_DIR/config"
  mkdir -p "$SSH_DIR"
  if [ "${EUID:-$(id -u)}" -eq 0 ]; then
    chown "$TARGET_USER":"$TARGET_USER" "$SSH_DIR"
  fi
  chmod 700 "$SSH_DIR"
  touch "$SSH_CONFIG"

  AGENT_SOCK='~/.1password/agent.sock'
  if ! grep -q "IdentityAgent $AGENT_SOCK" "$SSH_CONFIG"; then
    log "Adding IdentityAgent directive to $SSH_CONFIG..."
    cat <<'EOF' >> "$SSH_CONFIG"

Host *
    IdentityAgent ~/.1password/agent.sock
EOF
  fi

  if [ "${EUID:-$(id -u)}" -eq 0 ]; then
    chown "$TARGET_USER":"$TARGET_USER" "$SSH_CONFIG"
  fi
  chmod 600 "$SSH_CONFIG"

  log "Setup complete! Open 1Password and ensure 'Use the SSH agent' is enabled under Settings > Developer."
else
  log "CLI/Ansible dependencies verified!"
fi
