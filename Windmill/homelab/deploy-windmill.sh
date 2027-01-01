#!/usr/bin/env bash
# Deploy homelab operational Windmill scripts + schedules via REST API.
#
# Usage:
#   WINDMILL_TOKEN="<token>" WINDMILL_WORKSPACE="homelab" ./deploy-windmill.sh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WINDMILL_URL="${WINDMILL_URL:-https://windmill.swages.net}"
WINDMILL_WORKSPACE="${WINDMILL_WORKSPACE:-homelab}"
: "${WINDMILL_TOKEN:?Set WINDMILL_TOKEN (e.g. from 1Password 'Windmill API Token: Hermes')}"

api() {
  local method="$1" path="$2"
  shift 2
  curl -fsS -X "$method" \
    -H "Authorization: Bearer ${WINDMILL_TOKEN}" \
    -H "Content-Type: application/json" \
    "${WINDMILL_URL}/api/w/${WINDMILL_WORKSPACE}${path}" "$@"
}

echo "=== [1/3] Ensuring folder f/homelab exists in workspace '${WINDMILL_WORKSPACE}' ==="
api POST "/folders/create" --data '{"name":"homelab"}' >/dev/null 2>&1 || true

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

upsert_schedule() {
  local sched_path="$1" script_path="$2" cron="$3" summary="$4"
  echo "Configuring schedule ${sched_path} (${cron}) -> ${script_path}..."
  local payload exists
  payload="$(jq -cn \
    --arg p "$sched_path" \
    --arg sp "$script_path" \
    --arg c "$cron" \
    --arg s "$summary" \
    '{path:$p, schedule:$c, timezone:"America/New_York", script_path:$sp, is_flow:false, args:{}, enabled:true, summary:$s}')"
  exists="$(api GET "/schedules/exists/${sched_path}" 2>/dev/null || echo "false")"
  if [[ "$exists" == "true" ]]; then
    api POST "/schedules/update/${sched_path}" --data "$payload" >/dev/null
  else
    api POST "/schedules/create" --data "$payload" >/dev/null
  fi
}

echo "=== [2/3] Deploying scripts ==="
deploy_script "f/homelab/fluxer_wan_ip_watchdog" \
  "Restart Fluxer StatefulSet on outer WAN IPv4 change so bundled LiveKit refreshes STUN" \
  "${SCRIPT_DIR}/fluxer_wan_ip_watchdog.py"

deploy_script "f/homelab/windmill_error_notify" \
  "Workspace error handler: forward failed Windmill jobs to Fluxer webhook" \
  "${SCRIPT_DIR}/windmill_error_notify.py"

deploy_script "f/homelab/flux_to_fluxer" \
  "Webhook bridge: format Flux CD generic events into Fluxer embeds" \
  "${SCRIPT_DIR}/flux_to_fluxer.py"

deploy_script "f/homelab/sync_fluxer_avatars" \
  "Sync user profile pictures from Fluxer (master) to assets.swages.net, Authentik, Homarr, BookStack, Emby, and Home Assistant" \
  "${SCRIPT_DIR}/sync_fluxer_avatars.py"

echo "=== [3/3] Creating/updating schedules ==="
upsert_schedule "f/homelab/fluxer_wan_ip_watchdog_sched" \
  "f/homelab/fluxer_wan_ip_watchdog" \
  "0 */5 * * * *" \
  "Check outer public IPv4 every 5m and restart Fluxer StatefulSet on change"

upsert_schedule "f/homelab/sync_fluxer_avatars_sched" \
  "f/homelab/sync_fluxer_avatars" \
  "0 */5 * * * *" \
  "Sync user avatars from Fluxer (master) every 5m"

echo ""
echo "Done! Homelab scripts and schedules are live in Windmill workspace '${WINDMILL_WORKSPACE}'."
