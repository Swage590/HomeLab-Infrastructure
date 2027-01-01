#!/usr/bin/env python3
"""Expand a short theme.yaml style brief + Themes/slots.yaml into a complete
101-slot prompts.yaml using your local Qwen4 LLM (`http://llm.swage/v1`).

Run BEFORE `generate-theme.py` so Qwen4 runs while greed is still serving
llama-server, then `generate-theme.py` takes the GPU lease to render all 101 images.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.request
from pathlib import Path
from typing import Any

import yaml

SCRIPT_DIR = Path(__file__).resolve().parent
SLOTS_FILE = SCRIPT_DIR / "slots.yaml"
THEMES_DIR = SCRIPT_DIR / "themes"
DEFAULT_LLM_URL = os.environ.get("LLM_API_URL", "http://llm.swage/v1/chat/completions")
DEFAULT_LLM_MODEL = os.environ.get("LLM_MODEL", "qwen4-35b-a3b")


def call_llm(url: str, model: str, system_prompt: str, user_prompt: str, timeout: int = 300) -> str:
    payload = {
        "model": model,
        "temperature": 0.6,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    content = data["choices"][0]["message"]["content"]
    # Strip optional reasoning blocks if present
    content = re.sub(r"<think>.*?</think>", "", content, flags=re.DOTALL).strip()
    return content


def extract_json_object(text: str) -> dict[str, str]:
    m = re.search(r"\{.*\}", text, flags=re.DOTALL)
    if not m:
        raise ValueError(f"LLM did not return a JSON object:\n{text[:400]}")
    parsed = json.loads(m.group(0))
    if not isinstance(parsed, dict):
        raise ValueError("Expected top-level JSON object mapping slot_key -> prompt string")
    return {str(k): str(v).strip() for k, v in parsed.items()}


def main() -> int:
    ap = argparse.ArgumentParser(description="Expand theme.yaml + slots.yaml into prompts.yaml via local LLM.")
    ap.add_argument("--theme", required=True, help="Theme slug under Themes/themes/<slug>/")
    ap.add_argument("--llm-url", default=DEFAULT_LLM_URL)
    ap.add_argument("--model", default=DEFAULT_LLM_MODEL)
    ap.add_argument("--only", action="append", default=[], help="Expand only specific category(s)")
    ap.add_argument("--force", action="store_true", help="Overwrite existing prompts in prompts.yaml")
    args = ap.parse_args()

    theme_dir = THEMES_DIR / args.theme
    theme_file = theme_dir / "theme.yaml"
    if not theme_file.exists():
        print(f"Error: {theme_file} not found.", file=sys.stderr)
        return 1

    slots_doc = yaml.safe_load(SLOTS_FILE.read_text(encoding="utf-8"))
    theme_doc = yaml.safe_load(theme_file.read_text(encoding="utf-8"))
    prompts_file = theme_dir / "prompts.yaml"
    existing = yaml.safe_load(prompts_file.read_text(encoding="utf-8")) if prompts_file.exists() else {}
    existing_prompts: dict[str, str] = dict(existing.get("prompts") or {})

    style_info = theme_doc.get("style") or {}
    palette_info = theme_doc.get("palette") or {}
    text_free = style_info.get("text_free", True)

    system_prompt = (
        "You are an expert art director writing concise, vivid, diffusion-model-ready image prompts "
        "(1–2 sentences each) for a cohesive homelab branding suite. "
        "Return ONLY valid JSON mapping each requested slot key to its visual subject description. "
        "Do NOT repeat the global medium/palette boilerplate; focus on concrete visual subjects, framing, "
        "and silhouette clarity. "
        + ("Strictly forbid any text, letters, numbers, signs, or watermarks in every prompt." if text_free else "")
    )

    only_set = set(args.only)
    for category, items in slots_doc["slots"].items():
        if only_set and category not in only_set:
            continue
        batch = []
        for item in items:
            if item.get("derived_from"):
                continue
            key = f"{category}/{item['file']}"
            if key in existing_prompts and not args.force:
                continue
            batch.append({"slot": key, "composition": item["composition"], "entity": item["entity"]})

        if not batch:
            print(f"[skip] {category}: all slots already populated")
            continue

        # Chunk large categories (e.g. 47 icons) into clean ~16-slot LLM calls
        for start in range(0, len(batch), 16):
            chunk = batch[start : start + 16]
            user_prompt = (
                f"Theme name: {theme_doc.get('display_name', args.theme)}\n"
                f"Style: {json.dumps(style_info)}\n"
                f"Palette: {json.dumps(palette_info)}\n"
                f"Lore / theme notes: {theme_doc.get('lore', 'Expedition homelab party (Knight/Warrior/Paladin/Barbarian + Shadow echoes) & self-hosted services.')}\n\n"
                f"Write vivid visual subject descriptions (JSON object mapping slot -> description) for these {len(chunk)} slots:\n"
                f"{json.dumps(chunk, indent=2)}"
            )
            print(f"[llm] Expanding {category} ({start + 1}..{start + len(chunk)} of {len(batch)}) via {args.llm_url}...")
            raw = call_llm(args.llm_url, args.model, system_prompt, user_prompt)
            generated = extract_json_object(raw)
            for item in chunk:
                k = item["slot"]
                if k in generated:
                    existing_prompts[k] = generated[k]

    bg = palette_info.get("bg_primary", "#16191D")
    out_doc: dict[str, Any] = {
        "theme": args.theme,
        "style_prefix": existing.get(
            "style_prefix",
            f"{style_info.get('medium', 'cohesive homelab illustration')} on {style_info.get('paper', f'dark background ({bg})')}.",
        ),
        "composition_prefixes": existing.get(
            "composition_prefixes",
            {
                "icon": f"Single isolated centered emblem/subject with generous clean margin against a flat solid {bg} background, bold silhouette readable at 32x32 px.",
                "wide_crest": f"Wide horizontal symmetrical banner crest centered against a flat solid {bg} background with generous margins.",
                "portrait": f"Centered square portrait bust against textured {bg} background.",
                "banner": f"Wide panoramic 2:1 scene on {bg} background, focal subject slightly right of center, outer edges fading into dark vignette.",
                "backdrop": f"Atmospheric wide 16:9 UI backdrop on {bg} with rich detail along perimeter/lower third and calm low-contrast negative space for floating UI cards.",
                "og_card": f"Balanced editorial vignette centered on {bg} fading softly to the borders.",
                "vignette": f"Centered storybook vignette on {bg} with feathered edges fading cleanly into solid dark borders.",
                "wallpaper_16x9": f"Sweeping 16:9 desktop wallpaper on {bg} with calm atmospheric depth for icons/clock.",
                "wallpaper_16x10": f"Sweeping 16:10 laptop wallpaper on {bg} with calm atmospheric depth.",
                "wallpaper_9x16": f"Tall vertical 9:16 phone wallpaper on {bg} with uncluttered upper half for clock/icons.",
                "boot_bg": f"Minimalist dark boot-menu background on {bg} with subtle art only along the bottom 25% and ultra-clean dark upper 75%.",
                "spinner": f"Perfectly circular radially symmetrical ring centered on flat solid {bg} with hollow open center.",
            },
        ),
        "negative_rules": existing.get(
            "negative_rules",
            "Strictly no text, no letters, no words, no numbers, no watermarks, no signatures." if text_free else "No watermarks, no signatures.",
        ),
        "lora_tag": existing.get("lora_tag", ""),
        "prompts": existing_prompts,
    }

    prompts_file.write_text(yaml.safe_dump(out_doc, sort_keys=False, width=120, allow_unicode=True), encoding="utf-8")
    print(f"Wrote {len(existing_prompts)} prompt(s) to {prompts_file}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
