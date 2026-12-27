#!/usr/bin/env python3
"""Idempotent surgical merger for Hermes shell-hooks-allowlist.json files.

Ensures every required (event, command) pair is present in the allowlist
without clobbering existing approvals. Supports --check mode for Ansible.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _utc_now_iso() -> str:
    return datetime.now(tz=timezone.utc).isoformat().replace("+00:00", "Z")


def _script_mtime_iso(command: str) -> str | None:
    parts = command.split()
    for tok in parts:
        expanded = os.path.expanduser(tok)
        if os.path.isfile(expanded):
            try:
                return datetime.fromtimestamp(os.path.getmtime(expanded), tz=timezone.utc).isoformat().replace("+00:00", "Z")
            except OSError:
                return None
    return None


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--allowlist", required=True, help="Target shell-hooks-allowlist.json path")
    parser.add_argument("--entries-json", required=True, help="JSON list of {event, command} dicts")
    parser.add_argument("--check", action="store_true", help="Dry-run without writing")
    args = parser.parse_args()

    target = Path(args.allowlist)
    required = json.loads(args.entries_json)
    if not isinstance(required, list):
        print("entries-json must be a JSON array", file=sys.stderr)
        return 2

    if target.exists():
        try:
            data: dict[str, Any] = json.loads(target.read_text(encoding="utf-8-sig"))
            if not isinstance(data, dict):
                data = {"approvals": []}
        except Exception:
            data = {"approvals": []}
    else:
        data = {"approvals": []}

    approvals = data.get("approvals")
    if not isinstance(approvals, list):
        approvals = []
    existing_pairs = {
        (e.get("event"), e.get("command"))
        for e in approvals
        if isinstance(e, dict)
    }

    changed = False
    for item in required:
        event = str(item.get("event") or "").strip()
        command = str(item.get("command") or "").strip()
        if not event or not command:
            continue
        if (event, command) not in existing_pairs:
            approvals.append({
                "event": event,
                "command": command,
                "approved_at": _utc_now_iso(),
                "script_mtime_at_approval": _script_mtime_iso(command),
            })
            existing_pairs.add((event, command))
            changed = True

    if not changed and target.exists():
        print("OK")
        return 0

    if not args.check:
        target.parent.mkdir(parents=True, exist_ok=True)
        data["approvals"] = approvals
        serialized = json.dumps(data, indent=2, sort_keys=True) + "\n"
        fd, tmp_name = tempfile.mkstemp(prefix=".shell-hooks-allowlist.", dir=str(target.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(serialized)
            os.chmod(tmp_name, 0o600)
            os.replace(tmp_name, target)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    print("CHANGED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
