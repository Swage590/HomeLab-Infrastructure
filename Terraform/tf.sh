#!/usr/bin/env bash
# Terraform wrapper: supplies the Proxmox SSH private key from 1Password to the
# bpg/proxmox provider via PROXMOX_VE_SSH_PRIVATE_KEY (in-memory only; nothing
# written to disk, no ssh-agent daemon required).
#
# Usage: ./tf.sh <terraform args...>   (run from the Terraform/ directory)
# Requires: op CLI + OP_SERVICE_ACCOUNT_TOKEN (scoped Hermes service account)
set -euo pipefail

if [ -z "${OP_SERVICE_ACCOUNT_TOKEN:-}" ]; then
    # Extract only the OP token (avoid exporting the whole .env to terraform)
    export OP_SERVICE_ACCOUNT_TOKEN="$(grep '^OP_SERVICE_ACCOUNT_TOKEN=' "$HOME/.hermes/.env" | head -1 | cut -d= -f2-)"
fi

export PROXMOX_VE_SSH_PRIVATE_KEY="$(op read 'op://Ansible/Terraform Proxmox SSH/id_ed25519')"
exec terraform "$@"
