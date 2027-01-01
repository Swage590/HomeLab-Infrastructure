#!/usr/bin/env python3
"""Deterministic, 100% non-AI master artwork builder for `expedition-crafted`.

Assembles all 93 canonical master assets in `/mnt/sharedrive/Lab/themes/expedition-crafted/`
using exclusively human-made open-source artwork & photography:
  - Official service logos from homarr-labs/dashboard-icons, selfhst/icons, & Iconify/logos
  - Human-drawn RPG & utility vector icons from game-icons.net (CC BY 3.0) & Lucide (ISC)
  - Hand-coded geometric SVG crests, medallions, error vignettes, and Plymouth boot spinner
  - Curated Wikimedia Commons Featured Pictures photography (CC0 / CC BY / CC BY-SA)

The 8 `shadow-*` outputs (4 icons + 4 SSH banners) are intentionally NOT generated here;
`Themes/build-and-sync.sh` derives them globally in greyscale (with brushed-silver banner
typography) from `knight`, `warrior`, `paladin`, and `barbarian`.

Usage:
  python3 Themes/themes/expedition-crafted/build-masters.py
  python3 Themes/themes/expedition-crafted/build-masters.py --only icons --only brand
  python3 Themes/themes/expedition-crafted/build-masters.py --force
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter

THEME_DIR = Path(__file__).resolve().parent
THEMES_DIR = THEME_DIR.parent
THEME_SLUG = "expedition-crafted"
CINZEL_FONT = THEMES_DIR / "expedition-colored-pencil" / "fonts" / "Cinzel.ttf"
DEFAULT_OUTPUT_ROOT = Path(os.environ.get("THEMES_ROOT", "/mnt/sharedrive/Lab/themes"))
USER_AGENT = "SwageHomelabThemeBuilder/1.0 (https://github.com/swage590/HomeLab-Infrastructure; non-AI open-source asset composer)"

# Expedition palette
BG_PRIMARY = "#16191D"
BG_ELEVATED = "#1E2228"
BG_TERMINAL = "#121518"
EMERALD = "#3BA87A"
EMERALD_GLOW = "#5FD49E"
GOLD = "#D8A657"
GOLD_LIGHT = "#F0CA83"
GOLD_DARK = "#8C6122"
IVORY = "#EAE6DF"
SLATE_MUTED = "#9AA2AD"

# ---------------------------------------------------------------------------
# 1. Official Service / Software Logos (crisp transparent vectors)
#    Format: slot_file -> (source_spec, attribution_label)
#    source_spec: "dash:<name>" | "selfhst:<name>" | "iconify:<prefix>/<name>"
# ---------------------------------------------------------------------------
OFFICIAL_LOGOS: dict[str, tuple[str, str]] = {
    "app-homepage.png": ("selfhst:homepage", "selfh.st/icons — Homepage"),
    "app-authentik.png": ("dash:authentik", "homarr-labs/dashboard-icons — Authentik"),
    "app-bookstack.png": ("dash:bookstack", "homarr-labs/dashboard-icons — BookStack"),
    "app-windmill.png": ("dash:windmill", "homarr-labs/dashboard-icons — Windmill"),
    "app-fluxer.png": ("dash:fluxer", "homarr-labs/dashboard-icons — Fluxer"),
    "app-photoprism.png": ("dash:photoprism", "homarr-labs/dashboard-icons — PhotoPrism"),
    "app-gatus.png": ("dash:gatus", "homarr-labs/dashboard-icons — Gatus"),
    "app-uptime-kuma.png": ("dash:uptime-kuma", "homarr-labs/dashboard-icons — Uptime Kuma"),
    "app-home-assistant.png": ("dash:home-assistant", "homarr-labs/dashboard-icons — Home Assistant"),
    "app-proxmox.png": ("dash:proxmox", "homarr-labs/dashboard-icons — Proxmox VE"),
    "app-emby.png": ("dash:emby", "homarr-labs/dashboard-icons — Emby"),
    "app-radarr.png": ("dash:radarr", "homarr-labs/dashboard-icons — Radarr"),
    "app-sonarr.png": ("dash:sonarr", "homarr-labs/dashboard-icons — Sonarr"),
    "app-prowlarr.png": ("dash:prowlarr", "homarr-labs/dashboard-icons — Prowlarr"),
    "app-qbittorrent.png": ("dash:qbittorrent", "homarr-labs/dashboard-icons — qBittorrent"),
    "app-cleanuparr.png": ("selfhst:cleanuparr", "selfh.st/icons — Cleanuparr"),
    "app-llm-pool.png": ("selfhst:llama-cpp", "selfh.st/icons — llama.cpp"),
    "backend-traefik.png": ("dash:traefik", "homarr-labs/dashboard-icons — Traefik"),
    "backend-metallb.png": ("dash:metallb", "homarr-labs/dashboard-icons — MetalLB"),
    "backend-flux.png": ("iconify:logos/flux", "Iconify / CNCF Logos — Flux CD"),
    "backend-ceph.png": ("dash:ceph", "homarr-labs/dashboard-icons — Ceph"),
    "backend-watchtower.png": ("dash:watchtower", "homarr-labs/dashboard-icons — Watchtower"),
    "backend-k3s.png": ("dash:k3s", "homarr-labs/dashboard-icons — k3s"),
    "host-vault.png": ("dash:hashicorp-vault", "homarr-labs/dashboard-icons — HashiCorp Vault"),
    "host-hermes.png": ("url:https://raw.githubusercontent.com/NousResearch/hermes-agent/main/apps/bootstrap-installer/src-tauri/icons/icon.icon/Assets/art-dark.png", "NousResearch/hermes-agent — Official Hermes Agent Icon (Dark)"),
    "host-ipa.png": ("dash:freeipa", "homarr-labs/dashboard-icons — FreeIPA"),
    "host-op-connect.png": ("dash:1password", "homarr-labs/dashboard-icons — 1Password"),
    "host-k3s-lb.png": ("dash:nginx", "homarr-labs/dashboard-icons — Nginx (k3s API TCP LB)"),
    "host-postgres.png": ("dash:postgres", "homarr-labs/dashboard-icons — PostgreSQL"),
    "host-mariadb.png": ("dash:mariadb", "homarr-labs/dashboard-icons — MariaDB"),
    "host-obsidian-sync.png": ("dash:obsidian", "homarr-labs/dashboard-icons — Obsidian"),
    "host-smb.png": ("dash:samba-server", "homarr-labs/dashboard-icons — Samba Server (SMB)"),
    "hw-ucg-max.png": ("dash:unifi", "homarr-labs/dashboard-icons — Ubiquiti UniFi"),
}

# ---------------------------------------------------------------------------
# 2. Expedition Heraldic Medallion Icons (game-icons.net CC BY 3.0 & Lucide ISC)
#    Format: slot_file -> (iconify_spec, accent_variant, label)
#    accent_variant: "gold" | "emerald" | "emerald-gold" | "crimson-gold"
# ---------------------------------------------------------------------------
MEDALLION_ICONS: dict[str, tuple[str, str, str]] = {
    "app-blog.png": ("game-icons/quill-ink", "gold", "game-icons.net (CC BY 3.0) — quill-ink"),
    # Physical Proxmox Expedition party (auto-derived in greyscale for shadow-*)
    "host-knight.png": ("game-icons/black-knight-helm", "emerald-gold", "game-icons.net (CC BY 3.0) — black-knight-helm"),
    "host-warrior.png": ("game-icons/battle-axe", "gold", "game-icons.net (CC BY 3.0) — battle-axe"),
    "host-paladin.png": ("game-icons/winged-shield", "emerald-gold", "game-icons.net (CC BY 3.0) — winged-shield"),
    "host-barbarian.png": ("game-icons/warhammer", "gold", "game-icons.net (CC BY 3.0) — warhammer"),
    # Hardware & networking
    "hw-ha-host.png": ("game-icons/lantern-flame", "emerald-gold", "game-icons.net (CC BY 3.0) — lantern-flame"),
    "hw-switch-mini.png": ("lucide/network", "emerald", "Lucide Icons (ISC) — network"),
    "hw-switch-16.png": ("lucide/server", "gold", "Lucide Icons (ISC) — server"),
    # Named Expedition VMs, LXCs & ranged-class client devices
    "host-smtp.png": ("game-icons/barn-owl", "gold", "game-icons.net (CC BY 3.0) — barn-owl"),
    "host-mage.png": ("game-icons/spell-book", "gold", "game-icons.net (CC BY 3.0) — spell-book"),
    "host-witch.png": ("game-icons/cauldron", "emerald-gold", "game-icons.net (CC BY 3.0) — cauldron"),
    "host-wizard.png": ("game-icons/wizard-staff", "emerald", "game-icons.net (CC BY 3.0) — wizard-staff"),
    "host-ranger.png": ("game-icons/bow-arrow", "crimson-gold", "game-icons.net (CC BY 3.0) — bow-arrow"),
}

# ---------------------------------------------------------------------------
# 3. Traefik Error Vignettes (game-icons.net CC BY 3.0 inside ornate medallion)
# ---------------------------------------------------------------------------
ERROR_VIGNETTES: dict[str, tuple[str, str]] = {
    "401-unauthorized.png": ("game-icons/door-watcher", "emerald-gold"),
    "403-forbidden.png": ("game-icons/gargoyle", "gold"),
    "404-not-found.png": ("game-icons/treasure-map", "emerald-gold"),
    "500-internal-error.png": ("game-icons/bubbling-flask", "crimson-gold"),
    "502-bad-gateway.png": ("game-icons/stone-bridge", "emerald"),
    "503-service-unavailable.png": ("game-icons/locked-door", "gold"),
    "504-gateway-timeout.png": ("game-icons/empty-hourglass", "emerald-gold"),
}

# ---------------------------------------------------------------------------
# 4. Curated Wikimedia Commons Featured Pictures (real human photography)
# ---------------------------------------------------------------------------
WM_PHOTOS: dict[str, str] = {
    "chillon": "File:001 Chateau de Chillon and Dents du Midi Photo by Giles Laurent.jpg",
    "perseids": "File:018 Human looking at the stars during Perseids with the Milky Way in the background Photo by Giles Laurent.jpg",
    "milkyway_v1": "File:035 Vertical panorama of the Milky Way during Perseids seen from Oeschinensee Photo by Giles Laurent.jpg",
    "milkyway_v2": "File:036 Milky Way during Perseids seen from Oeschinensee with water reflections Photo by Giles Laurent.jpg",
    "lakelouise": "File:1 lake louise pano 2019.jpg",
    "zhangjiajie": "File:1 tianzishan wulingyuan zhangjiajie 2012.jpg",
    "gothic_bridge": "File:2014 Kłodzko, most gotycki.jpg",
    "dusk_chapel": "File:2014 Żelazno, kościół św. Marcina o zmierzchu.jpg",
    "norway_lighthouse": "File:2016-11-13 01 Kjeungskjær Lighthouse, Sør-Trøndelag, Norway.jpg",
    "startrails_lighthouse": "File:2017-04 Circumpolar trails sunset at La Hague lighthouse.jpg",
    "synevyr_forest": "File:21-224-5054 NNP Synevyr RB 18.jpg",
    "abbotsford_study": "File:Abbotsford House Study Room.jpg",
    "segovia_aqueduct": "File:Acueducto de Segovia 01.jpg",
    "aurora_lyngen": "File:Aurora borealis above Storfjorden and the Lyngen Alps in moonlight, 2012 March.jpg",
    "montreal_basilica": "File:Basílica de Notre-Dame, Montreal, Canadá, 2017-08-11, DD 20-22 HDR.jpg",
    "misty_trees": "File:Baumsilhouetten am Uetliberg mit Novembernebel und Sonnenstrahlen.jpg",
    "carcassonne": "File:Carcassonne Cite.jpg",
    "cavern": "File:Cavern in Arraial do Cabo.jpg",
    "rhodes_ruins": "File:Church of the virgin of the burgh Rhodes 14th century night.jpg",
    "clementinum": "File:Clementinum baroque library 2.jpg",
    "mt_bromo": "File:Crater of Mount Bromo, Java, Indonesia, 20220820 0558 9456.jpg",
    "naica_crystals": "File:Cristales cueva de Naica.JPG",
}

# Backdrops: slot -> (photo_key, width, height, scrim_mode, tint_strength)
BACKDROP_RECIPES: dict[str, tuple[str, int, int, str, float]] = {
    "homepage-bg.png": ("aurora_lyngen", 2560, 1440, "top_calm", 0.35),
    "authentik-login.png": ("chillon", 2560, 1440, "right_calm", 0.40),
    "authentik-recovery.png": ("abbotsford_study", 2560, 1440, "right_calm", 0.42),
    "authentik-enroll.png": ("gothic_bridge", 2560, 1440, "center_calm", 0.42),
    "emby-login.png": ("montreal_basilica", 2560, 1440, "center_calm", 0.45),
    "home-assistant-bg.png": ("misty_trees", 2560, 1440, "heavy_center", 0.50),
    "proxmox-login.png": ("carcassonne", 1920, 1080, "top_calm", 0.40),
    "freeipa-login.png": ("clementinum", 1920, 1080, "center_calm", 0.45),
    "bookstack-hero.png": ("abbotsford_study", 1920, 1080, "center_calm", 0.40),
    "photoprism-cover.png": ("naica_crystals", 1920, 1080, "center_calm", 0.45),
    "uptime-kuma-bg.png": ("startrails_lighthouse", 1920, 1080, "top_calm", 0.35),
    "blog-hero.png": ("perseids", 2560, 1440, "left_calm", 0.35),
    "blog-og.png": ("chillon", 1200, 630, "og_crest", 0.42),
}

# Devices: slot -> (photo_key, width, height, scrim_mode, tint_strength)
DEVICE_RECIPES: dict[str, tuple[str, int, int, str, float]] = {
    "witch-wallpaper.png": ("lakelouise", 3840, 2160, "subtle_vignette", 0.28),
    "witch-lockscreen.png": ("mt_bromo", 3840, 2160, "center_calm", 0.35),
    "wizard-wallpaper.png": ("perseids", 3840, 2400, "subtle_vignette", 0.25),
    "wizard-lockscreen.png": ("misty_trees", 3840, 2400, "right_calm", 0.32),
    "ranger-wallpaper.png": ("milkyway_v1", 1440, 3120, "top_calm", 0.24),
    "ranger-lockscreen.png": ("milkyway_v2", 1440, 3120, "top_calm", 0.30),
}

# SSH Banners (18 canonical masters; shadow-* derived automatically in greyscale by build-and-sync.sh)
# slot -> (photo_key, emblem_icon_file_or_None)
SSH_BANNER_RECIPES: dict[str, tuple[str, str]] = {
    "knight.png": ("carcassonne", "host-knight.png"),
    "warrior.png": ("synevyr_forest", "host-warrior.png"),
    "paladin.png": ("dusk_chapel", "host-paladin.png"),
    "barbarian.png": ("aurora_lyngen", "host-barbarian.png"),
    "vault.png": ("cavern", "host-vault.png"),
    "ipa.png": ("clementinum", "host-ipa.png"),
    "hermes.png": ("startrails_lighthouse", "host-hermes.png"),
    "op-connect.png": ("abbotsford_study", "host-op-connect.png"),
    "k3s-lb.png": ("segovia_aqueduct", "host-k3s-lb.png"),
    "postgres.png": ("montreal_basilica", "host-postgres.png"),
    "mariadb.png": ("lakelouise", "host-mariadb.png"),
    "obsidian-sync.png": ("mt_bromo", "host-obsidian-sync.png"),
    "smtp.png": ("norway_lighthouse", "host-smtp.png"),
    "smb.png": ("rhodes_ruins", "host-smb.png"),
    "mage.png": ("naica_crystals", "host-mage.png"),
    "witch.png": ("mt_bromo", "host-witch.png"),
    "wizard.png": ("zhangjiajie", "host-wizard.png"),
    "ranger.png": ("perseids", "host-ranger.png"),
}


# ---------------------------------------------------------------------------
# Networking & caching helpers
# ---------------------------------------------------------------------------
def http_get_bytes(url: str, retries: int = 4, delay: float = 1.5) -> bytes:
    last_err: Exception | None = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            last_err = e
            if e.code in (429, 500, 502, 503, 504):
                wait = delay * (2 ** attempt)
                print(f"  [retry] HTTP {e.code} for {url[:80]}... waiting {wait:.1f}s")
                time.sleep(wait)
                continue
            raise
        except Exception as e:
            last_err = e
            time.sleep(delay * (attempt + 1))
    raise RuntimeError(f"Failed to fetch {url}: {last_err}")


def source_spec_to_url(spec: str) -> str:
    kind, name = spec.split(":", 1)
    if kind == "dash":
        return f"https://raw.githubusercontent.com/homarr-labs/dashboard-icons/main/svg/{name}.svg"
    if kind == "selfhst":
        return f"https://raw.githubusercontent.com/selfhst/icons/main/svg/{name}.svg"
    if kind == "iconify":
        return f"https://api.iconify.design/{name}.svg"
    if kind == "url":
        return name
    raise ValueError(f"Unknown icon source spec: {spec}")


def fetch_binary_cached(cache_dir: Path, spec: str) -> Path:
    url = source_spec_to_url(spec)
    ext = Path(urllib.parse.urlparse(url).path).suffix.lower() or ".png"
    safe_name = re.sub(r"[^a-zA-Z0-9._-]+", "_", spec)[:120] + ext
    path = cache_dir / "assets" / safe_name
    if path.exists():
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(http_get_bytes(url))
    return path


def fetch_svg_cached(cache_dir: Path, spec: str) -> str:
    safe_name = re.sub(r"[^a-zA-Z0-9._-]+", "_", spec) + ".svg"
    path = cache_dir / "svgs" / safe_name
    if path.exists():
        return path.read_text(encoding="utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    url = source_spec_to_url(spec)
    data = http_get_bytes(url).decode("utf-8", errors="replace")
    path.write_text(data, encoding="utf-8")
    return data


def fetch_wm_metadata(cache_dir: Path) -> dict[str, dict[str, Any]]:
    meta_file = cache_dir / "wikimedia-metadata.json"
    if meta_file.exists():
        cached = json.loads(meta_file.read_text(encoding="utf-8"))
        if all(k in cached for k in WM_PHOTOS):
            return cached

    print(f"Querying Wikimedia Commons API for {len(WM_PHOTOS)} Featured Pictures...")
    titles_by_key = WM_PHOTOS
    reverse = {v: k for k, v in titles_by_key.items()}
    params = urllib.parse.urlencode(
        {
            "action": "query",
            "format": "json",
            "titles": "|".join(titles_by_key.values()),
            "prop": "imageinfo",
            "iiprop": "url|size|extmetadata",
            "iiurlwidth": "2560",
        }
    )
    raw = http_get_bytes(f"https://commons.wikimedia.org/w/api.php?{params}")
    data = json.loads(raw.decode("utf-8"))
    norm = {n["to"]: n["from"] for n in (data.get("query") or {}).get("normalized") or []}

    out: dict[str, dict[str, Any]] = {}
    for page in ((data.get("query") or {}).get("pages") or {}).values():
        title = page.get("title", "")
        orig_title = norm.get(title, title)
        key = reverse.get(orig_title) or reverse.get(title)
        ii = (page.get("imageinfo") or [None])[0]
        if not key or not ii:
            continue
        em = ii.get("extmetadata") or {}
        artist_html = (em.get("Artist") or {}).get("value", "Wikimedia Commons Contributor")
        artist_clean = re.sub(r"<[^>]+>", "", artist_html).strip()
        artist_clean = re.sub(r"\s+", " ", artist_clean)
        lic = (em.get("LicenseShortName") or {}).get("value", "CC")
        out[key] = {
            "title": title,
            "width": ii.get("width", 0),
            "height": ii.get("height", 0),
            "thumburl": ii.get("thumburl") or ii.get("url"),
            "fullurl": ii.get("url"),
            "descriptionurl": ii.get("descriptionurl") or f"https://commons.wikimedia.org/wiki/{urllib.parse.quote(title)}",
            "artist": artist_clean,
            "license": lic,
        }

    missing = [k for k in WM_PHOTOS if k not in out]
    if missing:
        raise RuntimeError(f"Missing Wikimedia metadata for: {missing}")

    meta_file.parent.mkdir(parents=True, exist_ok=True)
    meta_file.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    return out


def fetch_wm_photo(cache_dir: Path, meta: dict[str, dict[str, Any]], key: str) -> Path:
    info = meta[key]
    ext = Path(urllib.parse.urlparse(info["thumburl"]).path).suffix.lower() or ".jpg"
    if ext not in (".jpg", ".jpeg", ".png", ".webp"):
        ext = ".jpg"
    path = cache_dir / "photos" / f"{key}{ext}"
    if path.exists() and path.stat().st_size > 10_000:
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    print(f"  [photo] Downloading {key} ({info['title']})...")
    data = http_get_bytes(info["thumburl"], retries=5, delay=2.5)
    path.write_bytes(data)
    time.sleep(1.1)  # Polite delay for Wikimedia Commons
    return path


# ---------------------------------------------------------------------------
# SVG rasterization & vector composition helpers
# ---------------------------------------------------------------------------
def render_svg_to_png(svg_text: str, out_path: Path, width: int, height: int) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", suffix=".svg", delete=False, encoding="utf-8") as f:
        f.write(svg_text)
        tmp_svg = Path(f.name)
    try:
        subprocess.run(
            ["rsvg-convert", "-w", str(width), "-h", str(height), "--keep-aspect-ratio", "-o", str(out_path), str(tmp_svg)],
            check=True,
        )
    finally:
        tmp_svg.unlink(missing_ok=True)


def extract_svg_inner_and_viewbox(svg_text: str) -> tuple[str, tuple[float, float, float, float]]:
    vb_m = re.search(r'viewBox\s*=\s*"([^"]+)"', svg_text)
    if vb_m:
        parts = [float(x) for x in re.split(r"[\s,]+", vb_m.group(1).strip()) if x]
        vb = (parts[0], parts[1], parts[2], parts[3]) if len(parts) == 4 else (0.0, 0.0, 512.0, 512.0)
    else:
        vb = (0.0, 0.0, 512.0, 512.0)
    inner = re.sub(r"^.*?<svg[^>]*>", "", svg_text, count=1, flags=re.DOTALL)
    inner = re.sub(r"</svg>\s*$", "", inner, flags=re.DOTALL)
    return inner.strip(), vb


def fit_group_transform(vb: tuple[float, float, float, float], box_x: float, box_y: float, box_w: float, box_h: float) -> str:
    min_x, min_y, vb_w, vb_h = vb
    scale = min(box_w / vb_w, box_h / vb_h)
    tx = box_x + (box_w - vb_w * scale) / 2.0 - min_x * scale
    ty = box_y + (box_h - vb_h * scale) / 2.0 - min_y * scale
    return f"translate({tx:.2f},{ty:.2f}) scale({scale:.6f})"


def normalize_icon_to_square(src_png: Path, out_png: Path, size: int = 1024, fill_pct: float = 0.86) -> None:
    """Center transparent icon onto exact square canvas and lift dark monochrome logos for dark UIs."""
    with Image.open(src_png) as im:
        rgba = im.convert("RGBA")

    # Inspect visible pixels to detect pure-black monochrome logos (invisible on dark UI)
    pixels = rgba.load()
    w, h = rgba.size
    vis_luma = []
    vis_sat = []
    for y in range(0, h, 4):
        for x in range(0, w, 4):
            r, g, b, a = pixels[x, y]
            if a > 80:
                luma = 0.2126 * r + 0.7152 * g + 0.0722 * b
                mx, mn = max(r, g, b), min(r, g, b)
                sat = (mx - mn) / mx if mx > 0 else 0.0
                vis_luma.append(luma)
                vis_sat.append(sat)

    if vis_luma:
        avg_luma = sum(vis_luma) / len(vis_luma)
        avg_sat = sum(vis_sat) / len(vis_sat)
        if avg_luma < 52 and avg_sat < 0.12:
            # Monochrome dark logo -> recolor to crisp warm ivory (#EAE6DF) while keeping exact alpha
            alpha = rgba.getchannel("A")
            ivory_layer = Image.new("RGBA", rgba.size, (234, 230, 223, 255))
            ivory_layer.putalpha(alpha)
            rgba = ivory_layer

    bbox = rgba.getbbox()
    if bbox:
        rgba = rgba.crop(bbox)

    inner = int(size * fill_pct)
    rgba.thumbnail((inner, inner), Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    ox = (size - rgba.width) // 2
    oy = (size - rgba.height) // 2
    canvas.alpha_composite(rgba, (ox, oy))
    out_png.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_png, "PNG")


def build_medallion_svg(icon_svg_text: str, accent: str = "emerald-gold", is_stroke_icon: bool = False) -> str:
    """Wrap a curated game-icons or Lucide SVG inside an Expedition heraldic medallion."""
    inner, vb = extract_svg_inner_and_viewbox(icon_svg_text)

    palettes = {
        "gold": ("#F5D692", "#D8A657", "#A47429", "#3BA87A"),
        "emerald": ("#7CE8B8", "#3BA87A", "#246B4D", "#D8A657"),
        "emerald-gold": ("#F3D28B", "#5FD49E", "#2F8A63", "#D8A657"),
        "crimson-gold": ("#F4A96C", "#D87357", "#9C4332", "#D8A657"),
    }
    g_top, g_mid, g_bot, ring_accent = palettes.get(accent, palettes["emerald-gold"])

    # Replace currentColor with our metallic/luminous gradient
    styled_inner = inner.replace("currentColor", "url(#emblemGrad)")
    if is_stroke_icon:
        # Lucide SVGs use stroke="currentColor" fill="none" stroke-width="2"
        styled_inner = re.sub(r'stroke="[^"]+"', 'stroke="url(#emblemGrad)"', styled_inner)
        group_attrs = 'fill="none" stroke="url(#emblemGrad)" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"'
        xform = fit_group_transform(vb, 252, 252, 520, 520)
    else:
        group_attrs = 'fill="url(#emblemGrad)"'
        xform = fit_group_transform(vb, 222, 222, 580, 580)

    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="1024" height="1024" viewBox="0 0 1024 1024">
  <defs>
    <radialGradient id="discBg" cx="50%" cy="38%" r="62%">
      <stop offset="0%" stop-color="#272D36"/>
      <stop offset="68%" stop-color="#191D23"/>
      <stop offset="100%" stop-color="#111418"/>
    </radialGradient>
    <linearGradient id="goldRim" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#F2CE84"/>
      <stop offset="45%" stop-color="#D8A657"/>
      <stop offset="100%" stop-color="#8C6122"/>
    </linearGradient>
    <linearGradient id="emblemGrad" gradientUnits="userSpaceOnUse" x1="0" y1="200" x2="0" y2="824">
      <stop offset="0%" stop-color="{g_top}"/>
      <stop offset="55%" stop-color="{g_mid}"/>
      <stop offset="100%" stop-color="{g_bot}"/>
    </linearGradient>
    <filter id="dropShadow" filterUnits="userSpaceOnUse" x="0" y="0" width="1024" height="1024">
      <feDropShadow dx="0" dy="10" stdDeviation="12" flood-color="#000000" flood-opacity="0.55"/>
    </filter>
  </defs>

  <!-- Outer circular medallion -->
  <circle cx="512" cy="512" r="462" fill="url(#discBg)" stroke="url(#goldRim)" stroke-width="18"/>
  <circle cx="512" cy="512" r="426" fill="none" stroke="{ring_accent}" stroke-width="5" stroke-opacity="0.62"/>
  <circle cx="512" cy="512" r="408" fill="none" stroke="#EAE6DF" stroke-width="1.5" stroke-opacity="0.14"/>

  <!-- Four cardinal Expedition diamond ticks -->
  <g fill="url(#goldRim)">
    <polygon points="512,32 528,58 512,84 496,58"/>
    <polygon points="512,940 528,966 512,992 496,966"/>
    <polygon points="32,512 58,496 84,512 58,528"/>
    <polygon points="940,512 966,496 992,512 966,528"/>
  </g>

  <!-- Subtle diagonal compass ticks -->
  <g stroke="#D8A657" stroke-opacity="0.4" stroke-width="3">
    <line x1="202" y1="202" x2="228" y2="228"/>
    <line x1="822" y1="202" x2="796" y2="228"/>
    <line x1="202" y1="822" x2="228" y2="796"/>
    <line x1="822" y1="822" x2="796" y2="796"/>
  </g>

  <!-- Curated open-source emblem -->
  <g filter="url(#dropShadow)">
    <g transform="{xform}" {group_attrs}>
      {styled_inner}
    </g>
  </g>
</svg>
"""


def build_crest_emblem_svg() -> str:
    """Hand-coded geometric 8-point Expedition Compass Rose Crest (zero AI)."""
    return """<svg xmlns="http://www.w3.org/2000/svg" width="1024" height="1024" viewBox="0 0 1024 1024">
  <defs>
    <radialGradient id="coreBg" cx="50%" cy="45%" r="55%">
      <stop offset="0%" stop-color="#242B33"/>
      <stop offset="75%" stop-color="#16191D"/>
      <stop offset="100%" stop-color="#0E1114"/>
    </radialGradient>
    <linearGradient id="goldBright" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#F6DA97"/>
      <stop offset="50%" stop-color="#D8A657"/>
      <stop offset="100%" stop-color="#9A6D27"/>
    </linearGradient>
    <linearGradient id="goldShade" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#B8873D"/>
      <stop offset="100%" stop-color="#6F4C18"/>
    </linearGradient>
    <linearGradient id="emeraldBright" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#7EEBC0"/>
      <stop offset="55%" stop-color="#3BA87A"/>
      <stop offset="100%" stop-color="#206B4C"/>
    </linearGradient>
    <linearGradient id="emeraldShade" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#2F8963"/>
      <stop offset="100%" stop-color="#154732"/>
    </linearGradient>
    <filter id="glow" x="-20%" y="-20%" width="140%" height="140%">
      <feDropShadow dx="0" dy="0" stdDeviation="14" flood-color="#3BA87A" flood-opacity="0.35"/>
    </filter>
  </defs>

  <!-- Outer astrolabe crest disc -->
  <circle cx="512" cy="512" r="415" fill="url(#coreBg)" stroke="url(#goldBright)" stroke-width="18"/>
  <circle cx="512" cy="512" r="372" fill="none" stroke="#3BA87A" stroke-width="6" stroke-opacity="0.8"/>
  <circle cx="512" cy="512" r="342" fill="none" stroke="#D8A657" stroke-width="2" stroke-dasharray="10 14" stroke-opacity="0.65"/>

  <!-- Subtle octagonal geometric ring -->
  <polygon points="512,174 751,273 850,512 751,751 512,850 273,751 174,512 273,273"
           fill="none" stroke="#D8A657" stroke-width="3" stroke-opacity="0.38"/>

  <!-- Secondary intercardinal star points (NE, SE, SW, NW) -->
  <g>
    <!-- NE -->
    <polygon points="512,512 742,282 558,466" fill="url(#goldBright)"/>
    <polygon points="512,512 742,282 558,558" fill="url(#goldShade)"/>
    <!-- SE -->
    <polygon points="512,512 742,742 558,558" fill="url(#goldBright)"/>
    <polygon points="512,512 742,742 466,558" fill="url(#goldShade)"/>
    <!-- SW -->
    <polygon points="512,512 282,742 466,558" fill="url(#goldBright)"/>
    <polygon points="512,512 282,742 466,466" fill="url(#goldShade)"/>
    <!-- NW -->
    <polygon points="512,512 282,282 466,466" fill="url(#goldBright)"/>
    <polygon points="512,512 282,282 558,466" fill="url(#goldShade)"/>
  </g>

  <!-- Primary 4-point Expedition Compass Star (faceted emerald & burnished gold) -->
  <g filter="url(#glow)">
    <!-- North -->
    <polygon points="512,60 512,512 436,436" fill="url(#emeraldBright)"/>
    <polygon points="512,60 512,512 588,436" fill="url(#emeraldShade)"/>
    <!-- South -->
    <polygon points="512,964 512,512 588,588" fill="url(#emeraldBright)"/>
    <polygon points="512,964 512,512 436,588" fill="url(#emeraldShade)"/>
    <!-- East -->
    <polygon points="964,512 512,512 588,436" fill="url(#goldBright)"/>
    <polygon points="964,512 512,512 588,588" fill="url(#goldShade)"/>
    <!-- West -->
    <polygon points="60,512 512,512 436,588" fill="url(#goldBright)"/>
    <polygon points="60,512 512,512 436,436" fill="url(#goldShade)"/>
  </g>

  <!-- Central jewel & filigree -->
  <circle cx="512" cy="512" r="96" fill="#16191D" stroke="url(#goldBright)" stroke-width="10"/>
  <polygon points="512,442 582,512 512,582 442,512" fill="url(#emeraldBright)" stroke="#F6DA97" stroke-width="5"/>
  <circle cx="512" cy="512" r="22" fill="#F6DA97"/>
</svg>
"""


def build_crest_wide_lockup(crest_path: Path, out_path: Path) -> None:
    """Horizontal lockup: Expedition crest emblem flush-left + 'EXPEDITION' wordmark filling right."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    font_arg = str(CINZEL_FONT) if CINZEL_FONT.exists() else "DejaVu-Serif-Bold"

    with tempfile.TemporaryDirectory() as td:
        td_p = Path(td)
        text_raw = td_p / "wordmark-raw.png"
        text_fit = td_p / "wordmark-fit.png"

        # 1. Render crisp high-res 'EXPEDITION' wordmark with metallic gold fill, subtle stroke, and emerald glow
        subprocess.run(
            [
                "magick",
                "-background", "none",
                "-font", font_arg,
                "-pointsize", "220",
                "-kerning", "14",
                # Glow layer
                "(",
                "-fill", "rgba(59,168,122,0.45)",
                "label:EXPEDITION",
                "-bordercolor", "none", "-border", "24x24",
                "-blur", "0x8",
                ")",
                # Drop shadow layer
                "(",
                "-fill", "rgba(8,10,12,0.85)",
                "label:EXPEDITION",
                "-bordercolor", "none", "-border", "24x24",
                "-geometry", "+4+5",
                "-blur", "0x3",
                ")",
                "-compose", "Over", "-composite",
                # Main burnished-gold gradient text + crisp dark-gold stroke
                "(",
                "-fill", "#F0C878",
                "-stroke", "#8C6122",
                "-strokewidth", "2.2",
                "label:EXPEDITION",
                "-bordercolor", "none", "-border", "24x24",
                ")",
                "-compose", "Over", "-composite",
                "-trim", "+repage",
                f"PNG32:{text_raw}",
            ],
            check=True,
        )

        # 2. Scale wordmark to fill the full space to the right of the crest (960px wide x 196px max tall)
        subprocess.run(
            [
                "magick",
                str(text_raw),
                "-resize", "960x210",
                f"PNG32:{text_fit}",
            ],
            check=True,
        )

        # 3. Compose 1344x320 transparent canvas: crest flush-left (304x304) + wordmark + delicate emerald/gold underline
        canvas = Image.new("RGBA", (1344, 320), (0, 0, 0, 0))
        with Image.open(crest_path) as crest_im:
            crest = crest_im.convert("RGBA")
            bbox = crest.getbbox()
            if bbox:
                crest = crest.crop(bbox)
            crest.thumbnail((304, 304), Image.Resampling.LANCZOS)
            cy = (320 - crest.height) // 2
            canvas.alpha_composite(crest, (4, cy))
            text_left = 4 + crest.width + 32

        with Image.open(text_fit) as wm:
            wm_rgba = wm.convert("RGBA")
            avail_w = 1340 - text_left
            if wm_rgba.width != avail_w:
                new_h = max(1, int(round(wm_rgba.height * (avail_w / wm_rgba.width))))
                if new_h <= 220:
                    wm_rgba = wm_rgba.resize((avail_w, new_h), Image.Resampling.LANCZOS)
            ty = (320 - wm_rgba.height) // 2 - 6
            canvas.alpha_composite(wm_rgba, (text_left, ty))

            # Subtle emerald-to-gold hairline rule spanning under 'EXPEDITION'
            rule_y = ty + wm_rgba.height + 16
            if rule_y < 306:
                draw = ImageDraw.Draw(canvas)
                x0, x1 = text_left + 4, text_left + wm_rgba.width - 4
                span = max(1, x1 - x0)
                for px in range(x0, x1):
                    t = (px - x0) / span
                    r = int(59 + (216 - 59) * t)
                    g = int(168 + (166 - 168) * t)
                    b = int(122 + (87 - 122) * t)
                    a = int(210 * (1.0 - 0.55 * t))
                    draw.line([(px, rule_y), (px, rule_y + 3)], fill=(r, g, b, a))

        canvas.save(out_path, "PNG")


def build_plymouth_spinner_svg() -> str:
    """Radially symmetrical 12-point arcane compass spinner ring with hollow center."""
    ticks = []
    for i in range(12):
        angle = i * 30
        color = "#5FD49E" if i % 3 == 0 else "#D8A657"
        r_outer = 468 if i % 3 == 0 else 448
        w = 18 if i % 3 == 0 else 10
        ticks.append(
            f'<polygon points="512,{512 - r_outer} {512 + w},{512 - 365} 512,{512 - 345} {512 - w},{512 - 365}" '
            f'fill="{color}" transform="rotate({angle} 512 512)"/>'
        )
    ticks_svg = "\n    ".join(ticks)
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="1024" height="1024" viewBox="0 0 1024 1024">
  <defs>
    <linearGradient id="spinGold" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#F6DA97"/>
      <stop offset="50%" stop-color="#D8A657"/>
      <stop offset="100%" stop-color="#5FD49E"/>
    </linearGradient>
  </defs>
  <circle cx="512" cy="512" r="392" fill="none" stroke="url(#spinGold)" stroke-width="18" stroke-dasharray="145 58"/>
  <circle cx="512" cy="512" r="342" fill="none" stroke="#3BA87A" stroke-width="8" stroke-opacity="0.75"/>
  <circle cx="512" cy="512" r="446" fill="none" stroke="#D8A657" stroke-width="4" stroke-opacity="0.55"/>
  <g>
    {ticks_svg}
  </g>
</svg>
"""


def build_avatar_svg(icon_svg_text: str, accent: str) -> str:
    """Styled dark-charcoal geometric portrait avatar."""
    inner, vb = extract_svg_inner_and_viewbox(icon_svg_text)
    if accent == "owner":
        g1, g2, glow = "#F6DA97", "#3BA87A", "#3BA87A"
    else:
        g1, g2, glow = "#DCE2EA", "#7E8A98", "#5FD49E"
    styled_inner = inner.replace("currentColor", "url(#avGrad)")
    xform = fit_group_transform(vb, 192, 192, 640, 640)
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="1024" height="1024" viewBox="0 0 1024 1024">
  <defs>
    <radialGradient id="avBg" cx="50%" cy="42%" r="65%">
      <stop offset="0%" stop-color="#243132"/>
      <stop offset="55%" stop-color="#1A1E24"/>
      <stop offset="100%" stop-color="#121518"/>
    </radialGradient>
    <linearGradient id="avGrad" gradientUnits="userSpaceOnUse" x1="0" y1="192" x2="0" y2="832">
      <stop offset="0%" stop-color="{g1}"/>
      <stop offset="100%" stop-color="{g2}"/>
    </linearGradient>
    <filter id="avGlow" filterUnits="userSpaceOnUse" x="0" y="0" width="1024" height="1024">
      <feDropShadow dx="0" dy="8" stdDeviation="16" flood-color="{glow}" flood-opacity="0.35"/>
    </filter>
  </defs>
  <rect width="1024" height="1024" fill="url(#avBg)"/>
  <circle cx="512" cy="512" r="430" fill="none" stroke="#D8A657" stroke-width="4" stroke-opacity="0.45"/>
  <circle cx="512" cy="512" r="395" fill="none" stroke="#3BA87A" stroke-width="2" stroke-dasharray="12 16" stroke-opacity="0.5"/>
  <g filter="url(#avGlow)">
    <g transform="{xform}" fill="url(#avGrad)">
      {styled_inner}
    </g>
  </g>
</svg>
"""


def build_error_vignette_svg(icon_svg_text: str, accent: str) -> str:
    """Text-free Traefik error vignette on #16191D charcoal with ornate astrolabe framing."""
    inner, vb = extract_svg_inner_and_viewbox(icon_svg_text)
    palettes = {
        "gold": ("#F5D692", "#D8A657", "#3BA87A"),
        "emerald": ("#7CE8B8", "#3BA87A", "#D8A657"),
        "emerald-gold": ("#F3D28B", "#5FD49E", "#D8A657"),
        "crimson-gold": ("#F4A96C", "#D46B55", "#D8A657"),
    }
    g1, g2, ring2 = palettes.get(accent, palettes["emerald-gold"])
    styled_inner = inner.replace("currentColor", "url(#errGrad)")
    xform = fit_group_transform(vb, 242, 242, 540, 540)
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="1024" height="1024" viewBox="0 0 1024 1024">
  <defs>
    <radialGradient id="errBg" cx="50%" cy="48%" r="52%">
      <stop offset="0%" stop-color="#222B30"/>
      <stop offset="60%" stop-color="#191D22"/>
      <stop offset="100%" stop-color="#16191D"/>
    </radialGradient>
    <linearGradient id="errGrad" gradientUnits="userSpaceOnUse" x1="0" y1="242" x2="0" y2="782">
      <stop offset="0%" stop-color="{g1}"/>
      <stop offset="100%" stop-color="{g2}"/>
    </linearGradient>
    <filter id="errShadow" filterUnits="userSpaceOnUse" x="0" y="0" width="1024" height="1024">
      <feDropShadow dx="0" dy="10" stdDeviation="16" flood-color="#000000" flood-opacity="0.6"/>
    </filter>
  </defs>
  <rect width="1024" height="1024" fill="#16191D"/>
  <circle cx="512" cy="512" r="460" fill="url(#errBg)"/>
  <circle cx="512" cy="512" r="405" fill="none" stroke="#D8A657" stroke-width="5" stroke-opacity="0.5"/>
  <circle cx="512" cy="512" r="374" fill="none" stroke="{ring2}" stroke-width="2.5" stroke-dasharray="10 14" stroke-opacity="0.55"/>
  <g fill="#D8A657" fill-opacity="0.7">
    <polygon points="512,92 526,112 512,132 498,112"/>
    <polygon points="512,892 526,912 512,932 498,912"/>
    <polygon points="92,512 112,498 132,512 112,526"/>
    <polygon points="892,512 912,498 932,512 912,526"/>
  </g>
  <g filter="url(#errShadow)">
    <g transform="{xform}" fill="url(#errGrad)">
      {styled_inner}
    </g>
  </g>
</svg>
"""


# ---------------------------------------------------------------------------
# Photographic grading & UI-aware scrim composition
# ---------------------------------------------------------------------------
def crop_cover(im: Image.Image, target_w: int, target_h: int, anchor_y: float = 0.5) -> Image.Image:
    src_w, src_h = im.size
    scale = max(target_w / src_w, target_h / src_h)
    new_w = max(target_w, int(round(src_w * scale)))
    new_h = max(target_h, int(round(src_h * scale)))
    resized = im.resize((new_w, new_h), Image.Resampling.LANCZOS)
    left = (new_w - target_w) // 2
    top = int(round((new_h - target_h) * anchor_y))
    top = max(0, min(top, new_h - target_h))
    return resized.crop((left, top, left + target_w, top + target_h))


def grade_expedition_photo(im: Image.Image, tint_strength: float = 0.35, brightness: float = 0.78) -> Image.Image:
    """Harmonize real photography into the dark charcoal + subtle emerald/gold Expedition mood."""
    rgb = im.convert("RGB")
    rgb = ImageEnhance.Color(rgb).enhance(0.82)
    rgb = ImageEnhance.Contrast(rgb).enhance(1.08)
    rgb = ImageEnhance.Brightness(rgb).enhance(brightness)

    # Blend gently toward deep slate-emerald shadow tint (#141C1E)
    tint = Image.new("RGB", rgb.size, (20, 28, 30))
    graded = Image.blend(rgb, tint, tint_strength)
    return graded


def apply_scrim(im: Image.Image, mode: str) -> Image.Image:
    """Apply smooth charcoal (#16191D) UI-legibility gradient scrims."""
    w, h = im.size
    base = im.convert("RGBA")
    bg_rgb = (22, 25, 29)

    if mode == "subtle_vignette":
        mask = Image.new("L", (w, h), 0)
        draw = ImageDraw.Draw(mask)
        # Soft corner darkening
        draw.rectangle([0, 0, w, h], fill=65)
        pad_x, pad_y = int(w * 0.14), int(h * 0.14)
        draw.ellipse([pad_x, pad_y, w - pad_x, h - pad_y], fill=0)
        mask = mask.filter(ImageFilter.GaussianBlur(radius=max(w, h) // 10))
        overlay = Image.new("RGBA", (w, h), (*bg_rgb, 255))
        overlay.putalpha(mask)
        return Image.alpha_composite(base, overlay)

    if mode == "top_calm":
        # Smooth dark charcoal gradient across upper 65% so UI cards/clock stay crisp
        grad = Image.new("L", (1, h))
        for y in range(h):
            t = y / max(1, h - 1)
            alpha = int(210 * max(0.0, 1.0 - (t / 0.72) ** 1.35)) + 28
            grad.putpixel((0, y), min(230, alpha))
        mask = grad.resize((w, h), Image.Resampling.BILINEAR)
        overlay = Image.new("RGBA", (w, h), (*bg_rgb, 255))
        overlay.putalpha(mask)
        return Image.alpha_composite(base, overlay)

    if mode == "right_calm":
        grad = Image.new("L", (w, 1))
        for x in range(w):
            t = x / max(1, w - 1)
            alpha = int(195 * max(0.0, (t - 0.18) / 0.82) ** 1.2) + 32
            grad.putpixel((x, 0), min(225, alpha))
        mask = grad.resize((w, h), Image.Resampling.BILINEAR)
        overlay = Image.new("RGBA", (w, h), (*bg_rgb, 255))
        overlay.putalpha(mask)
        return Image.alpha_composite(base, overlay)

    if mode == "left_calm":
        grad = Image.new("L", (w, 1))
        for x in range(w):
            t = 1.0 - (x / max(1, w - 1))
            alpha = int(195 * max(0.0, (t - 0.18) / 0.82) ** 1.2) + 30
            grad.putpixel((x, 0), min(225, alpha))
        mask = grad.resize((w, h), Image.Resampling.BILINEAR)
        overlay = Image.new("RGBA", (w, h), (*bg_rgb, 255))
        overlay.putalpha(mask)
        return Image.alpha_composite(base, overlay)

    if mode in ("center_calm", "heavy_center"):
        peak = 195 if mode == "heavy_center" else 145
        edge = 75 if mode == "heavy_center" else 55
        mask = Image.new("L", (w, h), edge)
        draw = ImageDraw.Draw(mask)
        draw.ellipse([int(w * 0.12), int(h * 0.10), int(w * 0.88), int(h * 0.90)], fill=peak)
        mask = mask.filter(ImageFilter.GaussianBlur(radius=max(w, h) // 10))
        overlay = Image.new("RGBA", (w, h), (*bg_rgb, 255))
        overlay.putalpha(mask)
        return Image.alpha_composite(base, overlay)

    if mode == "grub_boot":
        # Ultra-clean dark charcoal #16191D across upper 68%, horizon emerging softly in bottom 32%
        grad = Image.new("L", (1, h))
        for y in range(h):
            t = y / max(1, h - 1)
            if t < 0.58:
                alpha = 252
            elif t < 0.84:
                frac = (t - 0.58) / 0.26
                alpha = int(252 - frac * 170)
            else:
                alpha = 82
            grad.putpixel((0, y), alpha)
        mask = grad.resize((w, h), Image.Resampling.BILINEAR)
        overlay = Image.new("RGBA", (w, h), (*bg_rgb, 255))
        overlay.putalpha(mask)
        comp = Image.alpha_composite(base, overlay)
        # Subtle 2px emerald-gold horizon hairline at bottom 30%
        draw = ImageDraw.Draw(comp)
        hy = int(h * 0.72)
        draw.line([(int(w * 0.08), hy), (int(w * 0.92), hy)], fill=(216, 166, 87, 70), width=2)
        return comp

    if mode == "og_crest":
        comp = apply_scrim(base, "center_calm")
        return comp

    return base


def compose_ssh_banner(photo_path: Path, emblem_path: Path | None, out_path: Path) -> None:
    """Create a 768x512 right-weighted photographic + emblem SSH banner master."""
    with Image.open(photo_path) as raw:
        cropped = crop_cover(raw, 768, 512)
    graded = grade_expedition_photo(cropped, tint_strength=0.34, brightness=0.80).convert("RGBA")

    # Gentle charcoal gradient on the left edge + dark halo on right-center for emblem clarity
    grad = Image.new("L", (768, 1))
    for x in range(768):
        t = x / 767.0
        alpha = int(175 * max(0.0, 1.0 - t / 0.45) ** 1.4) + 22
        grad.putpixel((x, 0), min(210, alpha))
    left_mask = grad.resize((768, 512), Image.Resampling.BILINEAR)
    left_scrim = Image.new("RGBA", (768, 512), (18, 21, 24, 255))
    left_scrim.putalpha(left_mask)
    comp = Image.alpha_composite(graded, left_scrim)

    if emblem_path and emblem_path.exists():
        # Subtle dark radial backing & compass rings on right-center (x=510, y=256)
        cx, cy = 515, 256
        backing = Image.new("RGBA", (768, 512), (0, 0, 0, 0))
        bdraw = ImageDraw.Draw(backing)
        bdraw.ellipse([cx - 175, cy - 175, cx + 175, cy + 175], fill=(16, 20, 24, 155))
        backing = backing.filter(ImageFilter.GaussianBlur(radius=24))
        comp = Image.alpha_composite(comp, backing)

        ring_layer = Image.new("RGBA", (768, 512), (0, 0, 0, 0))
        rdraw = ImageDraw.Draw(ring_layer)
        rdraw.ellipse([cx - 148, cy - 148, cx + 148, cy + 148], outline=(216, 166, 87, 130), width=2)
        rdraw.ellipse([cx - 162, cy - 162, cx + 162, cy + 162], outline=(59, 168, 122, 95), width=2)
        comp = Image.alpha_composite(comp, ring_layer)

        with Image.open(emblem_path) as emb:
            emb_rgba = emb.convert("RGBA")
            emb_rgba.thumbnail((236, 236), Image.Resampling.LANCZOS)
            # Soft drop shadow under emblem
            shadow_alpha = emb_rgba.getchannel("A").filter(ImageFilter.GaussianBlur(radius=10))
            shadow = Image.new("RGBA", emb_rgba.size, (0, 0, 0, 175))
            shadow.putalpha(ImageChops.multiply(shadow_alpha, Image.new("L", emb_rgba.size, 190)))
            ex = cx - emb_rgba.width // 2
            ey = cy - emb_rgba.height // 2
            comp.alpha_composite(shadow, (ex + 3, ey + 6))
            comp.alpha_composite(emb_rgba, (ex, ey))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    comp.convert("RGB").save(out_path, "PNG")


def write_sources_md(wm_meta: dict[str, dict[str, Any]]) -> None:
    lines = [
        "# Attribution & Non-AI Provenance (`expedition-crafted`)",
        "",
        "Every asset in **`expedition-crafted`** is 100% **non-AI generated**, deterministically assembled by [`build-masters.py`](build-masters.py) from open-source human-drawn icons, hand-coded geometric SVG emblems, and Wikimedia Commons Featured Pictures photography.",
        "",
        "## 1. Hand-Coded Geometric Vectors (Original, CC0)",
        "- `brand/crest-emblem.png` — 8-point Expedition Compass Rose Crest (inline SVG)",
        "- `brand/crest-wide.png` — Horizontal Expedition Crest + Cinzel Wordmark Lockup (ImageMagick + inline SVG crest)",
        "- `boot/plymouth-spinner.png` — 12-point Radially Symmetrical Arcane Compass Ring (inline SVG)",
        "",
        "## 2. Official Software Logos (MIT / Apache-2.0 / Brand Assets)",
        "| Slot | Upstream Source |",
        "|---|---|",
    ]
    for slot, (spec, label) in sorted(OFFICIAL_LOGOS.items()):
        lines.append(f"| `icons/{slot}` | {label} (`{spec}`) |")

    lines += [
        "",
        "## 3. Expedition Medallion & Error Vignette Vector Icons (`game-icons.net` CC BY 3.0 & `Lucide` ISC)",
        "| Slot | Upstream Icon |",
        "|---|---|",
    ]
    for slot, (spec, _accent, label) in sorted(MEDALLION_ICONS.items()):
        lines.append(f"| `icons/{slot}` | {label} (`iconify:{spec}`) |")
    for slot, (spec, _accent) in sorted(ERROR_VIGNETTES.items()):
        lines.append(f"| `errors/{slot}` | game-icons.net (CC BY 3.0) — `iconify:{spec}` |")

    lines += [
        "",
        "## 4. Curated Photography (Wikimedia Commons Featured Pictures)",
        "| Key | Photograph | Photographer / Artist | License |",
        "|---|---|---|---|",
    ]
    for key in sorted(wm_meta):
        info = wm_meta[key]
        artist = info["artist"].replace("|", "\\|")
        title = info["title"].replace("|", "\\|")
        lines.append(f"| `{key}` | [{title}]({info['descriptionurl']}) | {artist} | {info['license']} |")

    lines += [
        "",
        "## 5. Auto-Derived Greyscale `shadow-*` Assets",
        "The 4 `shadow-*` icons (`host-shadow-knight/warrior/paladin/barbarian.png`) and 4 `shadow-*` SSH banners (`shadow-knight/warrior/paladin/barbarian.png`) are automatically derived in perceptual Rec.709 greyscale (with brushed-silver banner typography) by `Themes/build-and-sync.sh` from their non-shadow counterparts.",
        "",
    ]
    (THEME_DIR / "SOURCES.md").write_text("\n".join(lines), encoding="utf-8")


# ---------------------------------------------------------------------------
# Main build pipeline
# ---------------------------------------------------------------------------
def main() -> int:
    ap = argparse.ArgumentParser(description="Build 100% non-AI masters for expedition-crafted theme.")
    ap.add_argument("--output-root", type=Path, default=DEFAULT_OUTPUT_ROOT)
    ap.add_argument("--only", action="append", default=[], help="Categories to build: brand, icons, ssh-banners, backdrops, errors, devices, boot")
    ap.add_argument("--force", action="store_true", help="Overwrite existing master PNGs")
    args = ap.parse_args()

    out_dir = args.output_root / THEME_SLUG
    cache_dir = out_dir / ".cache"
    out_dir.mkdir(parents=True, exist_ok=True)
    only = set(args.only)

    def want(cat: str) -> bool:
        return not only or cat in only

    # Fetch Wikimedia metadata once if any photo-backed category is requested
    need_photos = any(want(c) for c in ("ssh-banners", "backdrops", "devices", "boot"))
    wm_meta: dict[str, dict[str, Any]] = {}
    if need_photos or not (THEME_DIR / "SOURCES.md").exists():
        wm_meta = fetch_wm_metadata(cache_dir)
        write_sources_md(wm_meta)

    # 1. BRAND (4)
    if want("brand"):
        print("==> Building brand/ (4 masters)...")
        crest_path = out_dir / "brand" / "crest-emblem.png"
        if args.force or not crest_path.exists():
            render_svg_to_png(build_crest_emblem_svg(), crest_path, 1024, 1024)

        wide_path = out_dir / "brand" / "crest-wide.png"
        if args.force or not wide_path.exists():
            build_crest_wide_lockup(crest_path, wide_path)

        owner_path = out_dir / "brand" / "avatar-owner.png"
        if args.force or not owner_path.exists():
            svg = fetch_svg_cached(cache_dir, "iconify:game-icons/hooded-figure")
            render_svg_to_png(build_avatar_svg(svg, "owner"), owner_path, 1024, 1024)

        default_path = out_dir / "brand" / "avatar-default.png"
        if args.force or not default_path.exists():
            svg = fetch_svg_cached(cache_dir, "iconify:game-icons/cloak")
            render_svg_to_png(build_avatar_svg(svg, "default"), default_path, 1024, 1024)

    # 2. ICONS (43 masters; 4 shadow-* auto-derived by build-and-sync.sh)
    if want("icons"):
        print(f"==> Building icons/ ({len(OFFICIAL_LOGOS) + len(MEDALLION_ICONS)} masters)...")
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            for fname, (spec, _label) in OFFICIAL_LOGOS.items():
                dst = out_dir / "icons" / fname
                if dst.exists() and not args.force:
                    continue
                if spec.startswith("url:") and not spec.lower().endswith(".svg"):
                    raw_png = fetch_binary_cached(cache_dir, spec)
                else:
                    svg = fetch_svg_cached(cache_dir, spec)
                    raw_png = td_path / fname
                    render_svg_to_png(svg, raw_png, 1024, 1024)
                normalize_icon_to_square(raw_png, dst, size=1024, fill_pct=0.86)

            for fname, (icon_path, accent, _label) in MEDALLION_ICONS.items():
                dst = out_dir / "icons" / fname
                if dst.exists() and not args.force:
                    continue
                svg = fetch_svg_cached(cache_dir, f"iconify:{icon_path}")
                is_stroke = icon_path.startswith("lucide/")
                med_svg = build_medallion_svg(svg, accent=accent, is_stroke_icon=is_stroke)
                render_svg_to_png(med_svg, dst, 1024, 1024)

    # 3. ERRORS (7)
    if want("errors"):
        print(f"==> Building errors/ ({len(ERROR_VIGNETTES)} masters)...")
        for fname, (icon_path, accent) in ERROR_VIGNETTES.items():
            dst = out_dir / "errors" / fname
            if dst.exists() and not args.force:
                continue
            svg = fetch_svg_cached(cache_dir, f"iconify:{icon_path}")
            vig_svg = build_error_vignette_svg(svg, accent=accent)
            render_svg_to_png(vig_svg, dst, 1024, 1024)

    # 4. BACKDROPS (13)
    if want("backdrops"):
        print(f"==> Building backdrops/ ({len(BACKDROP_RECIPES)} masters)...")
        crest_path = out_dir / "brand" / "crest-emblem.png"
        for fname, (photo_key, w, h, scrim, tint) in BACKDROP_RECIPES.items():
            dst = out_dir / "backdrops" / fname
            if dst.exists() and not args.force:
                continue
            photo = fetch_wm_photo(cache_dir, wm_meta, photo_key)
            with Image.open(photo) as raw:
                cropped = crop_cover(raw, w, h)
            graded = grade_expedition_photo(cropped, tint_strength=tint, brightness=0.76)
            comp = apply_scrim(graded, scrim)
            if scrim == "og_crest" and crest_path.exists():
                with Image.open(crest_path) as crest:
                    c = crest.convert("RGBA")
                    c.thumbnail((340, 340), Image.Resampling.LANCZOS)
                    comp.alpha_composite(c, ((w - c.width) // 2, (h - c.height) // 2))
            dst.parent.mkdir(parents=True, exist_ok=True)
            comp.convert("RGB").save(dst, "PNG")

    # 5. DEVICES (6)
    if want("devices"):
        print(f"==> Building devices/ ({len(DEVICE_RECIPES)} masters)...")
        for fname, (photo_key, w, h, scrim, tint) in DEVICE_RECIPES.items():
            dst = out_dir / "devices" / fname
            if dst.exists() and not args.force:
                continue
            photo = fetch_wm_photo(cache_dir, wm_meta, photo_key)
            with Image.open(photo) as raw:
                cropped = crop_cover(raw, w, h)
            graded = grade_expedition_photo(cropped, tint_strength=tint, brightness=0.82)
            comp = apply_scrim(graded, scrim)
            dst.parent.mkdir(parents=True, exist_ok=True)
            comp.convert("RGB").save(dst, "PNG")

    # 6. SSH BANNERS (18 canonical masters; shadow-* derived automatically in greyscale)
    if want("ssh-banners"):
        print(f"==> Building ssh-banners/ ({len(SSH_BANNER_RECIPES)} masters)...")
        for fname, (photo_key, emblem_file) in SSH_BANNER_RECIPES.items():
            dst = out_dir / "ssh-banners" / fname
            if dst.exists() and not args.force:
                continue
            photo = fetch_wm_photo(cache_dir, wm_meta, photo_key)
            emblem_path = out_dir / "icons" / emblem_file if emblem_file else None
            compose_ssh_banner(photo, emblem_path, dst)

    # 7. BOOT (2)
    if want("boot"):
        print("==> Building boot/ (2 masters)...")
        grub_path = out_dir / "boot" / "grub-splash.png"
        if args.force or not grub_path.exists():
            photo = fetch_wm_photo(cache_dir, wm_meta, "zhangjiajie")
            with Image.open(photo) as raw:
                cropped = crop_cover(raw, 1920, 1080, anchor_y=0.75)
            graded = grade_expedition_photo(cropped, tint_strength=0.45, brightness=0.74)
            comp = apply_scrim(graded, "grub_boot")
            grub_path.parent.mkdir(parents=True, exist_ok=True)
            comp.convert("RGB").save(grub_path, "PNG")

        spin_path = out_dir / "boot" / "plymouth-spinner.png"
        if args.force or not spin_path.exists():
            render_svg_to_png(build_plymouth_spinner_svg(), spin_path, 1024, 1024)

    print(f"Done! Non-AI masters written to {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
