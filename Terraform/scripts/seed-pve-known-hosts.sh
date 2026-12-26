#!/usr/bin/env bash
# Seed PLAIN SSH host keys for Proxmox VE nodes into ~/.ssh/known_hosts.
#
# Why this is needed (bpg/proxmox v0.61.x + PVE 9.x with Vault host certs):
#   The provider verifies node host keys against ~/.ssh/known_hosts with TOFU.
#   PVE nodes run sshd configured with Vault-issued host CERTIFICATES. When a
#   client offers certificate host-key algorithms (the golang.org/x/crypto
#   default list puts *-cert-v01@openssh.com first), sshd presents the
#   certificate instead of the plain key. The provider's CertChecker then
#   rejects it for IP-address hosts:
#       ssh: no authorities for hostname: 10.59.20.x:22
#   because (a) no @cert-authority line matches a bare IP and (b) the IP is
#   not a principal on the host certificate. The provider's TOFU path never
#   fires because that error is not a knownhosts KeyError, so snippet uploads
#   (proxmox_virtual_environment_file) fail at handshake.
#
#   Seeding the PLAIN host keys makes the provider's known_hosts lookup return
#   a non-nil plain algorithm list, so sshd presents plain keys that match —
#   the certificate path is never taken.
#
# Safe to re-run: hosts already present are left untouched; stored fingerprints
# are compared against what the node currently presents and rotations reported.
#
# Usage: ./scripts/seed-pve-known-hosts.sh   (run on the Hermes control node
# before `./tf.sh --approle apply` whenever a node is not yet in known_hosts)
set -euo pipefail

KH="${HOME}/.ssh/known_hosts"
NODES=(
  10.59.20.21 # knight
  10.59.20.22 # warrior
  10.59.20.23 # paladin
  10.59.20.24 # barbarian
)
KEY_TYPES="ed25519,ecdsa,rsa"

mkdir -p "${HOME}/.ssh"
touch "${KH}"
chmod 600 "${KH}"

rc=0
for ip in "${NODES[@]}"; do
  live_fps="$(ssh-keyscan -T 10 -t "${KEY_TYPES}" "${ip}" 2>/dev/null | grep -v '^#' | cut -d' ' -f2,3 | ssh-keygen -lf - 2>/dev/null | awk '{print $2}' | sort -u)"

  if ! ssh-keygen -F "${ip}" -f "${KH}" >/dev/null 2>&1; then
    if [[ -z "${live_fps}" ]]; then
      echo "ERROR: ${ip} unreachable and not in known_hosts — cannot seed" >&2
      rc=1
      continue
    fi
    echo "SEED:  ${ip} — appending plain host keys"
    ssh-keyscan -T 10 -t "${KEY_TYPES}" "${ip}" 2>/dev/null | grep -v '^#' >> "${KH}"
    continue
  fi

  # Host already known: verify stored keys still match what the node presents.
  stored_fps="$(ssh-keygen -F "${ip}" -f "${KH}" 2>/dev/null | grep -v '^#' | cut -d' ' -f2,3 | ssh-keygen -lf - 2>/dev/null | awk '{print $2}' | sort -u)"
  if [[ -z "${live_fps}" ]]; then
    echo "WARN:  ${ip} has known_hosts entries but is currently unreachable — skipped verification" >&2
    continue
  fi
  missing=0
  while IFS= read -r fp; do
    [[ -z "${fp}" ]] && continue
    grep -qxF "${fp}" <<< "${live_fps}" || missing=1
  done <<< "${stored_fps}"
  if [[ "${missing}" -eq 0 ]]; then
    echo "OK:    ${ip} already present and matches"
  else
    echo "WARN:  ${ip} stored host key(s) NOT presented by the node (key rotation?) — review ~/.ssh/known_hosts" >&2
    rc=1
  fi
done

exit "${rc}"