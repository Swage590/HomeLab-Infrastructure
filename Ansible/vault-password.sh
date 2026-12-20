#!/bin/bash
# ansible-vault-password.sh

VAULT_NAME="Home Lab"
ITEM_NAME="Ansible-Vault"
FIELD_NAME="password"

# Sneakily load in the private key to home while this is fetching the vault password
# Ansible & 1Password aren't making it easy to get rid of these hard coded creds
# Write via temp file + atomic mv: a failed `op read` must never truncate an
# existing key (redirect truncates before the command runs).
TMP_KEY="$(mktemp /home/swage/.private_key.XXXXXX)"
trap 'rm -f "$TMP_KEY"' EXIT
if op read "op://Home Lab/Github SSH Key/private key?ssh-format=openssh" > "$TMP_KEY"; then
    chmod 600 "$TMP_KEY"
    mv "$TMP_KEY" /home/swage/private_key
    trap - EXIT
fi

op read "op://${VAULT_NAME}/${ITEM_NAME}/${FIELD_NAME}"
