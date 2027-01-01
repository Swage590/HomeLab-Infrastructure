#!/usr/bin/env python3
"""Oneshot local theme-pack generator for witch (stable-diffusion.cpp).

Plays nice with Hermes (`llama-server.service`) and interactive desktop gaming:
  1. Acquires a cooperative GPU lease via `~/.local/bin/gpu-lease`:
     - Waits for Hermes `/slots` to go idle (45s continuous quiet window when
       witch is the solo LLM host; 0s quiet wait when mage failover is UP).
  2. Runs `stable-diffusion.cpp` (`sd-cli`) across all missing slots in `prompts.yaml`,
     checking before every image whether a gaming/heavy desktop process started.
  3. Writes masters atomically to `/mnt/sharedrive/Lab/themes/<theme>/<category>/<file>`.
  4. Runs `Themes/build-and-sync.sh <theme>` (incremental ~2s build) to publish to `active/`.
  5. Always releases the GPU lease on exit/interrupt so `llama-server.service`
     resumes immediately for Hermes.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import yaml

SCRIPT_DIR = Path(__file__).resolve().parent
SLOTS_FILE = SCRIPT_DIR / "slots.yaml"
THEMES_DIR = SCRIPT_DIR / "themes"
DEFAULT_OUTPUT_ROOT = Path(os.environ.get("THEMES_ROOT", "/mnt/sharedrive/Lab/themes"))
DEFAULT_SD_BIN = Path.home() / "llama-worker" / "sd-cpp" / "current" / "sd-cli"
DEFAULT_MODELS_DIR = Path.home() / "llama-worker" / "sd-models"
GPU_LEASE_BIN = Path.home() / ".local" / "bin" / "gpu-lease"

# Model presets verified on RTX 5070 Ti 16 GB + 64 GB DDR5 (Vulkan backend)
PRESETS: dict[str, dict[str, Any]] = {
    "draft": {
        "diffusion": "diffusion/flux1-schnell-q8_0.gguf",
        "clip_l": "encoders/clip_l.safetensors",
        "t5xxl": "encoders/t5xxl_fp8_e4m3fn.safetensors",
        "vae": "vae/ae.safetensors",
        "steps": 4,
        "cfg_scale": 1.0,
        "guidance": 3.5,
        "sampling_method": "euler",
    },
    "final": {
        "diffusion": "diffusion/flux1-dev-q8_0.gguf",
        "clip_l": "encoders/clip_l.safetensors",
        "t5xxl": "encoders/t5xxl_fp8_e4m3fn.safetensors",
        "vae": "vae/ae.safetensors",
        "steps": 20,
        "cfg_scale": 1.0,
        "guidance": 3.5,
        "sampling_method": "euler",
    },
}


def deterministic_seed(theme: str, slot_key: str, seed_base: int) -> int:
    h = hashlib.sha256(f"{theme}:{slot_key}:{seed_base}".encode("utf-8")).digest()
    return int.from_bytes(h[:4], "big") % 2_147_483_647


def load_yaml(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def gpu_busy_process() -> str | None:
    if not GPU_LEASE_BIN.exists():
        return None
    proc = subprocess.run(
        [str(GPU_LEASE_BIN), "busy-check"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode == 0:
        return proc.stdout.strip() or "busy desktop app"
    return None


def acquire_lease(quiet_secs: int, max_wait: int, ignore_busy: bool) -> bool:
    if not GPU_LEASE_BIN.exists():
        print(f"[warn] {GPU_LEASE_BIN} not found — running without GPU lease coordination.")
        return False
    cmd = [
        str(GPU_LEASE_BIN),
        "acquire",
        "theme-gen",
        "--quiet-secs",
        str(quiet_secs),
        "--max-wait",
        str(max_wait),
        "--owner-pid",
        str(os.getpid()),
    ]
    if ignore_busy:
        cmd.append("--ignore-busy")
    subprocess.run(cmd, check=True)
    return True


def release_lease(no_resume: bool = False) -> None:
    if not GPU_LEASE_BIN.exists():
        return
    cmd = [str(GPU_LEASE_BIN), "release", "theme-gen"]
    if no_resume:
        cmd.append("--no-resume")
    subprocess.run(cmd, check=False)


def build_prompt_text(prompts_doc: dict[str, Any], composition: str, subject_prompt: str) -> str:
    style = (prompts_doc.get("style_prefix") or "").strip()
    comp_map = prompts_doc.get("composition_prefixes") or {}
    comp = (comp_map.get(composition) or "").strip()
    neg = (prompts_doc.get("negative_rules") or "").strip()
    parts = [p for p in (style, comp, subject_prompt.strip(), neg) if p]
    return " ".join(parts)


def main() -> int:
    ap = argparse.ArgumentParser(description="Local stable-diffusion.cpp homelab theme pack generator.")
    ap.add_argument("--theme", default="expedition-colored-pencil", help="Theme slug under Themes/themes/")
    ap.add_argument("--mode", choices=["draft", "final"], default="final", help="draft=FLUX.1-schnell (4 steps), final=FLUX.1-dev (20 steps)")
    ap.add_argument("--only", action="append", default=[], help="Filter by category (e.g. icons) or exact slot (e.g. icons/app-emby.png); repeatable")
    ap.add_argument("--limit", type=int, default=0, help="Stop after generating N images (0 = all missing)")
    ap.add_argument("--force", action="store_true", help="Regenerate even if output PNG already exists")
    ap.add_argument("--seed-base", type=int, default=42059, help="Base seed for deterministic per-slot seeds")
    ap.add_argument("--steps", type=int, default=0, help="Override inference steps (0 = preset default)")
    ap.add_argument("--quiet-secs", type=int, default=45, help="Continuous idle seconds required on llama-server /slots when solo LLM host")
    ap.add_argument("--max-wait", type=int, default=600, help="Max seconds to wait for Hermes/llama-server idle")
    ap.add_argument("--ignore-busy", action="store_true", help="Do not yield to desktop/gaming busy processes")
    ap.add_argument("--no-lease", action="store_true", help="Skip gpu-lease acquire/release")
    ap.add_argument("--no-build", action="store_true", help="Skip build-and-sync.sh after generating")
    ap.add_argument("--dry-run", action="store_true", help="Print planned generations without running sd-cli")
    ap.add_argument("--sd-bin", type=Path, default=DEFAULT_SD_BIN)
    ap.add_argument("--models-dir", type=Path, default=DEFAULT_MODELS_DIR)
    ap.add_argument("--output-root", type=Path, default=DEFAULT_OUTPUT_ROOT)
    args = ap.parse_args()

    slots_doc = load_yaml(SLOTS_FILE)
    theme_dir = THEMES_DIR / args.theme
    prompts_file = theme_dir / "prompts.yaml"
    if not prompts_file.exists():
        print(f"Error: {prompts_file} not found. Run Themes/expand-prompts.py --theme {args.theme} first.", file=sys.stderr)
        return 1

    prompts_doc = load_yaml(prompts_file)
    prompt_entries: dict[str, str] = prompts_doc.get("prompts") or {}
    comp_defaults: dict[str, dict[str, int]] = slots_doc["composition_defaults"]
    preset = dict(PRESETS[args.mode])
    if args.steps > 0:
        preset["steps"] = args.steps

    # Optional LoRA from theme.yaml / prompts.yaml
    lora_dir = args.models_dir / "loras"
    lora_tag = (prompts_doc.get("lora_tag") or "").strip()

    # Build work queue
    queue: list[dict[str, Any]] = []
    only_set = set(args.only)
    for category, items in slots_doc["slots"].items():
        for item in items:
            if item.get("derived_from"):
                continue
            fname = item["file"]
            slot_key = f"{category}/{fname}"
            if only_set and (category not in only_set and slot_key not in only_set):
                continue
            out_path = args.output_root / args.theme / category / fname
            if out_path.exists() and not args.force:
                continue
            subj = prompt_entries.get(slot_key)
            if not subj:
                print(f"[skip] no prompt in prompts.yaml for {slot_key}")
                continue
            comp = item["composition"]
            dims = comp_defaults[comp]
            queue.append(
                {
                    "slot_key": slot_key,
                    "category": category,
                    "file": fname,
                    "out_path": out_path,
                    "width": item.get("width", dims["width"]),
                    "height": item.get("height", dims["height"]),
                    "prompt": build_prompt_text(prompts_doc, comp, subj) + (f" {lora_tag}" if lora_tag else ""),
                    "seed": deterministic_seed(args.theme, slot_key, args.seed_base),
                }
            )

    if args.limit > 0:
        queue = queue[: args.limit]

    if not queue:
        print(f"All requested slots for '{args.theme}' already exist on {args.output_root / args.theme}!")
        if not args.no_build and not args.dry_run:
            subprocess.run([str(SCRIPT_DIR / "build-and-sync.sh"), args.theme], check=True)
        return 0

    print(f"Theme '{args.theme}' ({args.mode}): {len(queue)} image(s) queued -> {args.output_root / args.theme}")

    if args.dry_run:
        for idx, job in enumerate(queue, 1):
            print(f"  [{idx}/{len(queue)}] {job['slot_key']} ({job['width']}x{job['height']}, seed={job['seed']})")
        return 0

    # Verify sd-cli and model weights exist before touching llama-server!
    if not args.sd_bin.exists():
        print(f"Error: sd-cli not found at {args.sd_bin}. Run Ansible --tags sd-worker on witch.", file=sys.stderr)
        return 1
    model_paths = {k: args.models_dir / preset[k] for k in ("diffusion", "clip_l", "t5xxl", "vae")}
    missing_models = [str(p) for p in model_paths.values() if not p.exists()]
    if missing_models:
        print("Error: Missing model weight file(s):", file=sys.stderr)
        for m in missing_models:
            print(f"  - {m}", file=sys.stderr)
        print(f"Run `sd-download-models {args.mode}` on witch first.", file=sys.stderr)
        return 1

    lease_held = False
    interrupted = False

    def handle_sig(signum: int, _frame: Any) -> None:
        nonlocal interrupted
        interrupted = True
        print(f"\n[signal {signum}] Stopping cleanly and releasing GPU lease...")
        raise KeyboardInterrupt

    signal.signal(signal.SIGINT, handle_sig)
    signal.signal(signal.SIGTERM, handle_sig)

    generated = 0
    t_start = time.monotonic()
    try:
        if not args.no_lease:
            lease_held = acquire_lease(args.quiet_secs, args.max_wait, args.ignore_busy)

        for idx, job in enumerate(queue, 1):
            if not args.ignore_busy:
                bp = gpu_busy_process()
                if bp:
                    print(f"[yield] Desktop/gaming process '{bp}' detected — pausing batch after {generated} image(s).")
                    break

            out_path: Path = job["out_path"]
            out_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = out_path.with_suffix(".tmp.png")

            cmd = [
                str(args.sd_bin),
                "--diffusion-model", str(model_paths["diffusion"]),
                "--clip_l", str(model_paths["clip_l"]),
                "--t5xxl", str(model_paths["t5xxl"]),
                "--vae", str(model_paths["vae"]),
                "--cfg-scale", str(preset["cfg_scale"]),
                "--guidance", str(preset["guidance"]),
                "--sampling-method", str(preset["sampling_method"]),
                "--steps", str(preset["steps"]),
                "-W", str(job["width"]),
                "-H", str(job["height"]),
                "-s", str(job["seed"]),
                "--offload-to-cpu",
                "--attn-type", "off,diffusion=flash",
                "-p", job["prompt"],
                "-o", str(tmp_path),
            ]
            if lora_dir.is_dir() and lora_tag:
                cmd.extend(["--lora-model-dir", str(lora_dir)])

            t0 = time.monotonic()
            print(f"[{idx}/{len(queue)}] Generating {job['slot_key']} ({job['width']}x{job['height']}, {preset['steps']} steps)...")
            res = subprocess.run(cmd, check=False)
            if res.returncode != 0 or not tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
                print(f"[error] sd-cli failed on {job['slot_key']} (rc={res.returncode})", file=sys.stderr)
                return res.returncode or 1

            shutil.move(str(tmp_path), str(out_path))
            generated += 1
            dt = time.monotonic() - t0
            print(f"    -> saved {out_path.name} in {dt:.1f}s")

    except KeyboardInterrupt:
        pass
    finally:
        if lease_held:
            release_lease()

    total_dt = time.monotonic() - t_start
    print(f"Batch finished: {generated}/{len(queue)} generated in {total_dt:.1f}s.")

    if generated > 0 and not args.no_build and not interrupted:
        build_script = SCRIPT_DIR / "build-and-sync.sh"
        if build_script.exists():
            print(f"Publishing '{args.theme}' via build-and-sync.sh...")
            build_cmd = [str(build_script), args.theme]
            if args.force and not args.only:
                build_cmd.append("--force")
            subprocess.run(build_cmd, check=True)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
