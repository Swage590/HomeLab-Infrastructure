# requirements:
# pyyaml
# requests
"""Windmill webhook + reconciliation script: Hermes Kanban <-> Obsidian & Home Assistant.

Triggered two ways:
  1. Instant webhook from Hermes `~/.hermes/agent-hooks/hermes-windmill-notify.sh`
     (passes `mode` = waiting|resolved|notify|kanban and `event` payload).
  2. Scheduled safety-net reconciliation (every 60s) to mirror status, transitive
     subtask progress, `## Hermes Result`, and two-way deletions between
     `/mnt/obsidian/Hermes Queue/` and Hermes Kanban.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import tempfile
import time
from collections import deque
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

import requests
import yaml

QUEUE_DIR = Path(os.environ.get("OBSIDIAN_QUEUE_DIR", "/mnt/obsidian/Hermes Queue"))
STATE_FILE = QUEUE_DIR / ".hermes-bridge-state.json"
STATE_LOCK_FILE = QUEUE_DIR / ".hermes-bridge-state.lock"
SENTINEL_FILES = ("README.md", "_Template - Hermes Task.md", "Hermes Queue Board.base")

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
        if norm.endswith("\n---"):
            end = len(norm) - 4
            body = ""
        else:
            return {}, norm
    else:
        body = norm[end + 5 :]
    parsed = yaml.safe_load(norm[4:end])
    return (parsed if isinstance(parsed, dict) else {}), body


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
        "scheduled": "⏱️ Scheduled / Parked",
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


def _collect_dag_subtasks(
    api_url: str,
    headers: dict[str, str],
    root_id: str,
    root_data: dict[str, Any],
) -> list[dict[str, Any]]:
    """Collect all prerequisite subtasks in a root card's DAG via transitive BFS.

    Even if the orchestrator only linked leaf stages to the root card (instead of
    every intermediate stage), walking transitive `parents` ensures accurate
    `dep_done/dep_total` counts, blocked-child detection, and Home Assistant alerts.
    Skips other Obsidian root cards (`idempotency_key` starting with `obsidian:`).
    """
    direct = _extract_dep_tasks(root_data)
    by_id: dict[str, dict[str, Any]] = {}
    queue: deque[str] = deque()

    for dep in direct:
        did = str(dep.get("id") or "").strip()
        if not did or did == root_id:
            continue
        if str(dep.get("idempotency_key") or "").startswith("obsidian:"):
            continue
        by_id[did] = dep
        queue.append(did)

    seen_fetched: set[str] = {root_id}
    while queue and len(seen_fetched) < 64:
        tid = queue.popleft()
        if tid in seen_fetched:
            continue
        seen_fetched.add(tid)
        try:
            resp = requests.get(f"{api_url}/api/plugins/kanban/tasks/{tid}", headers=headers, timeout=10)
            if not resp.ok:
                continue
            data = resp.json()
        except Exception:
            continue
        task = data.get("task") or {}
        if str(task.get("idempotency_key") or "").startswith("obsidian:"):
            by_id.pop(tid, None)
            continue
        if task.get("id"):
            by_id[tid] = task
        for parent in _extract_dep_tasks(data):
            pid = str(parent.get("id") or "").strip()
            if not pid or pid == root_id or pid in by_id:
                continue
            if str(parent.get("idempotency_key") or "").startswith("obsidian:"):
                continue
            by_id[pid] = parent
            queue.append(pid)

    return list(by_id.values())


def _is_escalated_triage(task: dict[str, Any]) -> bool:
    return (
        int(task.get("block_recurrences") or 0) > 0
        or int(task.get("consecutive_failures") or 0) > 0
        or task.get("started_at") is not None
        or bool(task.get("last_failure_error"))
        or bool(task.get("block_kind"))
    )


def _format_wake_ts(raw_ts: Any) -> str:
    try:
        epoch = int(raw_ts)
        if epoch > 0:
            return datetime.fromtimestamp(epoch).strftime("%Y-%m-%d %H:%M")
    except (TypeError, ValueError, OSError):
        pass
    return ""


def _summarize_blocked_children(
    api_url: str,
    headers: dict[str, str],
    dep_parked: list[dict[str, Any]],
) -> str:
    """Build a Markdown summary for blocked, escalated-triage, or scheduled subtasks.

    If a parked subtask has an agent comment containing a fenced code block (e.g. a
    copy-paste human checkpoint snippet), include that snippet directly so Swage can
    run it straight from Obsidian without digging into Hermes comments.
    """
    blocks: list[str] = []
    for child in dep_parked:
        cid = str(child.get("id") or "").strip()
        title = str(child.get("title") or cid).strip()
        st = str(child.get("status") or "").lower()
        wake = _format_wake_ts(child.get("scheduled_until")) if st == "scheduled" else ""
        status_tag = f"scheduled until {wake}" if wake else st
        detail = ""
        snippet_comment = ""
        if cid:
            try:
                r = requests.get(f"{api_url}/api/plugins/kanban/tasks/{cid}", headers=headers, timeout=10)
                if r.ok:
                    cd = r.json()
                    ct = cd.get("task") or {}
                    if not wake and st == "scheduled":
                        wake = _format_wake_ts(ct.get("scheduled_until"))
                        if wake:
                            status_tag = f"scheduled until {wake}"
                    detail = (
                        str(ct.get("latest_summary") or "").strip()
                        or str(ct.get("result") or "").strip()
                        or str(ct.get("last_failure_error") or "").strip()
                    )
                    c_comments = [
                        c for c in (cd.get("comments") or [])
                        if str(c.get("author") or "").strip().lower() not in {"swage", "user"}
                    ]
                    # Prefer the newest agent comment containing a fenced code block (copy-paste checkpoint)
                    for c in reversed(c_comments):
                        cbody = str(c.get("body") or "").strip()
                        if "```" in cbody:
                            snippet_comment = cbody
                            break
                    if not detail and c_comments:
                        detail = str(c_comments[-1].get("body") or "").strip().splitlines()[0]
            except Exception:
                pass
        if len(detail) > 1000:
            detail = detail[:997].rstrip() + "..."
        bullet = f"- **`{cid}`** ({title} — *{status_tag}*)"
        if detail:
            bullet += f": {detail}"
        if snippet_comment:
            if len(snippet_comment) > 3500:
                snippet_comment = snippet_comment[:3497].rstrip() + "\n..."
            bullet += f"\n\n{snippet_comment}"
        blocks.append(bullet)
    if not blocks:
        return ""
    if len(blocks) == 1:
        heading = "**Subtask waiting for action (write under `## Reply` and set `status: ready` to unblock):**"
    else:
        heading = "**Subtasks waiting for action (mention task ID(s) like `t_xxxxxxxx` under `## Reply` and set `status: ready`, or unblock in Hermes):**"
    return f"{heading}\n" + "\n\n".join(blocks)


@contextmanager
def _state_lock() -> Iterator[None]:
    fh = None
    try:
        fh = open(STATE_LOCK_FILE, "a+", encoding="utf-8")
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        except OSError:
            pass
        yield
    finally:
        if fh is not None:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
            fh.close()


def _load_state() -> dict[str, Any]:
    with _state_lock():
        if STATE_FILE.exists():
            try:
                loaded = json.loads(STATE_FILE.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    return loaded
            except Exception:
                pass
    return {"tasks": {}}


def _commit_state_changes(updates: dict[str, Any], removals: set[str]) -> None:
    """Merge only this run's task updates/removals under lock so concurrent creates are preserved."""
    if not updates and not removals:
        return
    with _state_lock():
        state: dict[str, Any] = {"tasks": {}}
        if STATE_FILE.exists():
            try:
                loaded = json.loads(STATE_FILE.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    state = loaded
            except Exception:
                pass
        tasks = state.setdefault("tasks", {})
        for tid, val in updates.items():
            tasks[tid] = val
        for tid in removals:
            tasks.pop(tid, None)
        _atomic_write(STATE_FILE, json.dumps(state, indent=2, sort_keys=True) + "\n")


def _queue_mount_healthy() -> bool:
    """Guard against CephFS mount hiccups appearing as an empty queue directory."""
    return QUEUE_DIR.is_dir() and any((QUEUE_DIR / name).is_file() for name in SENTINEL_FILES)


def _scan_queue_kanban_ids() -> set[str]:
    ids: set[str] = set()
    for path in QUEUE_DIR.glob("*.md"):
        if path.name.startswith((".", "_")) or path.name.lower() in {"readme.md", "template.md", "index.md"}:
            continue
        try:
            fm, _ = _split_frontmatter(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            continue
        kid = str(fm.get("kanban_id") or "").strip()
        if kid:
            ids.add(kid)
    return ids


def _collect_cascade_delete_order(
    api_url: str,
    headers: dict[str, str],
    root_id: str,
    protected_ids: set[str],
) -> list[tuple[str, str]]:
    """Build a safe deletion list (root + exclusive delegated subtasks) ordered children-before-parents.

    In Hermes Kanban DAGs, delegated subtasks created by `kanban-orchestrator` are
    stored as transitive `parents` (prerequisites) of the root card. Walking upward
    and pruning any node with a child outside the deletion set guarantees we never
    delete another Obsidian card or a prerequisite shared with another active root.
    Ordering children-before-parents prevents `recompute_ready()` from dispatching
    downstream subtasks mid-cascade.
    """
    graph: dict[str, dict[str, Any]] = {}
    queue: deque[str] = deque([root_id])

    while queue:
        tid = queue.popleft()
        if tid in graph:
            continue
        resp = requests.get(f"{api_url}/api/plugins/kanban/tasks/{tid}", headers=headers, timeout=15)
        if resp.status_code == 404:
            continue
        resp.raise_for_status()
        data = resp.json()
        task = data.get("task") or {}
        links = data.get("links") or {}
        idem = str(task.get("idempotency_key") or "").strip()
        is_obsidian = idem.startswith("obsidian:")
        if tid != root_id and (tid in protected_ids or is_obsidian):
            continue
        parents = {str(p) for p in (links.get("parents") or []) if p}
        children = {str(c) for c in (links.get("children") or []) if c}
        graph[tid] = {
            "status": str(task.get("status") or "").lower(),
            "parents": parents,
            "children": children,
        }
        for p in parents:
            if p not in graph:
                queue.append(p)

    if root_id not in graph:
        return []

    # Fixed-point prune: keep only subtasks whose children all live inside the deletion set
    candidates = set(graph.keys())
    changed = True
    while changed:
        changed = False
        for tid in list(candidates):
            if tid == root_id:
                continue
            if any(c not in candidates for c in graph[tid]["children"]):
                candidates.discard(tid)
                changed = True

    # Topological order: children before parents (root first, prerequisites last)
    remaining_children: dict[str, int] = {
        tid: sum(1 for c in graph[tid]["children"] if c in candidates)
        for tid in candidates
    }
    ready: deque[str] = deque()
    if remaining_children.get(root_id, 0) == 0:
        ready.append(root_id)
    for tid in sorted(candidates):
        if tid != root_id and remaining_children[tid] == 0:
            ready.append(tid)

    ordered: list[str] = []
    seen_order: set[str] = set()
    while ready:
        tid = ready.popleft()
        if tid in seen_order:
            continue
        seen_order.add(tid)
        ordered.append(tid)
        for p in graph[tid]["parents"]:
            if p in candidates and p not in seen_order:
                remaining_children[p] -= 1
                if remaining_children[p] <= 0:
                    ready.append(p)
    for tid in sorted(candidates - seen_order):
        ordered.append(tid)

    return [(tid, graph[tid]["status"]) for tid in ordered]


def _reclaim_and_delete_cascade(
    api_url: str,
    headers: dict[str, str],
    root_id: str,
    protected_ids: set[str],
) -> tuple[list[str], list[str]]:
    """Stop any active workers and delete root + exclusive subtasks from Hermes Kanban."""
    targets = _collect_cascade_delete_order(api_url, headers, root_id, protected_ids)
    reclaimed: list[str] = []
    deleted: list[str] = []

    for tid, status in targets:
        if status == "running":
            r = requests.post(
                f"{api_url}/api/plugins/kanban/tasks/{tid}/reclaim",
                json={"reason": "deleted from Obsidian Hermes Queue"},
                headers=headers,
                timeout=15,
            )
            if r.ok:
                reclaimed.append(tid)
            elif r.status_code not in (404, 409):
                r.raise_for_status()

    for tid, _ in targets:
        d = requests.delete(f"{api_url}/api/plugins/kanban/tasks/{tid}", headers=headers, timeout=15)
        if d.ok:
            deleted.append(tid)
        elif d.status_code != 404:
            d.raise_for_status()

    return deleted, reclaimed


def main(mode: str | None = None, event: dict[str, Any] | None = None) -> dict[str, Any]:
    secrets = _vault_read_secret("homelab/windmill-workflows/hermes")
    api_url = (secrets.get("hermes_api_url") or os.environ.get("HERMES_API_URL", "http://hermes.swage:9120")).rstrip("/")
    hermes_token = secrets["hermes_dashboard_token"]
    ha_url = secrets.get("ha_url", "")
    ha_token = secrets.get("ha_token", "")
    headers = {"Authorization": f"Bearer {hermes_token}", "Content-Type": "application/json"}

    out: dict[str, Any] = {
        "webhook_forwarded": False,
        "updated_notes": [],
        "deleted_notes": [],
        "deleted_kanban": [],
        "ha_notified": [],
    }

    # 1. Immediate HA pass-through when invoked as a Hermes agent hook webhook
    if mode in {"waiting", "resolved", "notify"}:
        out["webhook_forwarded"] = _fire_ha(ha_url, ha_token, mode, event or {"source": "hermes"})

    # 2. Reconcile linked Obsidian Queue notes against Hermes Kanban REST API
    if not QUEUE_DIR.exists():
        return out

    state = _load_state()
    tasks_state: dict[str, Any] = state.setdefault("tasks", {})
    state_updates: dict[str, Any] = {}
    state_removals: set[str] = set()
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
                # Two-way delete: card was deleted in Hermes Kanban -> remove Obsidian Queue note
                # (unless the user explicitly flipped it to `status: ready` to recreate).
                if str(fm.get("status") or "").strip().lower() != "ready":
                    try:
                        path.unlink()
                        out["deleted_notes"].append({"file": path.name, "kanban_id": kanban_id})
                    except FileNotFoundError:
                        pass
                    seen_ids.discard(kanban_id)
                    if kanban_id in tasks_state:
                        state_removals.add(kanban_id)
                continue
            resp.raise_for_status()
        except Exception:
            scan_ok = False
            raise
        data = resp.json()
        task = data.get("task") or {}
        comments = data.get("comments") or []
        runs = data.get("runs") or []
        link_tasks = _collect_dag_subtasks(api_url, headers, kanban_id, data)

        raw_status = str(task.get("status") or "todo").lower()
        block_kind = str(task.get("block_kind") or "").lower()
        dep_total = len(link_tasks)
        dep_done = sum(1 for d in link_tasks if str(d.get("status") or "").lower() in {"done", "archived"})
        dep_blocked = [
            d for d in link_tasks
            if str(d.get("status") or "").lower() == "blocked"
            or (str(d.get("status") or "").lower() == "triage" and _is_escalated_triage(d))
        ]
        dep_scheduled = [d for d in link_tasks if str(d.get("status") or "").lower() == "scheduled"]
        dep_parked = dep_blocked + dep_scheduled
        dep_blocked_ids = sorted(str(d.get("id") or "").strip() for d in dep_blocked if d.get("id"))
        dep_parked_ids = sorted(str(d.get("id") or "").strip() for d in dep_parked if d.get("id"))
        dep_active = sum(
            1 for d in link_tasks
            if str(d.get("status") or "").lower() in {"running", "ready", "review"}
        )

        # Root cards parked waiting on child DAG workers display as `running` while active,
        # `blocked` if nothing is active and any child is blocked/escalated, or `scheduled`
        # if nothing is active and a child is parked on a wake timer.
        if raw_status == "todo" and (block_kind == "dependency" or dep_total > 0):
            if dep_blocked and dep_active == 0:
                note_status = "blocked"
            elif dep_scheduled and dep_active == 0:
                note_status = "scheduled"
            else:
                note_status = "running"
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
        if dep_total > 0 and note_status in {"running", "blocked", "scheduled"}:
            status_bits: list[str] = []
            if dep_blocked:
                status_bits.append(f"{len(dep_blocked)} blocked")
            if dep_scheduled:
                status_bits.append(f"{len(dep_scheduled)} scheduled")
            suffix = f" ({', '.join(status_bits)})" if status_bits else ""
            progress = f"Delegated subtasks: **{dep_done}/{dep_total}** completed{suffix}."
            parked_details = _summarize_blocked_children(api_url, headers, dep_parked) if dep_parked else ""
            sections = [progress]
            if parked_details:
                sections.append(parked_details)
            if result_text:
                sections.append(result_text)
            result_text = "\n\n".join(sections).strip()

        run_info = f"runs: {len(runs)}"
        if dep_total > 0:
            run_info += f" · subtasks: {dep_done}/{dep_total}"
            if dep_blocked:
                run_info += f" ({len(dep_blocked)} blocked)"
            elif dep_scheduled:
                run_info += f" ({len(dep_scheduled)} scheduled)"

        # NB: built-in hash() is salted per process (PYTHONHASHSEED), so a
        # fingerprint containing it never matches across scheduled runs and
        # dedup silently fails -> note rewritten every minute. Use sha256.
        fingerprint = f"{note_status}|{len(runs)}|{dep_done}/{dep_total}|{','.join(dep_parked_ids)}|{hashlib.sha256(result_text.encode()).hexdigest()[:16]}"
        prev = tasks_state.get(kanban_id) or {}
        prev_status = prev.get("status")
        prev_blocked_ids = set(prev.get("blocked_ids") or [])
        newly_blocked_ids = [bid for bid in dep_blocked_ids if bid not in prev_blocked_ids]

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
            # Render ## Reply whenever the root or ANY subtask is blocked/scheduled/in-review so
            # human checkpoints can be answered immediately from Obsidian.
            include_reply = raw_status in {"review", "blocked"} or note_status in {"blocked", "scheduled"} or bool(dep_parked_ids)
            new_body = _upsert_result_block(body, note_status, result_text, run_info, include_reply)
            _atomic_write(path, _render_note(fm, new_body))
            out["updated_notes"].append({"file": path.name, "kanban_id": kanban_id, "status": note_status})

            if newly_blocked_ids:
                _fire_ha(
                    ha_url,
                    ha_token,
                    "waiting",
                    {
                        "source": "kanban",
                        "status": "blocked",
                        "task_id": kanban_id,
                        "blocked_subtasks": newly_blocked_ids,
                        "title": task.get("title", path.stem),
                    },
                )
                out["ha_notified"].append({"kanban_id": kanban_id, "mode": "waiting", "blocked_subtasks": newly_blocked_ids})
            elif prev_status != note_status and note_status in {"blocked", "review", "done"}:
                ha_mode = "waiting" if note_status == "blocked" else "notify"
                _fire_ha(
                    ha_url,
                    ha_token,
                    ha_mode,
                    {"source": "kanban", "status": note_status, "task_id": kanban_id, "title": task.get("title", path.stem)},
                )
                out["ha_notified"].append({"kanban_id": kanban_id, "mode": ha_mode})

            state_updates[kanban_id] = {
                "status": note_status,
                "blocked_ids": dep_blocked_ids,
                "fingerprint": fingerprint,
            }
        elif kanban_id not in tasks_state:
            # Ensure pre-existing linked notes are tracked so future Obsidian deletions cascade
            state_updates[kanban_id] = {
                "status": note_status,
                "blocked_ids": dep_blocked_ids,
                "fingerprint": fingerprint,
            }

    # Two-way delete (Obsidian -> Kanban): if a tracked queue note was deleted from Obsidian,
    # reclaim active workers and cascade-delete the root card + exclusive delegated subtasks.
    if scan_ok:
        if not _queue_mount_healthy():
            out["mount_sentinel_missing"] = True
        else:
            missing = [
                tid for tid in list(tasks_state.keys())
                if tid not in seen_ids and tid not in state_removals
            ]
            if missing:
                # Brief re-check to avoid acting on a non-atomic file replace mid-sync
                time.sleep(0.5)
                if _queue_mount_healthy():
                    refreshed_ids = _scan_queue_kanban_ids()
                    seen_ids |= refreshed_ids
                    confirmed_missing = [tid for tid in missing if tid not in refreshed_ids]
                    for tid in confirmed_missing:
                        try:
                            deleted_ids, reclaimed_ids = _reclaim_and_delete_cascade(
                                api_url, headers, tid, protected_ids=seen_ids,
                            )
                            out["deleted_kanban"].append({
                                "root_id": tid,
                                "deleted_ids": deleted_ids,
                                "reclaimed_ids": reclaimed_ids,
                            })
                            state_removals.add(tid)
                            state_removals.update(deleted_ids)
                        except Exception as exc:
                            out.setdefault("delete_errors", []).append({"kanban_id": tid, "error": str(exc)})
                else:
                    out["mount_sentinel_missing"] = True

    _commit_state_changes(state_updates, state_removals)

    return out
