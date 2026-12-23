#!/usr/bin/env python3
"""Idempotent surgical YAML key-patcher for Hermes config.yaml files.

Deep-merges a JSON patch object into an existing Hermes config.yaml without
clobbering Hermes runtime-managed keys (_config_version, onboarding, oauth,
installed plugins, etc.). Supports --check mode for Ansible check/diff runs.
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

import yaml


def deep_merge(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for key, val in patch.items():
        if isinstance(val, dict) and isinstance(out.get(key), dict) and val:
            out[key] = deep_merge(out[key], val)
        else:
            out[key] = copy.deepcopy(val)
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True, help="Target Hermes config.yaml path")
    parser.add_argument("--patch-json", required=True, help="JSON dict to deep-merge")
    parser.add_argument("--check", action="store_true", help="Dry-run without writing")
    args = parser.parse_args()

    cfg_path = Path(args.config)
    patch = json.loads(args.patch_json)
    if not isinstance(patch, dict):
        print("patch-json must decode to a JSON object", file=sys.stderr)
        return 2

    if cfg_path.exists():
        current = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
        if not isinstance(current, dict):
            print(f"{cfg_path} does not contain a YAML mapping", file=sys.stderr)
            return 2
    else:
        current = {}

    merged = deep_merge(current, patch)
    if merged == current:
        print("OK")
        return 0

    if not args.check:
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        serialized = yaml.safe_dump(
            merged, sort_keys=False, allow_unicode=True, default_flow_style=False
        )
        fd, tmp_name = tempfile.mkstemp(prefix=".config.yaml.", dir=str(cfg_path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(serialized)
            os.chmod(tmp_name, 0o600)
            os.replace(tmp_name, cfg_path)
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
