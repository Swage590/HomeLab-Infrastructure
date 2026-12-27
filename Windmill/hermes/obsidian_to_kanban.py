# requirements:
# pyyaml
# requests
"""Windmill scheduled script: Obsidian Queue -> Hermes Kanban intake.

Schedule: every 20s (`0,20,40 * * * * *` in Windmill 6-field cron).

Reads Markdown task notes in `/mnt/obsidian/Hermes Queue/` with YAML frontmatter
`status: ready` (after a short mtime settle window so `ob sync` never triggers
mid-edit) and creates or resumes cards via Hermes's Kanban REST API
(`http://hermes.swage:9120/api/plugins/kanban/...`).

Also auto-promotes Webapp/CLI `triage` cards to `ready` assigned to
`kanban-orchestrator`.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

import requests
import yaml

QUEUE_DIR = Path(os.environ.get("OBSIDIAN_QUEUE_DIR", "/mnt/obsidian/Hermes Queue"))
STATE_FILE = QUEUE_DIR / ".hermes-bridge-state.json"
STATE_LOCK_FILE = QUEUE_DIR / ".hermes-bridge-state.lock"
SETTLE_SECONDS = float(os.environ.get("BRIDGE_SETTLE_SECONDS", "2"))
ORCHESTRATOR_PROFILE = "kanban-orchestrator"
REVIEWER_PROFILE = "kanban-reviewer"
LOCAL_WORKER_PROFILE = "local-pool"
DEFAULT_MAX_RUNTIME_SECONDS = 3600

RESULT_START = "<!-- hermes-result:start -->"
RESULT_END = "<!-- hermes-result:end -->"
REPLY_HEADING_RE = re.compile(r"(?m)^##\s+Reply\s*$")
REPLY_PLACEHOLDER = "<!-- Write your follow-up or approval below, then set status: ready -->"

REPO_ALIASES: dict[str, tuple[str, str]] = {
    "homelab": ("dir", "/home/swage/HomeLab-Infrastructure"),
    "homelab-infrastructure": ("dir", "/home/swage/HomeLab-Infrastructure"),
    "flux": ("dir", "/home/swage/Kubernetes-Flux"),
    "kubernetes-flux": ("dir", "/home/swage/Kubernetes-Flux"),
    "k8s": ("dir", "/home/swage/Kubernetes-Flux"),
    "hermes": ("dir", "/home/swage/hermes-homelab"),
    "hermes-homelab": ("dir", "/home/swage/hermes-homelab"),
    "home": ("dir", "/home/swage"),
    "default": ("dir", "/home/swage"),
}

MODEL_ALIASES: dict[str, tuple[str | None, str | None]] = {
    "orchestrator": (None, None),
    "local": (None, None),
    "qwen": (None, None),
    "qwen4": (None, None),
    "qwen4-35b-a3b": (None, None),
    "neon": ("gemini-4-neon", "gemini"),
    "gemini-pro": ("gemini-4-neon", "gemini"),
    "gemini-4-neon": ("gemini-4-neon", "gemini"),
    "hydrogen": ("gemini-4-hydrogen", "gemini"),
    "gemini": ("gemini-4-hydrogen", "gemini"),
    "gemini-4-hydrogen": ("gemini-4-hydrogen", "gemini"),
    "carbon": ("gemini-4-carbon", "gemini"),
    "gemini-heavy": ("gemini-4-carbon", "gemini"),
    "gemini-4-carbon": ("gemini-4-carbon", "gemini"),
    "flash": ("gemini-3.8-flash", "gemini"),
    "gemini-flash": ("gemini-3.8-flash", "gemini"),
    "gemini-3.8-flash": ("gemini-3.8-flash", "gemini"),
}

AUTONOMOUS_FOOTER = """

---
*Autonomous Kanban Queue Note Rules:*
- Follow all mandatory safety rules in `.hermes.md` and `homelab-ops`.
- **Obsidian Documentation Hygiene (Ephemeral Queue):** `/mnt/obsidian/Hermes Queue/` task notes and Kanban comments are strictly disposable and may be deleted at any time — never keep long-standing documentation only in a queue note or Kanban comment, and never link to `Hermes Queue/` notes from permanent docs. Write any new or updated project plan directly via file tools (never `obsidian_memory_save`) to `/mnt/obsidian/Home Lab🖥️/Projects/<Project Name>.md` (and list it in `/mnt/obsidian/Home Lab🖥️/Homelab Index.md`), and log completed work in `/mnt/obsidian/Change Logs/YYYY-MM — Homelab Changelog.md` (or dedicated archive/incident notes under `/mnt/obsidian/Change Logs/`). Put only concise summaries, numbered decisions needed, and `[[wikilinks]]` to those canonical notes in Kanban comments/results.
- **Before Swage approves a master execution plan:** stay strictly read-only on git repos and infrastructure (Obsidian plan writes under `/mnt/obsidian/Home Lab🖥️/Projects/` are allowed). Survey live state, write the proposed project plan to `Home Lab🖥️/Projects/` if warranted, post a concise summary + `[[Project Plan]]` link + numbered design decisions via `kanban_comment`, and call `kanban_block(kind="needs_input")`. Never block on interactive `clarify` prompts.
- **After Swage approves the master execution plan in comments:** all scoped actions in that approved plan (opening and merging PRs to `main`, live `terraform apply`, live `ansible-playbook`, Flux reconciliation, and live verification) are authorized. Decompose into `local-pool` child cards with explicit Approved Execution Plan Authority so `local-pool` implements, auto-reviews via `sdlc-review`, merges/applies, and completes all phases end-to-end without pausing for per-PR sign-off. On closeout, update the project plan in `Home Lab🖥️/Projects/` and write the permanent changelog entry in `Change Logs/`. Only pause via `kanban_block(kind="needs_input")` for unexpected blockers, unapproved destructive drift, or genuine out-of-scope decisions.
"""


def _vault_read_secret(kv_subpath: str) -> dict[str, Any]:
    """Authenticate to Vault via Kubernetes ServiceAccount JWT and read KV v2."""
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


def _hermes_headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }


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


def _record_state_task(kanban_id: str, status: str) -> None:
    """Register a newly created/resumed task in bridge state so rapid Obsidian deletions are tracked."""
    if not kanban_id or not QUEUE_DIR.is_dir():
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
        if kanban_id not in tasks:
            tasks[kanban_id] = {"status": status, "fingerprint": ""}
            _atomic_write(STATE_FILE, json.dumps(state, indent=2, sort_keys=True) + "\n")


def _is_queue_note(path: Path) -> bool:
    return (
        path.is_file()
        and path.suffix.lower() == ".md"
        and not path.name.startswith((".", "_"))
        and path.name.lower() not in {"readme.md", "template.md", "index.md"}
    )


def _extract_title(path: Path, body: str) -> str:
    for line in body.splitlines():
        m = re.match(r"^#\s+(.+?)\s*$", line)
        if m:
            return m.group(1).strip()
    return path.stem


def _strip_managed_sections(body: str) -> str:
    cleaned = re.sub(re.escape(RESULT_START) + r".*?" + re.escape(RESULT_END), "", body, flags=re.S)
    m = REPLY_HEADING_RE.search(cleaned)
    if m:
        cleaned = cleaned[: m.start()]
    return cleaned.strip()


def _extract_and_consume_reply(body: str, target_id: str | None = None) -> tuple[str, str]:
    matches = list(REPLY_HEADING_RE.finditer(body))
    if not matches:
        return "", body
    last = matches[-1]
    visible = re.sub(r"<!--.*?-->", "", body[last.end() :], flags=re.S).strip()
    if not visible:
        return "", body
    ts = datetime.now().strftime("%Y-%m-%d %H:%M")
    target_suffix = f" → {target_id}" if target_id else ""
    archived = body[: last.start()].rstrip() + f"\n\n### Sent Reply ({ts}{target_suffix})\n\n{visible}\n"
    return visible, archived


def _prepend_routing_notice(body: str, notice: str) -> str:
    """Insert a visible warning notice inside the managed Hermes Result block (or before ## Reply)."""
    callout = f"> [!warning] {notice}"
    if RESULT_START in body and RESULT_END in body:
        m = re.search(re.escape(RESULT_START) + r"(.*?)" + re.escape(RESULT_END), body, flags=re.S)
        if m:
            inner = m.group(1)
            # Replace any prior routing warning so retries don't stack duplicates
            inner = re.sub(r"\n*> \[!warning\] Reply not routed:.*?\n+", "\n\n", inner)
            updated_inner = f"\n{callout}\n{inner.lstrip(chr(10))}"
            return body[: m.start()] + RESULT_START + updated_inner + RESULT_END + body[m.end() :]
    m_reply = REPLY_HEADING_RE.search(body)
    if m_reply:
        return f"{body[: m_reply.start()].rstrip()}\n\n{callout}\n\n{body[m_reply.start() :]}"
    return f"{body.rstrip()}\n\n{callout}\n"


def _extract_dep_tasks(data: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract parent/blocking dependency task summaries from a Kanban task response."""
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


def _is_escalated_triage(task: dict[str, Any]) -> bool:
    """True if a `triage` card was escalated by block_loop_detected / prior runs (not a fresh intake)."""
    return (
        int(task.get("block_recurrences") or 0) > 0
        or int(task.get("consecutive_failures") or 0) > 0
        or task.get("started_at") is not None
        or bool(task.get("last_failure_error"))
        or bool(task.get("block_kind"))
    )


def _is_parked_subtask(task: dict[str, Any]) -> bool:
    status = str(task.get("status") or "").lower()
    if status == "blocked":
        return True
    if status == "triage" and _is_escalated_triage(task):
        return True
    return False


def _find_blocked_subtasks(
    api_url: str,
    headers: dict[str, str],
    root_id: str,
    root_data: dict[str, Any],
) -> list[dict[str, Any]]:
    """Return blocked, escalated-triage, or scheduled prerequisite subtasks (transitive BFS)."""
    direct = _extract_dep_tasks(root_data)
    blocked = [d for d in direct if _is_parked_subtask(d) and d.get("id")]
    if blocked:
        return blocked

    # Transitive BFS across multi-hop DAGs; collect blocked/escalated first, and scheduled as fallback.
    seen: set[str] = {root_id}
    queue: list[str] = [str(d["id"]) for d in direct if d.get("id")]
    found_blocked: list[dict[str, Any]] = []
    found_scheduled: list[dict[str, Any]] = []
    has_active = False
    while queue:
        tid = queue.pop(0)
        if tid in seen:
            continue
        seen.add(tid)
        resp = requests.get(f"{api_url}/api/plugins/kanban/tasks/{tid}", headers=headers, timeout=15)
        if not resp.ok:
            continue
        data = resp.json()
        task = data.get("task") or {}
        if str(task.get("idempotency_key") or "").startswith("obsidian:"):
            continue
        st = str(task.get("status") or "").lower()
        if st in {"running", "ready", "review"}:
            has_active = True
        if _is_parked_subtask(task):
            found_blocked.append(task)
            continue
        if st == "scheduled":
            found_scheduled.append(task)
            continue
        for dep in _extract_dep_tasks(data):
            dep_id = str(dep.get("id") or "").strip()
            if dep_id and dep_id not in seen:
                queue.append(dep_id)
    if found_blocked:
        return found_blocked
    if found_scheduled and not has_active:
        return found_scheduled
    return []


def _select_blocked_targets(
    blocked_subtasks: list[dict[str, Any]],
    reply_text: str,
) -> list[str]:
    """Pick which blocked subtask(s) a parent-note reply should unblock.

    - 1 blocked subtask -> route unconditionally to it.
    - >1 blocked subtasks -> route to any blocked ID(s) explicitly named in the reply.
    """
    ids = [str(d.get("id") or "").strip() for d in blocked_subtasks if d.get("id")]
    if len(ids) == 1:
        return ids
    if len(ids) > 1 and reply_text:
        mentioned = [tid for tid in ids if re.search(rf"\b{re.escape(tid)}\b", reply_text)]
        if mentioned:
            return mentioned
    return []


def _parse_runtime_seconds(raw: Any) -> int:
    if raw is None:
        return DEFAULT_MAX_RUNTIME_SECONDS
    s = str(raw).strip().lower()
    if s.isdigit():
        return int(s)
    m = re.match(r"^(\d+)\s*([smh])$", s)
    if not m:
        return DEFAULT_MAX_RUNTIME_SECONDS
    val, unit = int(m.group(1)), m.group(2)
    return val * {"s": 1, "m": 60, "h": 3600}[unit]


def _resolve_workspace(fm: dict[str, Any]) -> tuple[str | None, str | None]:
    raw = str(fm.get("workspace") or fm.get("repo") or "").strip()
    if not raw:
        return "dir", "/home/swage"
    if raw.lower() in REPO_ALIASES:
        return REPO_ALIASES[raw.lower()]
    if raw.startswith("dir:"):
        return "dir", raw[4:]
    if raw.startswith("worktree:"):
        return "worktree", raw[9:]
    if raw in {"scratch", "worktree"}:
        return raw, None
    if raw.startswith("/"):
        return "dir", raw
    return "dir", "/home/swage"


def _resolve_assignee(fm: dict[str, Any]) -> str:
    explicit = str(fm.get("assignee") or "").strip()
    if explicit:
        return explicit
    raw_model = str(fm.get("model") or "").strip().lower()
    if raw_model in {"local", "qwen", "qwen4", "qwen4-35b-a3b"}:
        return LOCAL_WORKER_PROFILE
    return ORCHESTRATOR_PROFILE


def _resolve_model(fm: dict[str, Any]) -> tuple[str | None, str | None]:
    raw_model = str(fm.get("model") or "").strip()
    raw_provider = str(fm.get("provider") or "").strip() or None
    if not raw_model:
        return None, None
    if raw_model.lower() in MODEL_ALIASES:
        return MODEL_ALIASES[raw_model.lower()]
    return raw_model, raw_provider


def _resolve_skills(fm: dict[str, Any]) -> list[str] | None:
    raw = fm.get("skills")
    if not raw:
        return None
    if isinstance(raw, list):
        return [str(s).strip() for s in raw if str(s).strip()] or None
    return [s.strip() for s in str(raw).split(",") if s.strip()] or None


def main(auto_promote_triage: bool = True) -> dict[str, Any]:
    secrets = _vault_read_secret("homelab/windmill-workflows/hermes")
    api_url = (secrets.get("hermes_api_url") or os.environ.get("HERMES_API_URL", "http://hermes.swage:9120")).rstrip("/")
    token = secrets["hermes_dashboard_token"]
    headers = _hermes_headers(token)

    summary: dict[str, Any] = {"created": [], "resumed": [], "promoted_triage": [], "skipped": []}
    now = time.time()

    if QUEUE_DIR.exists():
        notes: list[tuple[float, Path]] = []
        for p in QUEUE_DIR.iterdir():
            try:
                if _is_queue_note(p):
                    notes.append((p.stat().st_mtime, p))
            except FileNotFoundError:
                continue
        notes.sort(key=lambda item: item[0])
        for _, path in notes:
            try:
                st = path.stat()
                if (now - st.st_mtime) < SETTLE_SECONDS:
                    continue
                fm, body = _split_frontmatter(path.read_text(encoding="utf-8"))
                status = str(fm.get("status") or "").strip().lower()
                if status != "ready":
                    continue

                kanban_id = str(fm.get("kanban_id") or "").strip()
                existing_data: dict[str, Any] | None = None
                if kanban_id:
                    check = requests.get(f"{api_url}/api/plugins/kanban/tasks/{kanban_id}", headers=headers, timeout=15)
                    if check.status_code == 404:
                        summary["skipped"].append({"file": path.name, "reason": f"stale kanban_id {kanban_id}; recreating"})
                        kanban_id = ""
                    else:
                        check.raise_for_status()
                        existing_data = check.json()

                if not kanban_id:
                    ws_kind, ws_path = _resolve_workspace(fm)
                    model_ov, prov_ov = _resolve_model(fm)
                    title = _extract_title(path, body)
                    # Hash stable note identity (filename + title) instead of st_ctime, which
                    # changes across CephFS atomic replaces / chmods and could mint duplicates.
                    idem_key = "obsidian:" + hashlib.sha256(f"{path.name}:{title.strip().lower()}".encode()).hexdigest()[:16]
                    payload: dict[str, Any] = {
                        "title": title,
                        "body": _strip_managed_sections(body) + AUTONOMOUS_FOOTER,
                        "assignee": _resolve_assignee(fm),
                        "priority": int(fm.get("priority") or 0),
                        "workspace_kind": ws_kind,
                        "workspace_path": ws_path,
                        "triage": bool(fm.get("triage", False)),
                        "idempotency_key": idem_key,
                        "max_runtime_seconds": _parse_runtime_seconds(fm.get("max_runtime")),
                        "skills": _resolve_skills(fm),
                        "goal_mode": bool(fm.get("goal", False)),
                        "goal_max_turns": fm.get("goal_max_turns"),
                        "model_override": model_ov,
                        "provider_override": prov_ov,
                    }
                    resp = requests.post(f"{api_url}/api/plugins/kanban/tasks", json=payload, headers=headers, timeout=20)
                    resp.raise_for_status()
                    created = resp.json()
                    new_id = created.get("id") or (created.get("task") or {}).get("id")
                    if not path.exists():
                        card_deleted = False
                        if new_id:
                            try:
                                d = requests.delete(f"{api_url}/api/plugins/kanban/tasks/{new_id}", headers=headers, timeout=15)
                                card_deleted = d.ok or d.status_code == 404
                            except Exception:
                                pass
                        summary["created"].append({"file": path.name, "kanban_id": new_id, "note_deleted": True, "card_deleted": card_deleted})
                        continue
                    fm["kanban_id"] = new_id
                    fm["status"] = "queued"
                    fm["updated"] = datetime.now().strftime("%Y-%m-%d %H:%M")
                    _atomic_write(path, _render_note(fm, body))
                    if new_id:
                        _record_state_task(new_id, "queued")
                    summary["created"].append({"file": path.name, "kanban_id": new_id})
                else:
                    existing_task = (existing_data or {}).get("task") or {}
                    raw_status = str(existing_task.get("status") or "").lower()
                    block_kind = str(existing_task.get("block_kind") or "").lower()
                    dep_tasks = _extract_dep_tasks(existing_data or {})
                    is_dep_parent = raw_status == "todo" and (block_kind == "dependency" or len(dep_tasks) > 0)

                    if is_dep_parent:
                        blocked_subtasks = _find_blocked_subtasks(api_url, headers, kanban_id, existing_data or {})
                        reply_preview, _ = _extract_and_consume_reply(body)
                        targets = _select_blocked_targets(blocked_subtasks, reply_preview)
                        if not targets:
                            if len(blocked_subtasks) > 1:
                                ids_str = ", ".join(str(d.get("id")) for d in blocked_subtasks if d.get("id"))
                                notice = (
                                    f"Reply not routed: multiple blocked subtasks ({ids_str}) — "
                                    f"mention the target task ID(s) under `## Reply` and set `status: ready` again."
                                )
                                if path.exists():
                                    fm["status"] = "blocked"
                                    fm["updated"] = datetime.now().strftime("%Y-%m-%d %H:%M")
                                    _atomic_write(path, _render_note(fm, _prepend_routing_notice(body, notice)))
                                    _record_state_task(kanban_id, "blocked")
                                summary["skipped"].append({"file": path.name, "kanban_id": kanban_id, "reason": notice})
                                continue

                            # Zero blocked subtasks: the DAG is actively running/scheduled.
                            # Post any user reply onto the root card so it isn't lost, and unfreeze
                            # the note back to `running` so kanban_to_obsidian_and_ha keeps syncing.
                            reply_text, archived_body = _extract_and_consume_reply(body, target_id=f"{kanban_id} (root)")
                            if reply_text:
                                c_resp = requests.post(
                                    f"{api_url}/api/plugins/kanban/tasks/{kanban_id}/comments",
                                    json={"body": reply_text, "author": "Swage"},
                                    headers=headers,
                                    timeout=15,
                                )
                                c_resp.raise_for_status()
                            if path.exists():
                                fm["status"] = "running"
                                fm["updated"] = datetime.now().strftime("%Y-%m-%d %H:%M")
                                new_body = archived_body if reply_text else body
                                _atomic_write(path, _render_note(fm, new_body))
                                _record_state_task(kanban_id, "running")
                            summary["resumed"].append({
                                "file": path.name,
                                "kanban_id": kanban_id,
                                "routed_to": [kanban_id] if reply_text else [],
                                "note": "no blocked subtasks; posted comment to root and unfroze status to running",
                                "had_reply": bool(reply_text),
                            })
                            continue

                        target_label = ", ".join(targets)
                        reply_text, archived_body = _extract_and_consume_reply(body, target_id=target_label)
                        for tid in targets:
                            if reply_text:
                                c_resp = requests.post(
                                    f"{api_url}/api/plugins/kanban/tasks/{tid}/comments",
                                    json={"body": reply_text, "author": "Swage"},
                                    headers=headers,
                                    timeout=15,
                                )
                                c_resp.raise_for_status()
                            p_resp = requests.patch(
                                f"{api_url}/api/plugins/kanban/tasks/{tid}",
                                json={"status": "ready"},
                                headers=headers,
                                timeout=15,
                            )
                            p_resp.raise_for_status()
                        if not path.exists():
                            _record_state_task(kanban_id, "running")
                            summary["resumed"].append({
                                "file": path.name,
                                "kanban_id": kanban_id,
                                "routed_to": targets,
                                "had_reply": bool(reply_text),
                                "note_deleted": True,
                            })
                            continue
                        fm["status"] = "running"
                        fm["updated"] = datetime.now().strftime("%Y-%m-%d %H:%M")
                        _atomic_write(path, _render_note(fm, archived_body))
                        _record_state_task(kanban_id, "running")
                        summary["resumed"].append({
                            "file": path.name,
                            "kanban_id": kanban_id,
                            "routed_to": targets,
                            "had_reply": bool(reply_text),
                        })
                    else:
                        reply_text, archived_body = _extract_and_consume_reply(body)
                        if reply_text:
                            c_resp = requests.post(
                                f"{api_url}/api/plugins/kanban/tasks/{kanban_id}/comments",
                                json={"body": reply_text, "author": "Swage"},
                                headers=headers,
                                timeout=15,
                            )
                            c_resp.raise_for_status()
                        p_resp = requests.patch(
                            f"{api_url}/api/plugins/kanban/tasks/{kanban_id}",
                            json={"status": "ready"},
                            headers=headers,
                            timeout=15,
                        )
                        p_resp.raise_for_status()
                        if not path.exists():
                            _record_state_task(kanban_id, "queued")
                            summary["resumed"].append({"file": path.name, "kanban_id": kanban_id, "had_reply": bool(reply_text), "note_deleted": True})
                            continue
                        fm["status"] = "queued"
                        fm["updated"] = datetime.now().strftime("%Y-%m-%d %H:%M")
                        _atomic_write(path, _render_note(fm, archived_body))
                        _record_state_task(kanban_id, "queued")
                        summary["resumed"].append({"file": path.name, "kanban_id": kanban_id, "had_reply": bool(reply_text)})
            except FileNotFoundError:
                continue
            except Exception as exc:
                summary["skipped"].append({"file": path.name, "error": str(exc)})

    if auto_promote_triage:
        board_resp = requests.get(f"{api_url}/api/plugins/kanban/board", headers=headers, timeout=15)
        board_resp.raise_for_status()
        board_data = board_resp.json()
        triage_tasks = [
            t
            for col in (board_data.get("columns") or [])
            if col.get("name") == "triage"
            for t in (col.get("tasks") or [])
        ]
        for t in triage_tasks:
            tid = t["id"]
            # Never auto-promote cards that Hermes escalated to `triage` via block_loop_detected
            # or retry exhaustion — promoting those causes infinite re-claim loops.
            if _is_escalated_triage(t):
                summary["skipped"].append({
                    "kanban_id": tid,
                    "reason": "escalated/previously-run triage card; left in triage for human review",
                })
                continue
            assignee = (t.get("assignee") or "").strip()
            patch_body: dict[str, Any] = {"status": "ready"}
            if assignee in {"", "default"}:
                patch_body["assignee"] = ORCHESTRATOR_PROFILE
            r = requests.patch(f"{api_url}/api/plugins/kanban/tasks/{tid}", json=patch_body, headers=headers, timeout=15)
            if r.ok:
                summary["promoted_triage"].append(tid)

    return summary
