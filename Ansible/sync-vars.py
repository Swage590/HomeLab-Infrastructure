#!/usr/bin/env python3
"""
sync-vars.py: Unified synchronization of Ansible Vault variables from 1Password.

Reads group variable mappings from vault-manifest.yml, discovers hosts from the
inventory, queries 1Password concurrently, and writes encrypted Ansible Vault files.
"""

import argparse
import configparser
import os
import re
import secrets
import shlex
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from pathlib import Path
import yaml

ANSIBLE_DIR = Path(__file__).resolve().parent

# -----------------------------------------------------------------------------
# Configuration & Defaults
# -----------------------------------------------------------------------------

def get_default_inventory() -> str:
    """Determine default inventory path from ANSIBLE_CONFIG, ansible.cfg, or fallback."""
    ansible_cfg = os.environ.get("ANSIBLE_CONFIG", str(ANSIBLE_DIR / "ansible.cfg"))
    fallback = str(ANSIBLE_DIR / "inventory.ini")

    if os.path.exists(ansible_cfg):
        config = configparser.ConfigParser()
        config.read(ansible_cfg)
        if "defaults" in config and "inventory" in config["defaults"]:
            inv = config["defaults"]["inventory"]
            # Resolve relative to ANSIBLE_DIR if needed
            return str((ANSIBLE_DIR / inv).resolve()) if not os.path.isabs(inv) else inv

    return fallback


def load_manifest(manifest_path: Path) -> dict:
    """Load the vault manifest YAML file."""
    if not manifest_path.exists():
        print(f"❌ Error: Manifest file '{manifest_path}' not found.", file=sys.stderr)
        sys.exit(1)
    with open(manifest_path, "r") as f:
        return yaml.safe_load(f)


# -----------------------------------------------------------------------------
# 1Password Fetching
# -----------------------------------------------------------------------------

def default_op_workers() -> int:
    """Use parallel workers for API/Connect tokens; serialize for Desktop app IPC."""
    if os.environ.get("OP_SERVICE_ACCOUNT_TOKEN"):
        return 8
    if os.environ.get("OP_CONNECT_HOST") and os.environ.get("OP_CONNECT_TOKEN"):
        return 8
    return 1


def fetch_op_item(uri: str, retries: int = 2, retry_delay: float = 1.0) -> str:
    """Fetch a single secret field (`op://...`) or document (`op-doc://<vault>/<title>`) from 1Password."""
    if uri.startswith("op-doc://"):
        doc_path = uri[len("op-doc://"):]
        parts = doc_path.split("/", 1)
        if len(parts) != 2 or not parts[0] or not parts[1]:
            raise ValueError(f"Invalid op-doc URI '{uri}' (expected op-doc://<vault>/<title>)")
        vault_name, doc_title = parts
        cmd = ["op", "document", "get", doc_title, "--vault", vault_name]
    elif uri.startswith("op://"):
        # `op read` rejects ':' in item titles (e.g. "FreeIPA User: swage");
        # fall back to `op item get` when the item segment contains ':'.
        ref_parts = uri[len("op://"):].split("/")
        if len(ref_parts) == 3 and ":" in ref_parts[1]:
            vault_name, item_title, field_name = ref_parts
            cmd = [
                "op", "item", "get", item_title,
                "--vault", vault_name,
                "--fields", field_name,
                "--reveal",
            ]
        else:
            cmd = ["op", "read", uri]
    else:
        cmd = ["op", "read", uri]

    for attempt in range(retries + 1):
        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                check=True
            )
            return result.stdout.strip()
        except subprocess.CalledProcessError as e:
            err = e.stderr.strip()
            is_transient = (
                "timed out" in err.lower()
                or "connecting to desktop app" in err.lower()
            )
            if is_transient and attempt < retries:
                time.sleep(retry_delay * (attempt + 1))
                continue
            print(f"❌ Error fetching '{uri}': {err}", file=sys.stderr)
            raise


def _is_op_inject_eligible(uri: str) -> bool:
    """Return True if uri can be resolved safely in a batched `op inject` call."""
    if not uri.startswith("op://"):
        return False
    if "{{" in uri or "}}" in uri or "\n" in uri or "\r" in uri:
        return False
    ref_parts = uri[len("op://"):].split("/")
    # `op inject` / `op read` rejects ':' in item titles (e.g. "FreeIPA User: swage")
    if len(ref_parts) >= 2 and ":" in ref_parts[1]:
        return False
    return True


def _batch_fetch_op_inject(var_to_uri: dict[str, str]) -> dict[str, str] | None:
    """Resolve multiple standard `op://` URIs in a single `op inject` invocation.

    Uses a per-call random sentinel delimiter so multiline values (JSON, PEMs,
    etc.) and special characters are extracted verbatim. Returns None on any
    error so callers can transparently fall back to per-item fetches.
    """
    if not var_to_uri:
        return {}

    nonce = secrets.token_hex(16)
    ordered_keys = list(var_to_uri.keys())
    lines = []
    for idx, var_name in enumerate(ordered_keys):
        uri = var_to_uri[var_name]
        lines.append(f"<<<START:{nonce}:{idx}>>>")
        lines.append(f"{{{{ {uri} }}}}")
        lines.append(f"<<<END:{nonce}:{idx}>>>")
    template = "\n".join(lines) + "\n"

    # Try with --no-warning first (op >= 2.25); fall back without flag on older CLI
    cmd = ["op", "inject", "--no-warning"]
    proc = subprocess.run(cmd, input=template, capture_output=True, text=True)
    if proc.returncode != 0 and "unknown flag" in (proc.stderr or "").lower():
        proc = subprocess.run(["op", "inject"], input=template, capture_output=True, text=True)
    if proc.returncode != 0:
        return None

    output = proc.stdout
    results: dict[str, str] = {}
    pos = 0
    for idx, var_name in enumerate(ordered_keys):
        start_marker = f"<<<START:{nonce}:{idx}>>>\n"
        end_marker = f"\n<<<END:{nonce}:{idx}>>>"
        start_idx = output.find(start_marker, pos)
        if start_idx == -1:
            return None
        val_start = start_idx + len(start_marker)
        end_idx = output.find(end_marker, val_start)
        if end_idx == -1:
            return None
        results[var_name] = output[val_start:end_idx].strip()
        pos = end_idx + len(end_marker)

    return results


def fetch_mapping_parallel(var_to_uri: dict[str, str], max_workers: int = 8) -> dict[str, str]:
    """Fetch multiple secrets from 1Password given a {var_name: uri} mapping.

    Standard `op://` references are batched into a single `op inject` call to
    eliminate sequential Desktop CLI IPC overhead; `op-doc://` and item titles
    containing ':' fall back to `fetch_op_item`.
    """
    results: dict[str, str] = {}
    injectable = {k: v for k, v in var_to_uri.items() if _is_op_inject_eligible(v)}
    remaining = {k: v for k, v in var_to_uri.items() if k not in injectable}

    if len(injectable) >= 2:
        batched = _batch_fetch_op_inject(injectable)
        if batched is not None:
            results.update(batched)
        else:
            # Fall back to individual fetches so the exact failing variable is reported
            remaining = dict(var_to_uri)
    else:
        remaining = dict(var_to_uri)

    if not remaining:
        return results

    if max_workers <= 1:
        for var_name, uri in remaining.items():
            try:
                results[var_name] = fetch_op_item(uri)
            except Exception:
                print(f"❌ Failed to fetch secret for variable: {var_name.replace(chr(0), '.')}", file=sys.stderr)
                sys.exit(1)
        return results

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        future_to_var = {
            executor.submit(fetch_op_item, uri): var_name
            for var_name, uri in remaining.items()
        }
        for future in as_completed(future_to_var):
            var_name = future_to_var[future]
            try:
                results[var_name] = future.result()
            except Exception:
                print(f"❌ Failed to fetch secret for variable: {var_name}", file=sys.stderr)
                for pending in future_to_var:
                    pending.cancel()
                sys.exit(1)
    return results


# -----------------------------------------------------------------------------
# Vault Encryption Helpers
# -----------------------------------------------------------------------------

@contextmanager
def temp_vault_password_file(vault_password: str):
    """Context manager creating a secured temporary file containing the vault password."""
    tmp = tempfile.NamedTemporaryFile(mode="w", delete=False)
    try:
        os.chmod(tmp.name, 0o600)
        tmp.write(vault_password)
        tmp.flush()
        tmp.close()
        yield tmp.name
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def write_encrypted_vault_yaml(filepath: Path, data: dict, vault_password_file: str):
    """Safely write YAML to a temporary file and encrypt into target location using ansible-vault."""
    filepath.parent.mkdir(parents=True, exist_ok=True)
    yaml_content = yaml.dump(data, default_flow_style=False, sort_keys=False)

    with tempfile.NamedTemporaryFile("w", delete=False) as tmp_yaml:
        tmp_yaml.write(yaml_content)
        tmp_yaml_path = tmp_yaml.name

    try:
        subprocess.run(
            [
                "ansible-vault", "encrypt", tmp_yaml_path,
                "--output", str(filepath.resolve()),
                "--vault-password-file", vault_password_file,
                "--encrypt-vault-id", "default"
            ],
            capture_output=True,
            text=True,
            check=True
        )
        print(f"✅ Encrypted vault written to {filepath}")
    except subprocess.CalledProcessError as e:
        print(f"❌ Failed to encrypt vault at {filepath}: {e.stderr.strip()}", file=sys.stderr)
        sys.exit(1)
    finally:
        Path(tmp_yaml_path).unlink(missing_ok=True)


# -----------------------------------------------------------------------------
# Inventory & Host Parsing
# -----------------------------------------------------------------------------

def expand_host_range(host: str) -> list[str]:
    """Expand host ranges like host[1:3] or host[01:03]."""
    m = re.match(r"(.*?)\[(\d+):(\d+)\](.*)", host)
    if m:
        prefix, start, end, suffix = m.groups()
        pad = len(start) if start.startswith('0') else 0
        return [f"{prefix}{str(i).zfill(pad)}{suffix}" for i in range(int(start), int(end) + 1)]
    return [host]


def _parse_bool(value: object, default: bool = True) -> bool:
    """Parse Ansible-style truthy/falsy strings from INI inventory vars."""
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    s = str(value).strip().lower()
    if s in {"false", "no", "0", "off"}:
        return False
    if s in {"true", "yes", "1", "on"}:
        return True
    return default


def _strip_quotes(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
        return value[1:-1]
    return value


def parse_inventory_groups(
    inventory_file: str,
) -> tuple[list[str], dict[str, set[str]], dict[str, dict[str, str]]]:
    """Parse hosts, resolved group memberships (including :children), and
    inventory-declared variables ([group:vars] + inline host vars) from an INI
    inventory without loading encrypted host_vars/ or group_vars/ files.
    """
    if not os.path.exists(inventory_file):
        print(f"❌ Error: Inventory file '{inventory_file}' not found.", file=sys.stderr)
        sys.exit(1)

    group_hosts: dict[str, set[str]] = {}
    group_children: dict[str, set[str]] = {}
    group_vars: dict[str, dict[str, str]] = {}
    host_inline_vars: dict[str, dict[str, str]] = {}
    all_group_names: set[str] = set()

    with open(inventory_file) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or line.startswith(";"):
                continue
            if line.startswith("[") and line.endswith("]"):
                all_group_names.add(line[1:-1].split(":")[0])

    hosts: list[str] = []
    current_group: str | None = None
    section_kind = "hosts"

    with open(inventory_file) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or line.startswith(";"):
                continue
            if line.startswith("[") and line.endswith("]"):
                header = line[1:-1]
                if ":" in header:
                    current_group, section_kind = header.split(":", 1)
                else:
                    current_group, section_kind = header, "hosts"
                group_hosts.setdefault(current_group, set())
                group_children.setdefault(current_group, set())
                group_vars.setdefault(current_group, {})
                continue
            if section_kind == "vars":
                if current_group and "=" in line:
                    key, val = line.split("=", 1)
                    group_vars[current_group][key.strip()] = _strip_quotes(val)
                continue

            tokens = shlex.split(line, comments=True)
            if not tokens:
                continue
            first_token = tokens[0]
            if "=" in first_token:
                continue

            if section_kind == "children" and current_group:
                group_children[current_group].add(first_token)
                continue

            candidate_hosts = [h for h in expand_host_range(first_token) if h not in all_group_names]
            inline_kv: dict[str, str] = {}
            for tok in tokens[1:]:
                if "=" in tok:
                    k, v = tok.split("=", 1)
                    inline_kv[k.strip()] = _strip_quotes(v)

            hosts.extend(candidate_hosts)
            for h in candidate_hosts:
                if inline_kv:
                    host_inline_vars.setdefault(h, {}).update(inline_kv)
            if current_group:
                group_hosts[current_group].update(candidate_hosts)

    # Resolve transitive :children memberships
    def resolve_group(name: str, seen: set[str] | None = None) -> set[str]:
        seen = seen or set()
        if name in seen:
            return set()
        seen.add(name)
        members = set(group_hosts.get(name, set()))
        for child in group_children.get(name, set()):
            members.update(resolve_group(child, seen))
        return members

    resolved_groups = {g: resolve_group(g) for g in all_group_names}

    # Compute parent depth so parent group vars apply before child group vars
    parents_of: dict[str, set[str]] = {g: set() for g in all_group_names}
    for parent, children in group_children.items():
        for child in children:
            parents_of.setdefault(child, set()).add(parent)

    def group_depth(name: str, seen: set[str] | None = None) -> int:
        if name == "all":
            return 0
        seen = seen or set()
        if name in seen:
            return 1
        seen.add(name)
        parents = parents_of.get(name, set())
        if not parents:
            return 1
        return 1 + max(group_depth(p, seen.copy()) for p in parents)

    ordered_groups = sorted(all_group_names, key=lambda g: (group_depth(g), g))

    unique_hosts = list(dict.fromkeys(hosts))
    host_inv_vars: dict[str, dict[str, str]] = {}
    for h in unique_hosts:
        merged: dict[str, str] = dict(group_vars.get("all", {}))
        for g in ordered_groups:
            if g != "all" and h in resolved_groups.get(g, set()):
                merged.update(group_vars.get(g, {}))
        merged.update(host_inline_vars.get(h, {}))
        host_inv_vars[h] = merged

    return unique_hosts, resolved_groups, host_inv_vars


def get_hosts_from_inventory(inventory_file: str) -> list[str]:
    """Parse hosts from an INI inventory file, excluding group headers and vars sections."""
    hosts, _, _ = parse_inventory_groups(inventory_file)
    return hosts


# -----------------------------------------------------------------------------
# Synchronization Tasks
# -----------------------------------------------------------------------------

def sync_group_vars(manifest: dict, vault_password_file: str, max_workers: int):
    """Synchronize all group variables defined in the manifest in a single batch."""
    groups_config = manifest.get("groups", {})
    if not groups_config:
        print("ℹ️  No group variables configured in manifest.")
        return

    flat_lookup: dict[str, str] = {}
    total_vars = 0
    for group_name, var_mappings in groups_config.items():
        for var_name, uri in var_mappings.items():
            flat_lookup[f"{group_name}\x00{var_name}"] = uri
            total_vars += 1

    print(f"\n📦 Fetching {total_vars} secrets across {len(groups_config)} group(s)...")
    fetched_all = fetch_mapping_parallel(flat_lookup, max_workers=max_workers)

    for group_name, var_mappings in groups_config.items():
        fetched_vars = {
            var_name: fetched_all[f"{group_name}\x00{var_name}"]
            for var_name in var_mappings
        }
        output_path = ANSIBLE_DIR / "group_vars" / group_name / "vault.yml"
        write_encrypted_vault_yaml(output_path, fetched_vars, vault_password_file)


BECOME_PASSWORD_VARS = {"ansible_become_password", "ansible_become_pass"}


def resolve_host_dynamic_vars(
    dynamic_vars: dict[str, str],
    inv_vars: dict[str, str],
) -> dict[str, str]:
    """Filter manifest dynamic_vars for a single host using its inventory vars:
    - Skip ansible_become_password/pass when inventory sets ansible_become=false.
    - Skip any var already explicitly declared in inventory (group or host vars).
    """
    become_enabled = _parse_bool(inv_vars.get("ansible_become"), default=True)
    needed: dict[str, str] = {}
    for var_name, field_name in dynamic_vars.items():
        if var_name in BECOME_PASSWORD_VARS and not become_enabled:
            continue
        if var_name in inv_vars:
            continue
        needed[var_name] = field_name
    return needed


def sync_host_vars(
    hosts: list[str],
    manifest: dict,
    vault_password_file: str,
    max_workers: int,
    host_inv_vars: dict[str, dict[str, str]] | None = None,
):
    """Synchronize host variables for discovered inventory hosts."""
    if not hosts:
        print("ℹ️  No hosts to sync.")
        return

    hosts_config = manifest.get("hosts", {})
    vault_name = hosts_config.get("vault", "Ansible")
    static_vars = hosts_config.get("static_vars", {})
    dynamic_vars = hosts_config.get("dynamic_vars", {})
    host_inv_vars = host_inv_vars or {}

    # Build per-host lookup plan based on inventory auth/become capabilities
    host_needed_vars: dict[str, dict[str, str]] = {}
    skipped_hosts: list[str] = []
    lookup_map: dict[str, str] = {}

    for hostname in hosts:
        inv_vars = host_inv_vars.get(hostname, {})
        needed = resolve_host_dynamic_vars(dynamic_vars, inv_vars)
        if not needed:
            skipped_hosts.append(hostname)
            continue
        host_needed_vars[hostname] = needed
        short_hostname = hostname.split('.')[0]
        for var_name, field_name in needed.items():
            uri = f"op://{vault_name}/{short_hostname}/{field_name}"
            lookup_map[f"{hostname}:{var_name}"] = uri

    if skipped_hosts:
        print(
            f"⏭️  Skipping {len(skipped_hosts)} host(s) already satisfied by inventory vars "
            f"(e.g. ansible_user + ansible_become=false): {', '.join(skipped_hosts)}"
        )
        for h in skipped_hosts:
            stale_vault = ANSIBLE_DIR / "host_vars" / h / "vault.yml"
            if stale_vault.exists():
                stale_vault.unlink()
                print(f"🧹 Removed stale {stale_vault}")

    if not host_needed_vars:
        print("ℹ️  No hosts require 1Password host_vars synchronization.")
        return

    print(f"\n🖥️  Syncing vault variables for {len(host_needed_vars)} host(s)...")

    fetched_all = fetch_mapping_parallel(lookup_map, max_workers=max_workers)

    for hostname, needed in host_needed_vars.items():
        inv_vars = host_inv_vars.get(hostname, {})
        host_data = {k: v for k, v in static_vars.items() if k not in inv_vars}
        for var_name in needed:
            key = f"{hostname}:{var_name}"
            host_data[var_name] = fetched_all[key]

        output_path = ANSIBLE_DIR / "host_vars" / hostname / "vault.yml"
        write_encrypted_vault_yaml(output_path, host_data, vault_password_file)


# -----------------------------------------------------------------------------
# Main CLI Entrypoint
# -----------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="Unified synchronization of Ansible Vault variables from 1Password backend."
    )
    parser.add_argument(
        "-i", "--inventory",
        type=str,
        default=get_default_inventory(),
        help="Path to the inventory file (defaults to ansible.cfg or inventory.ini)."
    )
    parser.add_argument(
        "-l", "--limit",
        type=str,
        default=None,
        help="Limit host synchronization to comma-separated hosts."
    )
    parser.add_argument(
        "-c", "--config",
        type=str,
        default=str(ANSIBLE_DIR / "vault-manifest.yml"),
        help="Path to vault-manifest.yml configuration."
    )
    parser.add_argument(
        "--groups-only",
        action="store_true",
        help="Only sync group variables (skip host variables)."
    )
    parser.add_argument(
        "--hosts-only",
        action="store_true",
        help="Only sync host variables (skip group variables)."
    )
    parser.add_argument(
        "-w", "--workers",
        type=int,
        default=None,
        help="Number of concurrent worker threads for 1Password lookups (default: 8 with OP_SERVICE_ACCOUNT_TOKEN, 1 with Desktop app integration)."
    )

    args = parser.parse_args()
    if args.workers is None:
        args.workers = default_op_workers()
        if args.workers == 1:
            print("ℹ️  Using batched `op inject` for standard secrets (Desktop CLI integration).")

    manifest_path = Path(args.config).resolve()
    manifest = load_manifest(manifest_path)

    # 1. Fetch Master Ansible Vault Password once
    vault_pw_uri = manifest.get("vault_password", {}).get("uri", "op://Home Lab/Ansible-Vault/password")
    print(f"🔑 Fetching master Ansible Vault password from {vault_pw_uri}...")
    vault_password = fetch_op_item(vault_pw_uri)

    with temp_vault_password_file(vault_password) as vault_pw_file:
        # 2. Sync Group Variables (unless --hosts-only is passed)
        if not args.hosts_only:
            sync_group_vars(manifest, vault_pw_file, max_workers=args.workers)

        # 3. Sync Host Variables (unless --groups-only is passed)
        if not args.groups_only:
            hosts, resolved_groups, host_inv_vars = parse_inventory_groups(args.inventory)
            limit_set: set[str] | None = None
            if args.limit:
                limit_tokens = [h.strip() for h in args.limit.split(",") if h.strip()]
                expanded_limit: set[str] = set()
                for tok in limit_tokens:
                    if tok in resolved_groups:
                        expanded_limit.update(resolved_groups[tok])
                    else:
                        expanded_limit.add(tok)
                limit_set = expanded_limit

            exclude_groups = manifest.get("hosts", {}).get("exclude_groups", []) or []
            excluded_hosts: set[str] = set()
            for grp in exclude_groups:
                excluded_hosts.update(resolved_groups.get(grp, set()))
            if excluded_hosts:
                skipped = [h for h in hosts if h in excluded_hosts and (limit_set is None or h in limit_set)]
                if skipped:
                    print(f"⏭️  Skipping {len(skipped)} host(s) in excluded group(s) {exclude_groups}: {', '.join(skipped)}")
                    for h in skipped:
                        stale_vault = ANSIBLE_DIR / "host_vars" / h / "vault.yml"
                        if stale_vault.exists():
                            stale_vault.unlink()
                            print(f"🧹 Removed stale {stale_vault} (superseded by group_vars)")
                hosts = [h for h in hosts if h not in excluded_hosts]

            if limit_set is not None:
                hosts = [h for h in hosts if h in limit_set]
                print(f"🎯 Filtered hosts with limit '{args.limit}': {hosts}")
            sync_host_vars(
                hosts,
                manifest,
                vault_pw_file,
                max_workers=args.workers,
                host_inv_vars=host_inv_vars,
            )

    print("\n✨ All vault variables synchronized successfully.")


if __name__ == "__main__":
    main()
