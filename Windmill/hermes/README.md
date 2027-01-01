# Hermes Management Plane — Windmill Scripts

Replaces the legacy `obsidian-kanban-bridge.service` daemon on `mage`.
Runs on k3s `windmill-workers-default` with `/mnt/obsidian` mounted RWX from CephFS (`/sharedrive/Lab/obsidian`) and Vault Kubernetes auth (`VAULT_AUTH_ROLE=windmill-worker`).

## Required Vault KV Secret (`kv/homelab/windmill-workflows/hermes`)

| Key | Description |
| :--- | :--- |
| `hermes_api_url` | `http://hermes.swage:9120` |
| `hermes_dashboard_token` | `HERMES_DASHBOARD_SESSION_TOKEN` from `Hermes` VM (`~/.hermes/webapp/session-token`) |
| `ha_url` | `http://homeassistant.swage:8123` (or `https://home.swages.net`) |
| `ha_token` | Home Assistant Long-Lived Access Token |

## Windmill Paths & Schedules (Workspace: `homelab`)

| Script | Windmill Path | Trigger |
| :--- | :--- | :--- |
| `obsidian_to_kanban.py` | `f/hermes/obsidian_to_kanban` | Schedule: `0,20,40 * * * * *` (every 20s) |
| `kanban_to_obsidian_and_ha.py` | `f/hermes/kanban_to_obsidian_and_ha` | Instant webhook from Hermes native Kanban + human-input hooks + Safety-net schedule: `30 * * * * *` (every 60s, two-way delete sync) |
| `gpu_pool_controller.py` | `f/hermes/gpu_pool_controller` | Schedule: `*/30 * * * * *` (every 30s, periodic live config drift check) |
| `hermes_auto_update.py` | `f/hermes/hermes_auto_update` | Schedule: `0 30 7 * * *` (`UTC`, daily inside maintenance window after `apt-daily-upgrade` and before `08:05 UTC` reboot; defers if any Kanban task is `running`; uses ephemeral 15m Vault SSH cert `hermes-updater`) |
