#!/usr/bin/env bash
# Deploy the Proxmox VE Rolling Update script, 2-step HA handoff Flow, and
# weekly schedule (disabled by default until you verify a dry-run) to Windmill.
#
# Usage:
#   WINDMILL_TOKEN="<token>" ./deploy-windmill.sh
#   (or auto-reads `Windmill API Token: Hermes` from 1Password if `op` is authed)
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WINDMILL_URL="${WINDMILL_URL:-https://windmill.swages.net}"
WINDMILL_WORKSPACE="${WINDMILL_WORKSPACE:-homelab}"

if [[ -z "${WINDMILL_TOKEN:-}" ]]; then
  if [[ -z "${OP_SERVICE_ACCOUNT_TOKEN:-}" && -f "$HOME/.hermes/.env" ]]; then
    set -a; source "$HOME/.hermes/.env"; set +a
  fi
  WINDMILL_TOKEN="$(op item get 'Windmill API Token: Hermes' --vault Hermes --fields credential --reveal < /dev/null 2>/dev/null || true)"
fi
: "${WINDMILL_TOKEN:?Set WINDMILL_TOKEN or sign into 1Password}"

api() {
  local method="$1" path="$2"
  shift 2
  curl -fsS -X "$method" \
    -H "Authorization: Bearer ${WINDMILL_TOKEN}" \
    -H "Content-Type: application/json" \
    "${WINDMILL_URL}/api/w/${WINDMILL_WORKSPACE}${path}" "$@"
}

echo "=== [1/4] Ensuring folder f/proxmox exists in workspace '${WINDMILL_WORKSPACE}' ==="
api POST "/folders/create" --data '{"name":"proxmox"}' >/dev/null 2>&1 || true

echo "=== [2/4] Deploying script f/proxmox/pve_rolling_update ==="
EXISTING_HASH="$(api GET "/scripts/get/p/f/proxmox/pve_rolling_update" 2>/dev/null | jq -r '.hash // empty' || true)"
SCRIPT_PAYLOAD="$(python3 - "${SCRIPT_DIR}/pve_rolling_update.py" "$EXISTING_HASH" <<'PY'
import json, sys
from pathlib import Path
fp, parent_hash = Path(sys.argv[1]), sys.argv[2]
body = {
    "path": "f/proxmox/pve_rolling_update",
    "summary": "Health-gated Ceph/HA/Vault/k3s-aware Proxmox VE rolling updater",
    "description": "Upgrades and reboots Proxmox VE hosts one at a time using ephemeral Vault pve-updater SSH certs with strict cluster health gates.",
    "content": fp.read_text(encoding="utf-8"),
    "language": "python3",
    "kind": "script",
    "tag": None,
}
if parent_hash:
    body["parent_hash"] = parent_hash
print(json.dumps(body))
PY
)"
api POST "/scripts/create" --data "$SCRIPT_PAYLOAD" >/dev/null

echo "=== [3/4] Deploying 2-step HA handoff flow f/proxmox/pve_rolling_update_flow ==="
FLOW_PAYLOAD="$(python3 - <<'PY'
import json
flow = {
    "path": "f/proxmox/pve_rolling_update_flow",
    "summary": "Proxmox VE Rolling Update (2-step self-aware HA flow)",
    "description": (
        "Step 1 upgrades the 3 Proxmox hosts not hosting this Windmill worker; "
        "Step 2 hands off to the peer Windmill worker to upgrade the 4th host cleanly."
    ),
    "schema": {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "type": "object",
        "properties": {
            "dry_run": {
                "type": "boolean",
                "default": True,
                "description": "Inspect health and pending updates without draining, upgrading, or rebooting"
            },
            "allow_major_upgrade": {
                "type": "boolean",
                "default": False,
                "description": "Allow major version bumps on proxmox-ve or ceph-mon (keep false for automated runs)"
            },
            "include_firmware": {
                "type": "boolean",
                "default": True,
                "description": "Inspect and stage LVFS hardware firmware updates via fwupdmgr (Dell BIOS/UEFI)"
            },
            "nodes": {
                "type": "array",
                "items": {"type": "string"},
                "default": ["knight", "warrior", "paladin", "barbarian"],
                "description": "Ordered list of Proxmox VE nodes to update"
            }
        }
    },
    "value": {
        "modules": [
            {
                "id": "batch_1_other_nodes",
                "summary": "Upgrade the 3 Proxmox hosts not hosting this Windmill worker",
                "value": {
                    "type": "script",
                    "path": "f/proxmox/pve_rolling_update",
                    "input_transforms": {
                        "nodes": {"type": "javascript", "expr": "flow_input.nodes"},
                        "mode": {"type": "static", "value": "other_nodes"},
                        "dry_run": {"type": "javascript", "expr": "flow_input.dry_run"},
                        "allow_major_upgrade": {"type": "javascript", "expr": "flow_input.allow_major_upgrade"},
                        "include_firmware": {"type": "javascript", "expr": "flow_input.include_firmware ?? true"}
                    }
                }
            },
            {
                "id": "batch_2_final_node",
                "summary": "Upgrade the deferred 4th Proxmox host via peer Windmill worker",
                "retry": {
                    "constant": {"attempts": 2, "seconds": 15}
                },
                "skip_if": {
                    "expr": "!results.batch_1_other_nodes.deferred_self_node"
                },
                "value": {
                    "type": "script",
                    "path": "f/proxmox/pve_rolling_update",
                    "input_transforms": {
                        "nodes": {"type": "javascript", "expr": "[results.batch_1_other_nodes.deferred_self_node]"},
                        "mode": {"type": "static", "value": "specific_nodes"},
                        "dry_run": {"type": "javascript", "expr": "flow_input.dry_run"},
                        "allow_major_upgrade": {"type": "javascript", "expr": "flow_input.allow_major_upgrade"},
                        "include_firmware": {"type": "javascript", "expr": "flow_input.include_firmware ?? true"}
                    }
                }
            }
        ]
    }
}
print(json.dumps(flow))
PY
)"
if api GET "/flows/exists/f/proxmox/pve_rolling_update_flow" 2>/dev/null | grep -qx "true"; then
  api POST "/flows/update/f/proxmox/pve_rolling_update_flow" --data "$FLOW_PAYLOAD" >/dev/null
else
  api POST "/flows/create" --data "$FLOW_PAYLOAD" >/dev/null
fi

echo "=== [4/4] Creating/updating weekly schedule (Sunday 03:30 America/New_York, disabled by default) ==="
SCHED_PATH="f/proxmox/pve_rolling_update_weekly"
SCHED_EXISTS="$(api GET "/schedules/exists/${SCHED_PATH}" 2>/dev/null || echo "false")"
if [[ "$SCHED_EXISTS" == "true" ]]; then
  echo "Schedule ${SCHED_PATH} already exists — preserving current enabled state"
else
  SCHED_PAYLOAD="$(jq -cn \
    --arg p "$SCHED_PATH" \
    '{
      path: $p,
      schedule: "0 30 3 * * SUN",
      timezone: "America/New_York",
      script_path: "f/proxmox/pve_rolling_update_flow",
      is_flow: true,
      args: {dry_run: false, allow_major_upgrade: false, include_firmware: true, nodes: ["knight", "warrior", "paladin", "barbarian"]},
      enabled: false,
      summary: "Weekly Proxmox VE rolling update & reboot (Sunday 03:30 ET) — enable after verifying dry-run"
    }')"
  api POST "/schedules/create" --data "$SCHED_PAYLOAD" >/dev/null
fi

echo ""
echo "Done! Deployed to Windmill workspace '${WINDMILL_WORKSPACE}':"
echo "  - Script:   f/proxmox/pve_rolling_update"
echo "  - Flow:     f/proxmox/pve_rolling_update_flow"
echo "  - Schedule: f/proxmox/pve_rolling_update_weekly (Sunday 03:30 ET, disabled until you enable it)"
