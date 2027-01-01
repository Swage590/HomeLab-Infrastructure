#!/usr/bin/env bash
# Deploy the 3 Hermes management scripts + schedules to Windmill via REST API.
#
# Usage:
#   WINDMILL_TOKEN="<token>" WINDMILL_WORKSPACE="homelab" ./deploy-windmill.sh
#
# Create a Windmill token in https://windmill.swages.net -> User Settings -> Tokens.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WINDMILL_URL="${WINDMILL_URL:-https://windmill.swages.net}"
WINDMILL_WORKSPACE="${WINDMILL_WORKSPACE:-homelab}"
: "${WINDMILL_TOKEN:?Set WINDMILL_TOKEN from Windmill UI (User Settings -> Tokens)}"

api() {
  local method="$1" path="$2"
  shift 2
  curl -fsS -X "$method" \
    -H "Authorization: Bearer ${WINDMILL_TOKEN}" \
    -H "Content-Type: application/json" \
    "${WINDMILL_URL}/api/w/${WINDMILL_WORKSPACE}${path}" "$@"
}

echo "=== [1/3] Ensuring folder f/hermes exists in workspace '${WINDMILL_WORKSPACE}' ==="
api POST "/folders/create" --data '{"name":"hermes"}' >/dev/null 2>&1 || true

deploy_script() {
  local path="$1" summary="$2" file="$3"
  echo "Deploying script ${path} from $(basename "$file")..."
  local existing_hash=""
  existing_hash="$(api GET "/scripts/get/p/${path}" 2>/dev/null | jq -r '.hash // empty' || true)"
  local payload
  payload="$(python3 - "$path" "$summary" "$file" "$existing_hash" <<'PY'
import json, sys
from pathlib import Path
path, summary, fp, parent_hash = sys.argv[1], sys.argv[2], Path(sys.argv[3]), sys.argv[4]
body = {
    "path": path,
    "summary": summary,
    "description": summary,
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
  api POST "/scripts/create" --data "$payload" >/dev/null
}

echo "=== [2/3] Deploying scripts ==="
deploy_script "f/hermes/obsidian_to_kanban" \
  "Obsidian Hermes Queue -> Hermes Kanban intake & triage promotion" \
  "${SCRIPT_DIR}/obsidian_to_kanban.py"

deploy_script "f/hermes/kanban_to_obsidian_and_ha" \
  "Hermes Kanban -> Obsidian result writeback & Home Assistant alerts" \
  "${SCRIPT_DIR}/kanban_to_obsidian_and_ha.py"

deploy_script "f/hermes/gpu_pool_controller" \
  "Dynamic GPU pool health controller (0/1/2 GPUs) for Hermes Kanban" \
  "${SCRIPT_DIR}/gpu_pool_controller.py"

deploy_script "f/hermes/hermes_auto_update" \
  "Daily Hermes backend auto-updater via ephemeral Vault SSH (defers if Kanban tasks are running)" \
  "${SCRIPT_DIR}/hermes_auto_update.py"

upsert_schedule() {
  local sched_path="$1" script_path="$2" cron="$3" summary="$4" tz="${5:-America/New_York}"
  echo "Configuring schedule ${sched_path} (${cron} ${tz}) -> ${script_path}..."
  local payload exists
  payload="$(jq -cn \
    --arg p "$sched_path" \
    --arg sp "$script_path" \
    --arg c "$cron" \
    --arg s "$summary" \
    --arg tz "$tz" \
    '{path:$p, schedule:$c, timezone:$tz, script_path:$sp, is_flow:false, args:{}, enabled:true, summary:$s}')"
  exists="$(api GET "/schedules/exists/${sched_path}" 2>/dev/null || echo "false")"
  if [[ "$exists" == "true" ]]; then
    api POST "/schedules/update/${sched_path}" --data "$payload" >/dev/null
  else
    api POST "/schedules/create" --data "$payload" >/dev/null
  fi
}

echo "=== [3/3] Creating/updating schedules ==="
upsert_schedule "f/hermes/obsidian_to_kanban_sched" \
  "f/hermes/obsidian_to_kanban" \
  "0,20,40 * * * * *" \
  "Poll /mnt/obsidian/Hermes Queue every 20s"

upsert_schedule "f/hermes/kanban_to_obsidian_sched" \
  "f/hermes/kanban_to_obsidian_and_ha" \
  "30 * * * * *" \
  "Safety-net reconcile of Hermes Kanban status, results & two-way deletions every 60s (instant updates arrive via Hermes lifecycle hooks)"

upsert_schedule "f/hermes/gpu_pool_controller_sched" \
  "f/hermes/gpu_pool_controller" \
  "*/30 * * * * *" \
  "Probe lust + greed every 30s and scale Hermes local-pool concurrency"

upsert_schedule "f/hermes/hermes_auto_update_sched" \
  "f/hermes/hermes_auto_update" \
  "0 30 7 * * *" \
  "Daily Hermes backend auto-update at 07:30 UTC (after apt-daily-upgrade, before 08:05 UTC reboot window; defers if Kanban tasks are running)" \
  "UTC"

echo ""
echo "Done! All 4 Hermes scripts and schedules are live in Windmill workspace '${WINDMILL_WORKSPACE}'."
