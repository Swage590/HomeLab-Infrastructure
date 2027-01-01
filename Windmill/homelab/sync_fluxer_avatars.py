# requirements:
# requests
# kubernetes
# websocket-client
"""Windmill scheduled script: Sync user profile pictures with Fluxer as master.

Schedule: every 5 minutes (`0 */5 * * * *`, timezone `America/New_York`).

Flow:
  1. Read SSO-linked human users + `avatar_hash` from Fluxer (`fluxer/fluxer-0`)
     via least-privilege k8s pod exec (`fluxerd psql`).
  2. Read active human users from Authentik (`auth.swages.net`).
  3. For each user, resolve the authoritative avatar PNG:
       - Custom Fluxer avatar: download resized 256px PNG from in-cluster Fluxer
         media proxy (`http://fluxer.fluxer.svc.cluster.local:8080/media/avatars/...`).
       - No custom Fluxer avatar: use exact Fluxer CS:GO default avatar
         (`/mnt/fluxer-default-avatars/{int(user_id) % 6}.png`, matching Fluxer's
         `BigInt(user_id) % 6n` formula).
       - Authentik user not yet in Fluxer: deterministic CS:GO default
         (`sha256(username) % 6`).
  4. Mirror PNGs atomically onto CephFS `/mnt/avatars/` (served at
     `https://assets.swages.net/avatars/<username>.png` and
     `https://assets.swages.net/avatars/by-hash/<md5(email)>.png`).
  5. Ensure Authentik `SystemSettings.avatars = "attributes.avatar,gravatar,initials"`
     and set each user's `attributes.avatar` to their stable `assets.swages.net`
     URL (Authentik OIDC `profile` scope broadcasts `picture` to Homarr, Windmill,
     Hermes, BookStack, etc.).
  6. Push changed avatars directly to services that store local copies:
       - Emby (`POST /emby/Users/{Id}/Images/Primary`, matched by username)
       - BookStack (`php /app/www/artisan bookstack:refresh-avatar --email=... --force`)
       - Home Assistant (`/api/image/upload` + WS `person/update`, matched by person id)
"""

from __future__ import annotations

import base64
import datetime
import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any

import requests
from kubernetes import client as k8s_client
from kubernetes import config as k8s_config
from kubernetes.stream import stream as k8s_stream

try:
    import websocket
except ImportError:
    websocket = None

try:
    import wmill  # Provided inside Windmill workers
except ImportError:
    wmill = None

VAULT_ADDR = os.environ.get("VAULT_ADDR", "https://vault.swage:8200")
VAULT_K8S_ROLE = os.environ.get("VAULT_AUTH_ROLE", "windmill-worker")
VAULT_SECRET_PATH = "homelab/windmill-workflows/avatar-sync"

AUTHENTIK_URL = os.environ.get("AUTHENTIK_URL", "https://auth.swages.net").rstrip("/")
AUTHENTIK_AVATARS_SETTING = "attributes.avatar,gravatar,initials"
ASSETS_AVATARS_BASE = "https://assets.swages.net/avatars"

FLUXER_NAMESPACE = "fluxer"
FLUXER_POD = "fluxer-0"
FLUXER_INTERNAL_URL = "http://fluxer.fluxer.svc.cluster.local:8080"

BOOKSTACK_NAMESPACE = "default"
EMBY_URL = os.environ.get("EMBY_URL", "http://10.59.20.30:8096").rstrip("/")
HA_URL = os.environ.get("HA_URL", "http://10.59.30.12:8123").rstrip("/")

AVATARS_DIR = Path("/mnt/avatars")
AVATARS_BY_HASH_DIR = AVATARS_DIR / "by-hash"
STATE_FILE = AVATARS_DIR / ".state" / "sync-state.json"
FLUXER_DEFAULTS_DIR = Path("/mnt/fluxer-default-avatars")

EXCLUDED_AUTHENTIK_USERS = {"akadmin", "anonymoususer"}
SAFE_USERNAME_RE = re.compile(r"^[a-zA-Z0-9._-]+$")
HA_IMAGE_SERVE_RE = re.compile(r"^/api/image/serve/([a-f0-9]+)/")


def _vault_verify() -> str | bool:
    for ca in (
        os.environ.get("VAULT_CACERT"),
        "/etc/ssl/swage/ca.crt",
        "/certs/vault-ca/ca.crt",
        "/etc/ssl/certs/ca-certificates.crt",
    ):
        if ca and Path(ca).exists():
            return ca
    return True


def _load_vault_secrets() -> dict[str, str]:
    jwt_path = Path("/var/run/secrets/kubernetes.io/serviceaccount/token")
    if not jwt_path.exists():
        raise RuntimeError("Kubernetes serviceaccount token not found (must run in-cluster)")
    verify = _vault_verify()
    jwt = jwt_path.read_text(encoding="utf-8").strip()
    login = requests.post(
        f"{VAULT_ADDR}/v1/auth/kubernetes/login",
        json={"role": VAULT_K8S_ROLE, "jwt": jwt},
        verify=verify,
        timeout=10,
    )
    login.raise_for_status()
    token = login.json()["auth"]["client_token"]
    kv = requests.get(
        f"{VAULT_ADDR}/v1/kv/data/{VAULT_SECRET_PATH}",
        headers={"X-Vault-Token": token},
        verify=verify,
        timeout=10,
    )
    kv.raise_for_status()
    return kv.json().get("data", {}).get("data", {})


def _k8s_core_v1() -> k8s_client.CoreV1Api:
    # Windmill strips KUBERNETES_SERVICE_* from job subprocesses; restore defaults
    # so kubernetes.config.load_incluster_config() uses the mounted SA token & CA.
    os.environ.setdefault("KUBERNETES_SERVICE_HOST", "kubernetes.default.svc")
    os.environ.setdefault("KUBERNETES_SERVICE_PORT", "443")
    k8s_config.load_incluster_config()
    return k8s_client.CoreV1Api()


def _fetch_fluxer_users(v1: k8s_client.CoreV1Api) -> dict[str, dict[str, Any]]:
    sql = (
        "SELECT COALESCE(json_agg(row_to_json(t)), '[]'::json) FROM ("
        " SELECT COALESCE(u.row_data->'user_id'->>'value', u.row_data->>'user_id') AS user_id,"
        "        u.row_data->>'username' AS fluxer_username,"
        "        u.row_data->>'avatar_hash' AS avatar_hash,"
        "        s.row_data->>'subject' AS ak_username"
        " FROM fluxer_kv u"
        " JOIN fluxer_kv s"
        "   ON s.table_name = 'user_sso_identities_by_user'"
        "  AND s.row_data->'user_id' = u.row_data->'user_id'"
        " WHERE u.table_name = 'users'"
        "   AND COALESCE((u.row_data->>'bot')::boolean, false) = false"
        "   AND COALESCE((u.row_data->>'system')::boolean, false) = false"
        ") t;"
    )
    out = k8s_stream(
        v1.connect_get_namespaced_pod_exec,
        FLUXER_POD,
        FLUXER_NAMESPACE,
        command=["fluxerd", "psql", "--", "-d", "fluxer", "-tAc", sql],
        stderr=True,
        stdin=False,
        stdout=True,
        tty=False,
        _request_timeout=20,
    )
    raw = (out or "").strip()
    if not raw:
        return {}
    rows = json.loads(raw)
    result: dict[str, dict[str, Any]] = {}
    for row in rows:
        ak_user = (row.get("ak_username") or "").strip()
        if ak_user:
            result[ak_user.lower()] = row
    return result


def _fetch_authentik_users(ak_token: str) -> list[dict[str, Any]]:
    headers = {"Authorization": f"Bearer {ak_token}"}
    users: list[dict[str, Any]] = []
    page = 1
    while True:
        resp = requests.get(
            f"{AUTHENTIK_URL}/api/v3/core/users/",
            headers=headers,
            params={"type": "internal", "page_size": 200, "page": page},
            timeout=15,
        )
        resp.raise_for_status()
        data = resp.json()
        for user in data.get("results", []):
            uname = (user.get("username") or "").strip()
            if not uname or uname.lower() in EXCLUDED_AUTHENTIK_USERS:
                continue
            if not user.get("is_active", True):
                continue
            if not SAFE_USERNAME_RE.match(uname):
                continue
            users.append(user)
        if not data.get("pagination", {}).get("next"):
            break
        page += 1
    return users


def _ensure_authentik_avatars_setting(ak_token: str, dry_run: bool) -> dict[str, Any]:
    headers = {"Authorization": f"Bearer {ak_token}", "Content-Type": "application/json"}
    resp = requests.get(f"{AUTHENTIK_URL}/api/v3/admin/settings/", headers=headers, timeout=10)
    resp.raise_for_status()
    current = resp.json().get("avatars", "")
    if current == AUTHENTIK_AVATARS_SETTING:
        return {"changed": False, "avatars": current}
    if dry_run:
        return {"changed": True, "dry_run": True, "from": current, "to": AUTHENTIK_AVATARS_SETTING}
    patch = requests.patch(
        f"{AUTHENTIK_URL}/api/v3/admin/settings/",
        headers=headers,
        json={"avatars": AUTHENTIK_AVATARS_SETTING},
        timeout=10,
    )
    patch.raise_for_status()
    return {"changed": True, "from": current, "to": AUTHENTIK_AVATARS_SETTING}


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _resolve_avatar_plan(
    username: str,
    fluxer_user: dict[str, Any] | None,
) -> dict[str, Any]:
    """Compute source metadata and deterministic fingerprint without downloading yet."""
    if fluxer_user and (fluxer_user.get("avatar_hash") or "").strip():
        uid = str(fluxer_user["user_id"])
        av_hash = str(fluxer_user["avatar_hash"]).strip()
        return {
            "source": "fluxer-custom",
            "user_id": uid,
            "avatar_hash": av_hash,
            "fingerprint": f"fluxer:{uid}:{av_hash}",
        }

    if fluxer_user and fluxer_user.get("user_id"):
        idx = int(str(fluxer_user["user_id"])) % 6
        kind = "fluxer-default"
    else:
        idx = int(hashlib.sha256(username.encode("utf-8")).hexdigest(), 16) % 6
        kind = "fallback-default"

    default_path = FLUXER_DEFAULTS_DIR / f"{idx}.png"
    if not default_path.exists():
        raise FileNotFoundError(f"Default CS:GO avatar missing at {default_path}")
    digest = _file_sha256(default_path)[:12]
    return {
        "source": kind,
        "default_index": idx,
        "default_path": str(default_path),
        "fingerprint": f"{kind}:{idx}:{digest}",
    }


def _fetch_avatar_bytes(plan: dict[str, Any]) -> bytes:
    if plan["source"] != "fluxer-custom":
        return Path(plan["default_path"]).read_bytes()

    uid = plan["user_id"]
    av_hash = plan["avatar_hash"]
    candidates = [av_hash]
    if av_hash.startswith("a_"):
        candidates.append(av_hash[2:])

    last_err: Exception | None = None
    for candidate in candidates:
        url = f"{FLUXER_INTERNAL_URL}/media/avatars/{uid}/{candidate}.png?size=256"
        try:
            resp = requests.get(url, timeout=15)
            resp.raise_for_status()
            if not resp.content or not resp.content.startswith(b"\x89PNG"):
                raise ValueError(f"Unexpected non-PNG payload from {url} ({len(resp.content)} bytes)")
            return resp.content
        except Exception as exc:
            last_err = exc
    raise RuntimeError(f"Failed to download Fluxer avatar for uid={uid}: {last_err}")


def _atomic_write_png(dest: Path, png_bytes: bytes) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.parent / f".{dest.name}.tmp.{os.getpid()}"
    tmp.write_bytes(png_bytes)
    os.chmod(tmp, 0o644)
    os.replace(tmp, dest)


def _sync_authentik_user_avatar(ak_token: str, user: dict[str, Any], desired_url: str, dry_run: bool) -> bool:
    attrs = dict(user.get("attributes") or {})
    if attrs.get("avatar") == desired_url:
        return False
    if dry_run:
        return True
    attrs["avatar"] = desired_url
    resp = requests.patch(
        f"{AUTHENTIK_URL}/api/v3/core/users/{user['pk']}/",
        headers={"Authorization": f"Bearer {ak_token}", "Content-Type": "application/json"},
        json={"attributes": attrs},
        timeout=15,
    )
    resp.raise_for_status()
    return True


def _sync_emby_avatars(
    emby_api_key: str,
    targets: dict[str, bytes],
    dry_run: bool,
) -> dict[str, Any]:
    if not emby_api_key or not targets:
        return {"skipped": True}
    headers = {"X-Emby-Token": emby_api_key}
    resp = requests.get(f"{EMBY_URL}/emby/Users", headers=headers, timeout=15)
    resp.raise_for_status()
    emby_users = {u["Name"].strip().lower(): u for u in resp.json() if u.get("Name")}

    updated: list[str] = []
    for username, png_bytes in targets.items():
        emby_user = emby_users.get(username.lower())
        if not emby_user:
            continue
        if dry_run:
            updated.append(f"{username} (dry-run)")
            continue
        up = requests.post(
            f"{EMBY_URL}/emby/Users/{emby_user['Id']}/Images/Primary",
            headers={**headers, "Content-Type": "image/png"},
            data=base64.b64encode(png_bytes),
            timeout=20,
        )
        up.raise_for_status()
        updated.append(username)
    return {"updated": updated}


def _sync_bookstack_avatars(
    v1: k8s_client.CoreV1Api,
    emails: list[str],
    dry_run: bool,
) -> dict[str, Any]:
    if not emails:
        return {"skipped": True}
    pods = v1.list_namespaced_pod(BOOKSTACK_NAMESPACE, label_selector="app=bookstack").items
    running = [p for p in pods if p.status.phase == "Running"]
    if not running:
        return {"error": "no running bookstack pod found"}
    pod_name = running[0].metadata.name

    results: dict[str, str] = {}
    for email in emails:
        if dry_run:
            results[email] = "dry-run"
            continue
        out = k8s_stream(
            v1.connect_get_namespaced_pod_exec,
            pod_name,
            BOOKSTACK_NAMESPACE,
            command=[
                "sh",
                "-c",
                'printf "yes\\n" | s6-setuidgid abc php /app/www/artisan bookstack:refresh-avatar --email="$1" --force',
                "_",
                email,
            ],
            stderr=True,
            stdin=False,
            stdout=True,
            tty=False,
            _request_timeout=30,
        )
        lines = [line.strip() for line in (out or "").splitlines() if line.strip()]
        results[email] = lines[-1] if lines else "ok"
    return {"pod": pod_name, "results": results}


def _sync_ha_avatars(
    ha_token: str,
    targets: dict[str, bytes],
    dry_run: bool,
) -> dict[str, Any]:
    if not ha_token or not targets:
        return {"skipped": True}
    if websocket is None:
        return {"error": "websocket-client not installed"}

    ws_url = HA_URL.replace("https://", "wss://").replace("http://", "ws://") + "/api/websocket"
    ws = websocket.create_connection(ws_url, timeout=15)
    try:
        hello = json.loads(ws.recv())
        if hello.get("type") != "auth_required":
            raise RuntimeError(f"Unexpected HA WS hello: {hello}")
        ws.send(json.dumps({"type": "auth", "access_token": ha_token}))
        auth_resp = json.loads(ws.recv())
        if auth_resp.get("type") != "auth_ok":
            raise RuntimeError(f"HA WS auth failed: {auth_resp}")

        msg_id = 1

        def ws_call(payload: dict[str, Any]) -> dict[str, Any]:
            nonlocal msg_id
            payload["id"] = msg_id
            msg_id += 1
            ws.send(json.dumps(payload))
            resp = json.loads(ws.recv())
            if not resp.get("success"):
                raise RuntimeError(f"HA WS {payload.get('type')} failed: {resp}")
            return resp.get("result")

        people = ws_call({"type": "person/list"}) or {}
        by_id = {p["id"].strip().lower(): p for p in people.get("storage", []) if p.get("id")}

        updated: list[str] = []
        for username, png_bytes in targets.items():
            person = by_id.get(username.lower())
            if not person:
                continue
            if dry_run:
                updated.append(f"person.{person['id']} (dry-run)")
                continue

            upload = requests.post(
                f"{HA_URL}/api/image/upload",
                headers={"Authorization": f"Bearer {ha_token}"},
                files={"file": (f"{username}.png", png_bytes, "image/png")},
                timeout=20,
            )
            upload.raise_for_status()
            new_image_id = upload.json()["id"]
            old_picture = person.get("picture") or ""
            new_picture = f"/api/image/serve/{new_image_id}/512x512"

            ws_call(
                {
                    "type": "person/update",
                    "person_id": person["id"],
                    "name": person["name"],
                    "user_id": person.get("user_id"),
                    "device_trackers": person.get("device_trackers") or [],
                    "picture": new_picture,
                }
            )

            match = HA_IMAGE_SERVE_RE.match(old_picture)
            if match and match.group(1) != new_image_id:
                try:
                    ws_call({"type": "image/delete", "image_id": match.group(1)})
                except Exception:
                    pass  # Best-effort cleanup of previous image

            updated.append(f"person.{person['id']}")
        return {"updated": updated}
    finally:
        ws.close()


def _load_state() -> dict[str, Any]:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    if wmill:
        try:
            return wmill.get_state() or {}
        except Exception:
            pass
    return {}


def _save_state(state: dict[str, Any]) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(STATE_FILE.parent, 0o700)
    tmp = STATE_FILE.parent / f".sync-state.tmp.{os.getpid()}"
    tmp.write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, STATE_FILE)
    if wmill:
        try:
            wmill.set_state(state)
        except Exception:
            pass


def main(dry_run: bool = False, force: bool = False) -> dict[str, Any]:
    secrets = _load_vault_secrets()
    ak_token = secrets.get("authentik_token", "")
    emby_api_key = secrets.get("emby_api_key", "")
    ha_token = secrets.get("ha_token", "")
    if not ak_token:
        raise RuntimeError(f"Missing authentik_token in Vault kv/{VAULT_SECRET_PATH}")

    v1 = _k8s_core_v1()
    fluxer_users = _fetch_fluxer_users(v1)
    ak_users = _fetch_authentik_users(ak_token)
    ak_settings_result = _ensure_authentik_avatars_setting(ak_token, dry_run=dry_run)

    state: dict[str, Any] = _load_state()
    prev_fingerprints: dict[str, str] = dict(state.get("fingerprints") or {})
    new_fingerprints: dict[str, str] = {}

    changed_pngs: dict[str, bytes] = {}
    bookstack_emails: list[str] = []
    ak_users_updated: list[str] = []
    user_actions: dict[str, dict[str, Any]] = {}

    for user in ak_users:
        username = user["username"].strip()
        email = (user.get("email") or "").strip()
        email_hash = hashlib.md5(email.lower().encode("utf-8")).hexdigest() if email else ""

        plan = _resolve_avatar_plan(username, fluxer_users.get(username.lower()))
        fp = plan["fingerprint"]
        new_fingerprints[username] = fp

        avatar_file = AVATARS_DIR / f"{username}.png"
        hash_file = AVATARS_BY_HASH_DIR / f"{email_hash}.png" if email_hash else None
        files_missing = (not avatar_file.exists()) or (hash_file is not None and not hash_file.exists())
        changed = force or (prev_fingerprints.get(username) != fp) or files_missing

        desired_url = f"{ASSETS_AVATARS_BASE}/{username}.png"
        if _sync_authentik_user_avatar(ak_token, user, desired_url, dry_run=dry_run):
            ak_users_updated.append(username)

        if changed:
            if not dry_run:
                png_bytes = _fetch_avatar_bytes(plan)
                _atomic_write_png(avatar_file, png_bytes)
                if hash_file is not None:
                    _atomic_write_png(hash_file, png_bytes)
                changed_pngs[username] = png_bytes
            else:
                changed_pngs[username] = b""
            if email:
                bookstack_emails.append(email)
            user_actions[username] = {
                "source": plan["source"],
                "fingerprint": fp,
                "previous": prev_fingerprints.get(username),
                "files_missing": files_missing,
            }

    if not changed_pngs and not ak_users_updated and not ak_settings_result.get("changed"):
        return {
            "action": "noop",
            "users_checked": len(ak_users),
            "fluxer_users_found": len(fluxer_users),
        }

    downstream: dict[str, Any] = {}
    if changed_pngs:
        try:
            downstream["emby"] = _sync_emby_avatars(emby_api_key, changed_pngs, dry_run=dry_run)
        except Exception as exc:
            downstream["emby"] = {"error": str(exc)}
        try:
            downstream["bookstack"] = _sync_bookstack_avatars(v1, bookstack_emails, dry_run=dry_run)
        except Exception as exc:
            downstream["bookstack"] = {"error": str(exc)}
        try:
            downstream["home_assistant"] = _sync_ha_avatars(ha_token, changed_pngs, dry_run=dry_run)
        except Exception as exc:
            downstream["home_assistant"] = {"error": str(exc)}

    downstream_errors = {k: v["error"] for k, v in downstream.items() if isinstance(v, dict) and "error" in v}

    if not dry_run and not downstream_errors:
        _save_state(
            {
                "fingerprints": new_fingerprints,
                "updated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            }
        )

    result = {
        "action": "would_sync" if dry_run else ("synced_with_errors" if downstream_errors else "synced"),
        "dry_run": dry_run,
        "force": force,
        "authentik_settings": ak_settings_result,
        "authentik_users_updated": ak_users_updated,
        "avatars_updated": user_actions,
        "downstream": downstream,
    }
    if downstream_errors and not dry_run:
        raise RuntimeError(f"Avatar sync partial failure: {json.dumps(result)}")
    return result
