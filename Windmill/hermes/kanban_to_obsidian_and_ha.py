# requirements:
# pyyaml
# requests
"""Windmill webhook + reconciliation script: Hermes Kanban -> Obsidian & Home Assistant.

Triggered two ways:
  1. Instant webhook from Hermes `~/.hermes/agent-hooks/hermes-windmill-notify.sh`
     (passes `mode` = waiting|resolved|notify and `event` payload).
  2. Scheduled reconciliation (every 60s, no args) to mirror status, subtask
     progress, and `## Hermes Result` back into `/mnt/obsidian/Hermes Queue/`.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

import requests
import yaml

QUEUE_DIR = Path(os.environ.get("OBSIDIAN_QUEUE_DIR", "/mnt/obsidian/Hermes Queue"))
STATE_FILE = QUEUE_DIR / ".hermes-bridge-state.json"

RESULT_START = "<!-- hermes-result:start -->"
RESULT_END = "<!-- hermes-result:end -->"
REPLY_HEADING_RE = re.compile(r"(?m)^##\s+Reply\s*$")
REPLY_PLACEHOLDER = "<!-- Write your follow-up or approval below, then set status: ready -->"

KANBAN_TO_NOTE_STATUS: dict[str, str] = {
    "triage": "queued",
    "todo": "queued",
    "ready": "queued",
    "scheduled": "queued",
    "running": "running",
    "review": "review",
    "blocked": "blocked",
    "done": "done",
    "archived": "archived",
}


def _vault_read_secret(kv_subpath: str) -> dict[str, Any]:
    vault_addr = os.environ.get("VAULT_ADDR", "https://vault.swage:8200").rstrip("/")
    ca_cert = os.environ.get("VAULT_CACERT", "/etc/ssl/swage/ca.crt")
    verify: str | bool = ca_cert if Path(ca_cert).exists() else True
    role = os.environ.get("VAULT_AUTH_ROLE", "windmill-worker")
    jwt = Path("/var/run/secrets/kubernetes.io/serviceaccount/token").read_text(encoding="utf-8").strip()

    login = requests.post(
        f"{vault_addr}/v1/auth/kubernetes/login",
        json={"role": role, "jwt": jwt},
        verify=verify,
        timeout=10,
    )
    login.raise_for_status()
    token = login.json()["auth"]["client_token"]

    resp = requests.get(
        f"{vault_addr}/v1/kv/data/{kv_subpath}",
        headers={"X-Vault-Token": token},
        verify=verify,
        timeout=10,
    )
    resp.raise_for_status()
    return resp.json()["data"]["data"]


def _split_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    norm = text.replace("\r\n", "\n")
    if not norm.startswith("---\n"):
        return {}, norm
    end = norm.find("\n---\n", 4)
    if end == -1:
        return {}, norm
    parsed = yaml.safe_load(norm[4:end])
    return (parsed if isinstance(parsed, dict) else {}), norm[end + 5 :]


def _render_note(fm: dict[str, Any], body: str) -> str:
    preferred = [
        "status", "assignee", "repo", "workspace", "skills", "model", "provider",
        "priority", "goal", "goal_max_turns", "triage", "max_runtime", "max_retries",
        "kanban_id", "updated", "tags",
    ]
    ordered = {k: fm[k] for k in preferred if k in fm}
    for k, v in fm.items():
        if k not in ordered:
            ordered[k] = v
    yaml_str = yaml.safe_dump(ordered, sort_keys=False, allow_unicode=True, default_flow_style=False).strip()
    return f"---\n{yaml_str}\n---\n\n{body.lstrip(chr(10)).rstrip()}\n"


def _atomic_write(path: Path, content: str) -> None:
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        os.chmod(tmp, 0o664)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _upsert_result_block(body: str, status: str, result_text: str, run_info: str, include_reply_box: bool) -> str:
    badge = {
        "done": "✅ Done",
        "review": "👀 Ready for Review",
        "blocked": "⚠️ Blocked / Needs Input",
        "running": "⚙️ Running",
        "queued": "⏳ Queued",
    }.get(status, status)
    ts = datetime.now().strftime("%Y-%m-%d %H:%M")
    block = "\n".join([
        RESULT_START,
        "---",
        "",
        f"## Hermes Result ({badge})",
        f"*{ts}{(' · ' + run_info) if run_info else ''}*",
        "",
        result_text.strip() or "*(No output recorded yet.)*",
        RESULT_END,
    ])
    if RESULT_START in body and RESULT_END in body:
        new_body = re.sub(re.escape(RESULT_START) + r".*?" + re.escape(RESULT_END), block, body, flags=re.S)
    else:
        m = REPLY_HEADING_RE.search(body)
        if m:
            new_body = f"{body[: m.start()].rstrip()}\n\n{block}\n\n{body[m.start() :]}"
        else:
            new_body = f"{body.rstrip()}\n\n{block}\n"
    if include_reply_box and not REPLY_HEADING_RE.search(new_body):
        new_body = new_body.rstrip() + f"\n\n## Reply\n\n{REPLY_PLACEHOLDER}\n"
    return new_body


def _fire_ha(ha_url: str, ha_token: str, mode: str, payload: dict[str, Any]) -> bool:
    if not ha_url or not ha_token:
        return False
    headers = {"Authorization": f"Bearer {ha_token}", "Content-Type": "application/json"}
    base = ha_url.rstrip("/")
    if mode == "waiting":
        r = requests.post(f"{base}/api/events/hermes_input_needed", json=payload, headers=headers, timeout=10)
        return r.ok
    if mode == "resolved":
        r = requests.post(
            f"{base}/api/services/input_boolean/turn_off",
            json={"entity_id": "input_boolean.hermes_input_needed"},
            headers=headers,
            timeout=10,
        )
        return r.ok
    if mode == "notify":
        r = requests.post(f"{base}/api/events/hermes_response_complete", json=payload, headers=headers, timeout=10)
        return r.ok
    return False


def _format_doc_links(task: dict[str, Any], result_text: str) -> str:
    """Append canonical Obsidian wikilinks from task metadata if not already present."""
    raw_meta = task.get("metadata")
    if isinstance(raw_meta, str):
        try:
            raw_meta = json.loads(raw_meta)
        except Exception:
            raw_meta = {}
    if not isinstance(raw_meta, dict):
        return result_text

    links: list[str] = []
    for key, label in (("project_plan", "Project Plan"), ("changelog", "Changelog")):
        val = str(raw_meta.get(key) or "").strip()
        if not val:
            continue
        stem = Path(val).stem if ("/" in val or val.endswith(".md")) else val.strip("[]")
        if stem and f"[[{stem}" not in result_text:
            links.append(f"**{label}:** [[{stem}]]")
    if not links:
        return result_text
    header = " · ".join(links)
    return f"{header}\n\n{result_text}".strip() if result_text else header


def _extract_dep_tasks(data: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract parent/blocking dependency task summaries from a Kanban task response.

    Hermes returns `links: {"parents": [...], "children": [...]}` alongside
    `link_tasks` as a flat list of task dicts (not a dict keyed by "parents").
    Handle both shapes defensively.
    """
    raw_links = data.get("links")
    parent_ids = set(raw_links.get("parents") or []) if isinstance(raw_links, dict) else set()
    raw_link_tasks = data.get("link_tasks")
    if isinstance(raw_link_tasks, dict):
        return [d for d in (raw_link_tasks.get("parents") or []) if isinstance(d, dict)]
    if isinstance(raw_link_tasks, list):
        if parent_ids:
            return [d for d in raw_link_tasks if isinstance(d, dict) and d.get("id") in parent_ids]
        return [d for d in raw_link_tasks if isinstance(d, dict)]
    return []


def _summarize_blocked_children(
    api_url: str,
    headers: dict[str, str],
    dep_blocked: list[dict[str, Any]],
) -> str:
    """Build a compact Markdown bullet list explaining which child cards are blocked."""
    lines: list[str] = []
    for child in dep_blocked:
        cid = str(child.get("id") or "").strip()
        title = str(child.get("title") or cid).strip()
        detail = ""
        if cid:
            try:
                r = requests.get(f"{api_url}/api/plugins/kanban/tasks/{cid}", headers=headers, timeout=10)
                if r.ok:
                    cd = r.json()
                    ct = cd.get("task") or {}
                    detail = (
                        str(ct.get("latest_summary") or "").strip()
                        or str(ct.get("result") or "").strip()
                        or str(ct.get("last_failure_error") or "").strip()
                    )
                    if not detail:
                        c_comments = [
                            c for c in (cd.get("comments") or [])
                            if str(c.get("author") or "").strip().lower() not in {"swage", "user"}
                        ]
                        if c_comments:
                            detail = str(c_comments[-1].get("body") or "").strip().splitlines()[0]
            except Exception:
                pass
        if len(detail) > 240:
            detail = detail[:237].rstrip() + "..."
        bullet = f"- **`{cid}`** ({title})"
        if detail:
            bullet += f": {detail}"
        lines.append(bullet)
    if not lines:
        return ""
    return "**Blocked subtasks (unblock in Hermes):**\n" + "\n".join(lines)


def _load_state() -> dict[str, Any]:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"tasks": {}}


def _save_state(state: dict[str, Any]) -> None:
    _atomic_write(STATE_FILE, json.dumps(state, indent=2, sort_keys=True) + "\n")


def main(mode: str | None = None, event: dict[str, Any] | None = None) -> dict[str, Any]:
    secrets = _vault_read_secret("homelab/windmill-workflows/hermes")
    api_url = (secrets.get("hermes_api_url") or os.environ.get("HERMES_API_URL", "http://hermes.swage:9120")).rstrip("/")
    hermes_token = secrets["hermes_dashboard_token"]
    ha_url = secrets.get("ha_url", "")
    ha_token = secrets.get("ha_token", "")
    headers = {"Authorization": f"Bearer {hermes_token}"}

    out: dict[str, Any] = {"webhook_forwarded": False, "updated_notes": [], "ha_notified": []}

    # 1. Immediate HA pass-through when invoked as a Hermes agent hook webhook
    if mode in {"waiting", "resolved", "notify"}:
        out["webhook_forwarded"] = _fire_ha(ha_url, ha_token, mode, event or {"source": "hermes"})

    # 2. Reconcile linked Obsidian Queue notes against Hermes Kanban REST API
    if not QUEUE_DIR.exists():
        return out

    state = _load_state()
    tasks_state: dict[str, Any] = state.setdefault("tasks", {})
    dirty_state = False
    seen_ids: set[str] = set()
    scan_ok = True

    for path in sorted(QUEUE_DIR.glob("*.md")):
        if path.name.startswith((".", "_")) or path.name.lower() in {"readme.md", "template.md", "index.md"}:
            continue
        try:
            fm, body = _split_frontmatter(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            continue
        kanban_id = str(fm.get("kanban_id") or "").strip()
        if not kanban_id:
            continue
        seen_ids.add(kanban_id)

        try:
            resp = requests.get(f"{api_url}/api/plugins/kanban/tasks/{kanban_id}", headers=headers, timeout=15)
            if resp.status_code == 404:
                continue
            resp.raise_for_status()
        except Exception:
            scan_ok = False
            raise
        data = resp.json()
        task = data.get("task") or {}
        comments = data.get("comments") or []
        runs = data.get("runs") or []
        link_tasks = _extract_dep_tasks(data)

        raw_status = str(task.get("status") or "todo").lower()
        block_kind = str(task.get("block_kind") or "").lower()
        dep_total = len(link_tasks)
        dep_done = sum(1 for d in link_tasks if str(d.get("status") or "").lower() in {"done", "archived"})
        dep_blocked = [d for d in link_tasks if str(d.get("status") or "").lower() == "blocked"]
        dep_active = sum(
            1 for d in link_tasks
            if str(d.get("status") or "").lower() in {"running", "ready", "scheduled", "review"}
        )

        # Root cards parked waiting on child DAG workers display as `running` while active,
        # or `blocked` if nothing is actively progressing and at least one child is blocked.
        if raw_status == "todo" and (block_kind == "dependency" or dep_total > 0):
            note_status = "blocked" if (dep_blocked and dep_active == 0) else "running"
        else:
            note_status = KANBAN_TO_NOTE_STATUS.get(raw_status, raw_status)

        agent_comments = [
            c for c in comments if str(c.get("author") or "").strip().lower() not in {"swage", "user"}
        ]
        latest_comment = str(agent_comments[-1]["body"]).strip() if agent_comments else ""
        task_result = str(task.get("result") or "").strip() or str(task.get("latest_summary") or "").strip()
        if raw_status == "blocked" and latest_comment:
            result_text = f"**Reason:** {task_result}\n\n{latest_comment}" if (task_result and task_result not in latest_comment) else latest_comment
        else:
            result_text = (
                task_result
                or latest_comment
                or str(task.get("last_failure_error") or "").strip()
            )
        result_text = _format_doc_links(task, result_text)
        if dep_total > 0 and note_status in {"running", "blocked"}:
            blocked_suffix = f" ({len(dep_blocked)} blocked)" if dep_blocked else ""
            progress = f"Delegated subtasks: **{dep_done}/{dep_total}** completed{blocked_suffix}."
            blocked_details = _summarize_blocked_children(api_url, headers, dep_blocked) if dep_blocked else ""
            sections = [progress]
            if blocked_details:
                sections.append(blocked_details)
            if result_text:
                sections.append(result_text)
            result_text = "\n\n".join(sections).strip()

        run_info = f"runs: {len(runs)}"
        if dep_total > 0:
            run_info += f" · subtasks: {dep_done}/{dep_total}"
            if dep_blocked:
                run_info += f" ({len(dep_blocked)} blocked)"

        # NB: built-in hash() is salted per process (PYTHONHASHSEED), so a
        # fingerprint containing it never matches across scheduled runs and
        # dedup silently fails -> note rewritten every minute. Use sha256.
        fingerprint = f"{note_status}|{len(runs)}|{dep_done}/{dep_total}|{len(dep_blocked)}|{hashlib.sha256(result_text.encode()).hexdigest()[:16]}"
        prev = tasks_state.get(kanban_id) or {}
        prev_status = prev.get("status")

        if prev.get("fingerprint") != fingerprint or str(fm.get("status") or "").lower() != note_status:
            # Never clobber a user's freshly flipped `status: ready` before obsidian_to_kanban picks it up
            if str(fm.get("status") or "").lower() == "ready":
                continue
            # Never resurrect a disposable queue note if Swage deleted it during the API round-trip
            if not path.exists():
                seen_ids.discard(kanban_id)
                continue
            fm["status"] = note_status
            fm["updated"] = datetime.now().strftime("%Y-%m-%d %H:%M")
            include_reply = raw_status in {"review", "blocked"}
            new_body = _upsert_result_block(body, note_status, result_text, run_info, include_reply)
            _atomic_write(path, _render_note(fm, new_body))
            out["updated_notes"].append({"file": path.name, "kanban_id": kanban_id, "status": note_status})

            if prev_status != note_status and note_status in {"blocked", "review", "done"}:
                ha_mode = "waiting" if note_status == "blocked" else "notify"
                _fire_ha(
                    ha_url,
                    ha_token,
                    ha_mode,
                    {"source": "kanban", "status": note_status, "task_id": kanban_id, "title": task.get("title", path.stem)},
                )
                out["ha_notified"].append({"kanban_id": kanban_id, "mode": ha_mode})

            tasks_state[kanban_id] = {"status": note_status, "fingerprint": fingerprint}
            dirty_state = True

    # Prune bridge state for disposable queue notes Swage has deleted
    if scan_ok:
        pruned = [tid for tid in list(tasks_state.keys()) if tid not in seen_ids]
        for tid in pruned:
            tasks_state.pop(tid, None)
        if pruned:
            out["pruned_deleted"] = pruned
            dirty_state = True

    if dirty_state:
        _save_state(state)

    return out
