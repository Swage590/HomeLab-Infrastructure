# requirements:
# paramiko
# requests
"""Windmill on-demand / scheduled script: Local Homelab Theme Factory (RTX-Greed).

Orchestrates an end-to-end local theme pack generation run on RTX-Greed:
  1. Optional Phase A (LLM prompt expansion): if `prompts.yaml` is missing (or
     `expand_prompts=True`), runs `Themes/expand-prompts.py` on RTX-Greed against
     `http://llm.swage/v1` while llama-server is still running.
  2. Phase B (Local image generation): runs `Themes/generate-theme.py` on RTX-Greed,
     which cooperatively acquires `gpu-lease` (waits for Hermes `/slots` idle with a
     45s quiet window if solo LLM host), generates all missing slots using
     `stable-diffusion.cpp` (FLUX.1-schnell draft or FLUX.1-dev final), builds/mattes/
     zooms into `/mnt/sharedrive/Lab/themes/active/`, and immediately hands the GPU
     back to Hermes (`llama-server.service`).
  3. Optional Phase C: posts a concise Discord summary if `discord_webhook_url` is set.
"""

from __future__ import annotations

import shlex
from typing import Any

import paramiko
import requests


def main(
    theme: str = "expedition-colored-pencil",
    mode: str = "final",
    only: str = "",
    limit: int = 0,
    quiet_secs: int = 45,
    expand_prompts: bool = False,
    force_regenerate: bool = False,
    rtx_greed_host: str = "10.59.20.31",
    ssh_user: str = "swage",
    ssh_key_path: str = "/home/swage/.ssh/id_ed25519",
    repo_dir: str = "/home/swage/HomeLab-Infrastructure",
    discord_webhook_url: str = "",
) -> dict[str, Any]:
    if mode not in ("draft", "final"):
        raise ValueError(f"Unsupported mode '{mode}'; expected 'draft' or 'final'")

    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(hostname=rtx_greed_host, username=ssh_user, key_filename=ssh_key_path, timeout=15)

    def run_remote(cmd: str) -> tuple[int, str, str]:
        _, stdout, stderr = client.exec_command(cmd)
        rc = stdout.channel.recv_exit_status()
        return rc, stdout.read().decode("utf-8", errors="replace"), stderr.read().decode("utf-8", errors="replace")

    try:
        # 1. Sync latest theme prompts & scripts on RTX-Greed
        rc, out, err = run_remote(f"cd {shlex.quote(repo_dir)} && git pull --ff-only || true")

        # 2. Optional Qwen4 prompt expansion while llama-server is still hot
        if expand_prompts:
            exp_cmd = (
                f"cd {shlex.quote(repo_dir)} && "
                f"python3 Themes/expand-prompts.py --theme {shlex.quote(theme)}"
            )
            rc, out, err = run_remote(exp_cmd)
            if rc != 0:
                raise RuntimeError(f"expand-prompts.py failed (rc={rc}): {err or out}")

        # 3. Run cooperative local image generation + incremental build-and-sync.sh
        gen_args = [
            "python3",
            "Themes/generate-theme.py",
            "--theme", theme,
            "--mode", mode,
            "--quiet-secs", str(quiet_secs),
        ]
        if limit > 0:
            gen_args.extend(["--limit", str(limit)])
        if force_regenerate:
            gen_args.append("--force")
        if only.strip():
            for item in only.split(","):
                item = item.strip()
                if item:
                    gen_args.extend(["--only", item])

        gen_cmd = f"cd {shlex.quote(repo_dir)} && " + " ".join(shlex.quote(a) for a in gen_args)
        rc, out, err = run_remote(gen_cmd)

        status_rc, status_out, _ = run_remote(
            f"cd {shlex.quote(repo_dir)} && ./Themes/build-and-sync.sh {shlex.quote(theme)} --status"
        )
    finally:
        client.close()

    summary_line = next(
        (line.strip() for line in reversed(status_out.splitlines()) if "Total canonical slots ready:" in line),
        "Status unavailable",
    )

    if discord_webhook_url:
        try:
            requests.post(
                discord_webhook_url,
                json={
                    "content": (
                        f"**Homelab Theme Factory (`{theme}`, `{mode}`)** — "
                        f"{'OK' if rc == 0 else f'FAILED (rc={rc})'}\n"
                        f"`{summary_line}`"
                    )
                },
                timeout=10,
            )
        except Exception:
            pass

    if rc != 0:
        raise RuntimeError(f"generate-theme.py failed (rc={rc}):\n{err[-1500:]}\n{out[-1500:]}")

    return {
        "theme": theme,
        "mode": mode,
        "status": summary_line,
        "tail_output": out[-2000:],
    }
