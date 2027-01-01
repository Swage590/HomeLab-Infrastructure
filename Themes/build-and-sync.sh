#!/usr/bin/env bash
set -euo pipefail

# Build derived homelab theme assets from raw masters on CephFS and publish to active/.
# Canonical slot registry & SSH banner stamps are read from Themes/slots.yaml (single source of truth).
#
# Usage:
#   ./build-and-sync.sh <theme-name>                  # Incremental build & publish to active/
#   ./build-and-sync.sh <theme-name> --force          # Force full rebuild of all assets
#   ./build-and-sync.sh <theme-name> --prune          # Build + remove orphaned files in active/
#   ./build-and-sync.sh <theme-name> --force --prune  # Full rebuild + prune orphans
#   ./build-and-sync.sh <theme-name> --status         # Report generated vs. missing master slots

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
THEMES_ROOT="${THEMES_ROOT:-/mnt/sharedrive/Lab/themes}"
THEME="expedition-colored-pencil"
STATUS_ONLY=0
FORCE_BUILD=0
PRUNE_ORPHANS=0

if [[ $# -gt 0 && "${1}" != --* ]]; then
  THEME="${1}"
  shift
fi

while [[ $# -gt 0 ]]; do
  case "${1}" in
    --status) STATUS_ONLY=1 ;;
    --force)  FORCE_BUILD=1 ;;
    --prune)  PRUNE_ORPHANS=1 ;;
    -h|--help)
      sed -n '4,12p' "${BASH_SOURCE[0]}" | sed 's/^# \?//'
      exit 0
      ;;
    *)
      echo "Error: Unknown flag '${1}'" >&2
      exit 1
      ;;
  esac
  shift
done

SRC_DIR="${THEMES_ROOT}/${THEME}"
ACTIVE_DIR="${THEMES_ROOT}/active"
MANIFEST="${SCRIPT_DIR}/themes/${THEME}/theme.yaml"
SLOTS_YAML="${SCRIPT_DIR}/slots.yaml"

REMBG_MODEL="${REMBG_MODEL:-birefnet-general-lite}"
REMBG_PYTHON="${REMBG_PYTHON:-}"
if [[ -z "${REMBG_PYTHON}" ]]; then
  if [[ -x "${HOME}/llama-worker/rembg-venv/bin/python3" ]]; then
    REMBG_PYTHON="${HOME}/llama-worker/rembg-venv/bin/python3"
  elif python3 -c "import rembg" 2>/dev/null; then
    REMBG_PYTHON="python3"
  fi
fi

if [[ ! -f "${MANIFEST}" ]]; then
  echo "Error: Theme manifest not found: ${MANIFEST}" >&2
  exit 1
fi

if [[ ! -f "${SLOTS_YAML}" ]]; then
  echo "Error: Canonical slot registry not found: ${SLOTS_YAML}" >&2
  exit 1
fi

if [[ ! -d "${SRC_DIR}" ]]; then
  echo "Error: CephFS theme directory not found: ${SRC_DIR}" >&2
  exit 1
fi

check_status() {
  python3 - "${SLOTS_YAML}" "${SRC_DIR}" <<'PY'
import os, sys, yaml

slots_path, src_dir = sys.argv[1], sys.argv[2]
with open(slots_path, "r", encoding="utf-8") as f:
    doc = yaml.safe_load(f) or {}

slots = doc.get("slots") or {}
stamps = doc.get("banner_stamps") or {}
total = 0
present = 0
derived_total = 0
print(f"Theme master audit: {src_dir}\n")
for sec, items in slots.items():
    sec_present = 0
    sec_required = 0
    sec_derived = 0
    missing = []
    for entry in items or []:
        if isinstance(entry, dict) and entry.get("derived_from"):
            sec_derived += 1
            derived_total += 1
            continue
        fname = entry["file"] if isinstance(entry, dict) else str(entry)
        total += 1
        sec_required += 1
        p = os.path.join(src_dir, sec, fname)
        if os.path.isfile(p):
            present += 1
            sec_present += 1
        else:
            missing.append(fname)
    if sec == "ssh-banners":
        gray_banners = sum(
            1
            for entries in stamps.values()
            for e in (entries or [])
            if isinstance(e, dict) and e.get("grayscale")
        )
        sec_derived += gray_banners
        derived_total += gray_banners
    status = "OK" if not missing else f"{len(missing)} missing"
    extra = f"  [+{sec_derived} auto-derived greyscale]" if sec_derived else ""
    print(f"  {sec:12s}: {sec_present:2d}/{sec_required:2d}  ({status}){extra}")
    if missing and len(missing) <= 8:
        for m in missing:
            print(f"      - missing: {sec}/{m}")
    elif missing:
        for m in missing[:5]:
            print(f"      - missing: {sec}/{m}")
        print(f"      - ... and {len(missing) - 5} more")

bd_dir = os.path.join(src_dir, "backdrops")
if os.path.isdir(bd_dir):
    emby_cards = sorted(f for f in os.listdir(bd_dir) if f.startswith("emby-lib-"))
    if emby_cards:
        print(f"\n  Extra Emby library cards found: {len(emby_cards)}")
        for c in emby_cards:
            print(f"      + backdrops/{c}")

print(f"\nTotal canonical slots ready: {present}/{total} (+{derived_total} auto-derived greyscale)")
PY
}

if [[ "${STATUS_ONLY}" == "1" ]]; then
  check_status
  exit 0
fi

if ! command -v magick >/dev/null 2>&1; then
  echo "Error: ImageMagick 'magick' is required." >&2
  exit 1
fi

echo "Building theme '${THEME}' -> ${ACTIVE_DIR}"
mkdir -p "${ACTIVE_DIR}"/{brand,icons,ssh-banners,backdrops,errors,devices,boot}

WORK_TMP="$(mktemp -d)"
trap 'rm -rf "${WORK_TMP}"' EXIT

# Force full rebuild when switching active themes or when --force is passed
PREV_THEME="$(cat "${ACTIVE_DIR}/.active-theme" 2>/dev/null || true)"
if [[ "${PREV_THEME}" != "${THEME}" ]]; then
  FORCE_BUILD=1
fi

needs_build() {
  local src="$1"
  local dst="$2"
  [[ "${FORCE_BUILD}" == "1" ]] && return 0
  [[ ! -f "${dst}" ]] && return 0
  [[ "${src}" -nt "${dst}" ]] && return 0
  return 1
}

# List canonical master filenames declared under a category in Themes/slots.yaml (excluding derived_from slots)
list_slot_files() {
  local category="$1"
  python3 - "${SLOTS_YAML}" "${category}" <<'PY'
import sys, yaml
with open(sys.argv[1], "r", encoding="utf-8") as f:
    doc = yaml.safe_load(f) or {}
for entry in (doc.get("slots") or {}).get(sys.argv[2]) or []:
    if isinstance(entry, dict) and entry.get("derived_from"):
        continue
    print(entry["file"] if isinstance(entry, dict) else str(entry))
PY
}

# List derived slots declared under a category as: file<TAB>derived_from<TAB>filter
list_derived_slots() {
  local category="$1"
  python3 - "${SLOTS_YAML}" "${category}" <<'PY'
import sys, yaml
with open(sys.argv[1], "r", encoding="utf-8") as f:
    doc = yaml.safe_load(f) or {}
for entry in (doc.get("slots") or {}).get(sys.argv[2]) or []:
    if isinstance(entry, dict) and entry.get("derived_from"):
        print(f"{entry['file']}\t{entry['derived_from']}\t{entry.get('filter', 'grayscale')}")
PY
}

# Detect fonts for SSH banner typography (falls back to shared Cinzel if theme doesn't bundle one)
TITLE_FONT="${SCRIPT_DIR}/themes/${THEME}/fonts/Cinzel.ttf"
if [[ ! -f "${TITLE_FONT}" && -f "${SCRIPT_DIR}/themes/expedition-colored-pencil/fonts/Cinzel.ttf" ]]; then
  TITLE_FONT="${SCRIPT_DIR}/themes/expedition-colored-pencil/fonts/Cinzel.ttf"
fi
if [[ ! -f "${TITLE_FONT}" ]]; then
  TITLE_FONT="$(magick -list font 2>/dev/null | awk '/Font:/{print $2}' | grep -E '^(DejaVu-Serif-Bold|Liberation-Serif-Bold|DejaVu-Sans-Bold)$' | head -n1 || echo DejaVu-Sans-Bold)"
fi
SANS_FONT="$(magick -list font 2>/dev/null | awk '/Font:/{print $2}' | grep -E '^(DejaVu-Sans|Liberation-Sans|Noto-Sans)$' | head -n1 || echo DejaVu-Sans)"

# Core-protected soft-halo dark-background matting fallback (and hollow-center spinner cutout).
# Leaves images that already contain real alpha transparency untouched.
matte_dark_bg() {
  local src="$1"
  local dst="$2"
  local hollow_center="${3:-0}"
  local has_alpha
  has_alpha=$(magick "${src}" -format '%[fx:(channels>3 && mean.a<0.99)?1:0]' info: 2>/dev/null || echo 0)
  if [[ "${has_alpha}" == "1" ]]; then
    cp "${src}" "${dst}"
    return 0
  fi
  local bg
  bg=$(magick "${src}" \( +clone -crop 16x16+0+0 \) -delete 0 -resize 1x1! -format '%[pixel:p{0,0}]' info:)
  local draw_args=(-draw "color 0,0 floodfill")
  if [[ "${hollow_center}" == "1" ]]; then
    local cx cy
    cx=$(magick "${src}" -format '%[fx:int(w/2)+4]' info:)
    cy=$(magick "${src}" -format '%[fx:int(h/2)+4]' info:)
    draw_args+=(-draw "color ${cx},${cy} floodfill")
  fi
  magick "${src}" -bordercolor "${bg}" -border 4 \
    \( +clone -blur 0x1.2 \
       -alpha set -fuzz 4.5% -fill none "${draw_args[@]}" \
       -alpha extract -morphology Close Disk:4 -morphology Open Disk:1.5 \) \
    \( -clone 0 \( -clone 0 -fill "${bg}" -colorize 100 \) -compose Difference -composite \
       -colorspace Gray -level 3%,18% -blur 0x1.5 \) \
    \( -clone 1 -blur 0x2.0 -clone 2 -compose Multiply -composite -level 0%,88% \) \
    \( -clone 1 -morphology Erode Disk:10 -blur 0x4.0 \) \
    \( -clone 3 -clone 4 -compose Lighten -composite \) \
    -delete 1,2,3,4 \
    -alpha off -compose CopyOpacity -composite -shave 4x4 "${dst}"
}

# Batch neural cutout using a single loaded rembg ONNX session (fast, zero dark box remnants).
# Input: newline-delimited "src\tdst" manifest file.
run_rembg_batch() {
  local jobs_file="$1"
  [[ ! -s "${jobs_file}" ]] && return 0

  if [[ -n "${REMBG_PYTHON}" ]]; then
    local count
    count=$(wc -l < "${jobs_file}")
    echo "Running neural rembg (${REMBG_MODEL}) cutout on ${count} asset(s)..."
    "${REMBG_PYTHON}" - "${REMBG_MODEL}" "${jobs_file}" <<'PY'
import sys, time
from pathlib import Path
from PIL import Image

model_name = sys.argv[1]
jobs_path = Path(sys.argv[2])
t0 = time.monotonic()

jobs = []
for line in jobs_path.read_text(encoding="utf-8").splitlines():
    if not line.strip():
        continue
    src, dst = line.split("\t", 1)
    jobs.append((Path(src), Path(dst)))

session = None
remove_fn = None
cut_count = 0
for idx, (src, dst) in enumerate(jobs, 1):
    with Image.open(src) as im:
        im_rgba = im.convert("RGBA")
        # Keep images that already contain real transparency (skips loading rembg ONNX for transparent themes)
        alpha = im_rgba.getchannel("A")
        extrema = alpha.getextrema()
        if extrema[0] < 250:
            im_rgba.save(dst, "PNG")
            continue
        if session is None:
            from rembg import new_session, remove as _remove
            session = new_session(model_name)
            remove_fn = _remove
        out = remove_fn(im_rgba, session=session, post_process_mask=True)
        out.save(dst, "PNG")
        cut_count += 1
    if idx % 10 == 0 or idx == len(jobs):
        print(f"  [rembg] {idx}/{len(jobs)} complete ({cut_count} matted, {time.monotonic() - t0:.1f}s)")
if cut_count == 0:
    print(f"  [rembg] skipped — all {len(jobs)} asset(s) already transparent ({time.monotonic() - t0:.1f}s)")
PY
  else
    echo "[warn] rembg not installed; falling back to ImageMagick matte_dark_bg."
    while IFS=$'\t' read -r src dst; do
      [[ -z "${src}" ]] && continue
      matte_dark_bg "${src}" "${dst}"
    done < "${jobs_file}"
  fi
}

# Trim faint transparent margins (alpha < 15%) and zoom subject to fill ~94% of a square canvas
fit_trimmed_square() {
  local src="$1"
  local dst="$2"
  local size="$3"
  local fill_pct="${4:-94}"
  local inner=$(( size * fill_pct / 100 ))
  local bbox
  bbox=$(magick "${src}" -alpha extract -threshold 15% -format '%@' info: 2>/dev/null || true)
  if [[ -n "${bbox}" && "${bbox}" != "0x0+0+0" ]]; then
    magick "${src}" -crop "${bbox}" +repage -resize "${inner}x${inner}" -background none -gravity center -extent "${size}x${size}" PNG32:"${dst}"
  else
    magick "${src}" -resize "${size}x${size}" PNG32:"${dst}"
  fi
}

# Trim faint transparent margins and fit tightly inside a WxH box (for wide logos like Proxmox 172x30)
fit_trimmed_rect() {
  local src="$1"
  local dst="$2"
  local w="$3"
  local h="$4"
  local bbox
  bbox=$(magick "${src}" -alpha extract -threshold 15% -format '%@' info: 2>/dev/null || true)
  if [[ -n "${bbox}" && "${bbox}" != "0x0+0+0" ]]; then
    magick "${src}" -crop "${bbox}" +repage -resize "${w}x${h}" -background none -gravity center -extent "${w}x${h}" PNG32:"${dst}"
  else
    magick "${src}" -resize "${w}x${h}" -background none -gravity center -extent "${w}x${h}" PNG32:"${dst}"
  fi
}

# Compile-time SSH banner renderer:
#   - Places right-composed 768x512 master art on the right 75% of a 1024x512 transparent canvas
#   - Smooth S-curve left transparency fade (0% opaque for x<=266 -> 100% opaque by x=553)
#   - Soft 18px outer edge feather on top/bottom/right so it melts cleanly into any terminal bg
#   - Stamps burnished-gold Cinzel host title + emerald glow + subtle gold divider + tracked subtitle
#   - When grayscale=1 (shadow-* hosts): converts artwork to Rec.709 greyscale and uses brushed silver/monochrome typography
stamp_ssh_banner() {
  local src="$1"
  local dst="$2"
  local title="$3"
  local subtitle="$4"
  local grayscale="${5:-0}"

  local len=${#title}
  local title_pt=58
  if (( len > 14 )); then
    title_pt=40
  elif (( len > 12 )); then
    title_pt=44
  elif (( len > 10 )); then
    title_pt=50
  fi

  local art_layer="${WORK_TMP}/banner-art.png"
  local rule_layer="${WORK_TMP}/banner-rule.png"

  local rule_color="#D8A657"
  local glow_color="rgba(59,168,122,0.55)"
  local title_fill="#E5B96A"
  local title_stroke="#8C6122"
  local sub_fill="#5FD49E"
  local -a art_filters=()

  if [[ "${grayscale}" == "1" ]]; then
    rule_color="#A8B2BF"
    glow_color="rgba(176,186,200,0.42)"
    title_fill="#E2E6EC"
    title_stroke="#6C7684"
    sub_fill="#B4BECB"
    art_filters=(-grayscale Rec709Luminance -colorspace sRGB)
  fi

  # 1. Right-aligned 768x512 art on 1024x512 transparent canvas with smooth left fade + outer feather
  magick -size 1024x512 xc:none \
    \( "${src}" -resize 768x512^ -gravity center -extent 768x512 "${art_filters[@]}" \) \
    -gravity east -composite \
    \( \
      \( -size 512x1024 gradient:white-black -rotate 90 -level 26%,54% -sigmoidal-contrast 4,50% \) \
      \( -size 1024x512 xc:white -bordercolor black -shave 18x18 -border 18x18 -blur 0x12 \) \
      -compose Multiply -composite \
    \) \
    -alpha off -compose CopyOpacity -composite \
    PNG32:"${art_layer}"

  # 2. Delicate accent horizontal rule (300x2, opaque left -> transparent right)
  magick -size 300x2 xc:"${rule_color}" \
    \( -size 2x300 gradient:black-white -rotate 90 -level 0%,95% \) \
    -alpha off -compose CopyOpacity -composite \
    PNG32:"${rule_layer}"

  # 3. Composite typography layers (ambient glow + dark drop shadow + title + subtitle)
  magick "${art_layer}" \
    \( -size 1024x512 xc:none -font "${TITLE_FONT}" -pointsize "${title_pt}" \
       -fill "${glow_color}" -gravity west -annotate +44-16 "${title}" -blur 0x9 \) \
    -compose Over -composite \
    \( -size 1024x512 xc:none -font "${TITLE_FONT}" -pointsize "${title_pt}" \
       -fill "rgba(8,10,12,0.88)" -gravity west -annotate +46-13 "${title}" -blur 0x3 \) \
    -compose Over -composite \
    \( -size 1024x512 xc:none -font "${TITLE_FONT}" -pointsize "${title_pt}" \
       -fill "${title_fill}" -stroke "${title_stroke}" -strokewidth 0.6 \
       -gravity west -annotate +44-16 "${title}" \) \
    -compose Over -composite \
    "${rule_layer}" -gravity west -geometry +46+22 -compose Over -composite \
    \( -size 1024x512 xc:none -font "${SANS_FONT}" -pointsize 14 -kerning 2.6 \
       -fill "rgba(8,10,12,0.85)" -gravity west -annotate +47+46 "${subtitle}" -blur 0x2 \) \
    -compose Over -composite \
    \( -size 1024x512 xc:none -font "${SANS_FONT}" -pointsize 14 -kerning 2.6 \
       -fill "${sub_fill}" -gravity west -annotate +46+45 "${subtitle}" \) \
    -compose Over -composite \
    -strip PNG32:"${dst}"
}

# Remove built files in active/ that are no longer declared in Themes/slots.yaml (plus emby-lib-* extras)
prune_active() {
  python3 - "${SLOTS_YAML}" "${SRC_DIR}" "${ACTIVE_DIR}" <<'PY'
import os, sys, yaml
from pathlib import Path

slots_yaml, src_dir, active_dir = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
doc = yaml.safe_load(slots_yaml.read_text(encoding="utf-8")) or {}
slots = doc.get("slots") or {}
stamps = doc.get("banner_stamps") or {}

def slot_files(cat: str) -> list[str]:
    return [e["file"] if isinstance(e, dict) else str(e) for e in (slots.get(cat) or [])]

expected: set[str] = set()

# brand & derived boot assets from crest-emblem
brand_files = set(slot_files("brand"))
if "crest-emblem.png" in brand_files:
    expected.update({
        "brand/crest-emblem.png",
        "brand/favicon-512.png",
        "brand/apple-touch-icon.png",
        "brand/favicon.ico",
        "boot/plymouth-emblem.png",
        "boot/ovmf-splash.bmp",
    })
if "crest-wide.png" in brand_files:
    expected.update({"brand/crest-wide.png", "brand/proxmox-logo.png"})
for f in brand_files - {"crest-emblem.png", "crest-wide.png"}:
    expected.add(f"brand/{f}")

# icons
for f in slot_files("icons"):
    base = Path(f).stem
    expected.update({f"icons/{base}.png", f"icons/{base}-128.png", f"icons/{base}.ico"})

# ssh-banners (declared masters & their stamps)
banner_masters = set(slot_files("ssh-banners"))
for master, entries in stamps.items():
    if master not in banner_masters:
        continue
    for entry in entries or []:
        out = entry["out"]
        expected.add(f"ssh-banners/{out}")
        expected.add(f"ssh-banners/{out.lower()}")

# backdrops (canonical + any emby-lib-*.png masters present in SRC_DIR)
for f in slot_files("backdrops"):
    base = Path(f).stem
    if base == "blog-og":
        expected.add("backdrops/blog-og.png")
    elif base == "freeipa-login":
        expected.update({"backdrops/freeipa-login.jpg", "backdrops/freeipa-login.webp"})
    else:
        expected.add(f"backdrops/{base}.webp")
bd_src = src_dir / "backdrops"
if bd_src.is_dir():
    for p in bd_src.glob("emby-lib-*.png"):
        expected.add(f"backdrops/{p.stem}.webp")

# errors
for f in slot_files("errors"):
    base = Path(f).stem
    expected.update({f"errors/{base}.webp", f"errors/{base}.png"})

# devices
for f in slot_files("devices"):
    expected.add(f"devices/{f}")

# boot
for f in slot_files("boot"):
    expected.add(f"boot/{f}")

removed = 0
categories = ("brand", "icons", "ssh-banners", "backdrops", "errors", "devices", "boot")
for cat in categories:
    cat_dir = active_dir / cat
    if not cat_dir.is_dir():
        continue
    for p in sorted(cat_dir.iterdir()):
        if not p.is_file():
            continue
        rel = f"{cat}/{p.name}"
        if rel not in expected:
            p.unlink()
            print(f"  [prune] removed active/{rel}")
            removed += 1

print(f"Pruned {removed} orphaned file(s) from {active_dir}.")
PY
}

# 0. Queue all neural cutout jobs (crest-emblem, crest-wide, canonical icons) into ONE batch session
REMBG_JOBS="${WORK_TMP}/rembg-jobs.tsv"
: > "${REMBG_JOBS}"

BUILD_CREST_EMBLEM=0
if [[ -f "${SRC_DIR}/brand/crest-emblem.png" ]] && needs_build "${SRC_DIR}/brand/crest-emblem.png" "${ACTIVE_DIR}/brand/crest-emblem.png"; then
  BUILD_CREST_EMBLEM=1
  printf '%s\t%s\n' "${SRC_DIR}/brand/crest-emblem.png" "${WORK_TMP}/cut-crest-emblem.png" >> "${REMBG_JOBS}"
fi

BUILD_CREST_WIDE=0
if [[ -f "${SRC_DIR}/brand/crest-wide.png" ]] && needs_build "${SRC_DIR}/brand/crest-wide.png" "${ACTIVE_DIR}/brand/crest-wide.png"; then
  BUILD_CREST_WIDE=1
  printf '%s\t%s\n' "${SRC_DIR}/brand/crest-wide.png" "${WORK_TMP}/cut-crest-wide.png" >> "${REMBG_JOBS}"
fi

shopt -s nullglob
ICON_BASES=()
while IFS= read -r fname; do
  [[ -z "${fname}" ]] && continue
  src="${SRC_DIR}/icons/${fname}"
  [[ ! -f "${src}" ]] && continue
  base="${fname%.png}"
  if needs_build "${src}" "${ACTIVE_DIR}/icons/${base}.png"; then
    ICON_BASES+=("${base}")
    printf '%s\t%s\n' "${src}" "${WORK_TMP}/cut-icon-${base}.png" >> "${REMBG_JOBS}"
  fi
done < <(list_slot_files icons)

run_rembg_batch "${REMBG_JOBS}"

# 1. Brand identity + derived favicons, Proxmox header logo, OVMF BMP
if [[ "${BUILD_CREST_EMBLEM}" == "1" ]]; then
  cut_crest="${WORK_TMP}/cut-crest-emblem.png"
  fit_trimmed_square "${cut_crest}" "${ACTIVE_DIR}/brand/crest-emblem.png" 1024 94
  fit_trimmed_square "${cut_crest}" "${ACTIVE_DIR}/brand/favicon-512.png" 512 96
  fit_trimmed_square "${cut_crest}" "${ACTIVE_DIR}/brand/apple-touch-icon.png" 180 92
  magick "${ACTIVE_DIR}/brand/favicon-512.png" -define icon:auto-resize=64,48,32,16 "${ACTIVE_DIR}/brand/favicon.ico"
  fit_trimmed_square "${cut_crest}" "${ACTIVE_DIR}/boot/plymouth-emblem.png" 256 94
  # OVMF UEFI BIOS splash: 800x600 24-bit uncompressed BMP centered on pure black
  magick "${ACTIVE_DIR}/brand/crest-emblem.png" -resize 360x360 -background "#000000" -gravity center -extent 800x600 -alpha remove -type TrueColor BMP3:"${ACTIVE_DIR}/boot/ovmf-splash.bmp"
fi

if [[ "${BUILD_CREST_WIDE}" == "1" ]]; then
  cut_wide="${WORK_TMP}/cut-crest-wide.png"
  fit_trimmed_rect "${cut_wide}" "${ACTIVE_DIR}/brand/crest-wide.png" 1200 320
  fit_trimmed_rect "${cut_wide}" "${ACTIVE_DIR}/brand/proxmox-logo.png" 172 30
fi

while IFS= read -r f; do
  [[ -z "${f}" || "${f}" == "crest-emblem.png" || "${f}" == "crest-wide.png" ]] && continue
  if [[ -f "${SRC_DIR}/brand/${f}" ]] && needs_build "${SRC_DIR}/brand/${f}" "${ACTIVE_DIR}/brand/${f}"; then
    magick "${SRC_DIR}/brand/${f}" -resize 512x512 "${ACTIVE_DIR}/brand/${f}"
  fi
done < <(list_slot_files brand)

# 2. Canonical icons -> transparent neural-cutout, auto-zoomed 512px PNG + 128px PNG + multi-res ICO
for base in "${ICON_BASES[@]}"; do
  cut_icon="${WORK_TMP}/cut-icon-${base}.png"
  fit_trimmed_square "${cut_icon}" "${ACTIVE_DIR}/icons/${base}.png" 512 94
  fit_trimmed_square "${cut_icon}" "${ACTIVE_DIR}/icons/${base}-128.png" 128 96
  magick "${ACTIVE_DIR}/icons/${base}-128.png" -define icon:auto-resize=64,32,16 "${ACTIVE_DIR}/icons/${base}.ico"
done

# 2b. Auto-derived icons (e.g. shadow-* greyscale icons derived from their non-shadow counterpart)
while IFS=$'\t' read -r fname src_fname filter_name; do
  [[ -z "${fname}" ]] && continue
  base="${fname%.png}"
  src_base="${src_fname%.png}"
  src_512="${ACTIVE_DIR}/icons/${src_base}.png"
  src_128="${ACTIVE_DIR}/icons/${src_base}-128.png"
  dst_512="${ACTIVE_DIR}/icons/${base}.png"
  dst_128="${ACTIVE_DIR}/icons/${base}-128.png"
  dst_ico="${ACTIVE_DIR}/icons/${base}.ico"
  [[ ! -f "${src_512}" ]] && continue
  if needs_build "${src_512}" "${dst_512}" || [[ "${SLOTS_YAML}" -nt "${dst_512}" ]]; then
    if [[ "${filter_name}" == "grayscale" ]]; then
      magick "${src_512}" -grayscale Rec709Luminance -colorspace sRGB PNG32:"${dst_512}"
      magick "${src_128}" -grayscale Rec709Luminance -colorspace sRGB PNG32:"${dst_128}"
    else
      cp "${src_512}" "${dst_512}"
      cp "${src_128}" "${dst_128}"
    fi
    magick "${dst_128}" -define icon:auto-resize=64,32,16 "${dst_ico}"
  fi
done < <(list_derived_slots icons)

# 3. SSH timg banners -> 1024x512 RGBA transparent PNGs with left fade + Cinzel host typography
STAMP_LIST="${WORK_TMP}/banner-stamps.tsv"
python3 - "${SLOTS_YAML}" > "${STAMP_LIST}" <<'PY'
import sys, yaml
with open(sys.argv[1], "r", encoding="utf-8") as f:
    doc = yaml.safe_load(f) or {}
masters = {e["file"] if isinstance(e, dict) else str(e) for e in (doc.get("slots") or {}).get("ssh-banners") or []}
stamps = doc.get("banner_stamps") or {}
for master, entries in stamps.items():
    if master not in masters:
        continue
    for entry in entries or []:
        gray = "1" if entry.get("grayscale") else "0"
        print(f"{master}\t{entry['out']}\t{entry['title']}\t{entry.get('subtitle', '')}\t{gray}")
PY

while IFS=$'\t' read -r master out title subtitle grayscale; do
  [[ -z "${master}" ]] && continue
  src="${SRC_DIR}/ssh-banners/${master}"
  [[ ! -f "${src}" ]] && continue
  dst="${ACTIVE_DIR}/ssh-banners/${out}"
  lower_out="$(printf '%s' "${out}" | tr '[:upper:]' '[:lower:]')"
  if needs_build "${src}" "${dst}" || [[ "${SLOTS_YAML}" -nt "${dst}" ]]; then
    stamp_ssh_banner "${src}" "${dst}" "${title}" "${subtitle}" "${grayscale}"
  fi
  if [[ "${lower_out}" != "${out}" ]] && needs_build "${dst}" "${ACTIVE_DIR}/ssh-banners/${lower_out}"; then
    cp "${dst}" "${ACTIVE_DIR}/ssh-banners/${lower_out}"
  fi
done < "${STAMP_LIST}"

# 4. Backdrops -> optimized WebP (+ JPG for FreeIPA, PNG for blog-og)
while IFS= read -r fname; do
  [[ -z "${fname}" ]] && continue
  src="${SRC_DIR}/backdrops/${fname}"
  [[ ! -f "${src}" ]] && continue
  base="${fname%.png}"
  if [[ "${base}" == "blog-og" ]]; then
    needs_build "${src}" "${ACTIVE_DIR}/backdrops/blog-og.png" || continue
    magick "${src}" -resize 1200x630^ -gravity center -extent 1200x630 -strip "${ACTIVE_DIR}/backdrops/blog-og.png"
  elif [[ "${base}" == "freeipa-login" ]]; then
    needs_build "${src}" "${ACTIVE_DIR}/backdrops/freeipa-login.jpg" || continue
    magick "${src}" -resize 1920x1080^ -gravity center -extent 1920x1080 -quality 88 -strip "${ACTIVE_DIR}/backdrops/freeipa-login.jpg"
    magick "${src}" -resize 1920x1080^ -gravity center -extent 1920x1080 -quality 86 "${ACTIVE_DIR}/backdrops/freeipa-login.webp"
  else
    needs_build "${src}" "${ACTIVE_DIR}/backdrops/${base}.webp" || continue
    magick "${src}" -resize 2560x1440\> -quality 86 "${ACTIVE_DIR}/backdrops/${base}.webp"
  fi
done < <(list_slot_files backdrops)

for src in "${SRC_DIR}"/backdrops/emby-lib-*.png; do
  base="$(basename "${src}" .png)"
  needs_build "${src}" "${ACTIVE_DIR}/backdrops/${base}.webp" || continue
  magick "${src}" -resize 1280x720^ -gravity center -extent 1280x720 -quality 86 "${ACTIVE_DIR}/backdrops/${base}.webp"
done

# 5. Traefik error vignettes -> 512px WebP + PNG
while IFS= read -r fname; do
  [[ -z "${fname}" ]] && continue
  src="${SRC_DIR}/errors/${fname}"
  [[ ! -f "${src}" ]] && continue
  base="${fname%.png}"
  needs_build "${src}" "${ACTIVE_DIR}/errors/${base}.webp" || continue
  magick "${src}" -resize 512x512 -quality 88 "${ACTIVE_DIR}/errors/${base}.webp"
  magick "${src}" -resize 512x512 "${ACTIVE_DIR}/errors/${base}.png"
done < <(list_slot_files errors)

# 6. Devices -> full-res PNG copies
while IFS= read -r fname; do
  [[ -z "${fname}" ]] && continue
  src="${SRC_DIR}/devices/${fname}"
  [[ ! -f "${src}" ]] && continue
  needs_build "${src}" "${ACTIVE_DIR}/devices/${fname}" || continue
  cp "${src}" "${ACTIVE_DIR}/devices/${fname}"
done < <(list_slot_files devices)

# 7. Boot assets -> non-interlaced 8-bit RGB GRUB PNG + 128px Plymouth spinner
if [[ -f "${SRC_DIR}/boot/grub-splash.png" ]] && needs_build "${SRC_DIR}/boot/grub-splash.png" "${ACTIVE_DIR}/boot/grub-splash.png"; then
  magick "${SRC_DIR}/boot/grub-splash.png" -resize 1920x1080^ -gravity center -extent 1920x1080 -interlace none -strip PNG24:"${ACTIVE_DIR}/boot/grub-splash.png"
fi
if [[ -f "${SRC_DIR}/boot/plymouth-spinner.png" ]] && needs_build "${SRC_DIR}/boot/plymouth-spinner.png" "${ACTIVE_DIR}/boot/plymouth-spinner.png"; then
  tmp_spin="${WORK_TMP}/cut-plymouth-spinner.png"
  matte_dark_bg "${SRC_DIR}/boot/plymouth-spinner.png" "${tmp_spin}" 1
  magick "${tmp_spin}" -resize 128x128 PNG32:"${ACTIVE_DIR}/boot/plymouth-spinner.png"
fi

# 8. Optional orphan pruning in active/
if [[ "${PRUNE_ORPHANS}" == "1" ]]; then
  prune_active
fi

# Ensure world-readable permissions for non-root k3s pods mounting CephFS RO
# (ignore EPERM on legacy UID 1000 files/dirs that already have world-read perms)
find "${ACTIVE_DIR}" -type d -exec chmod 755 {} + 2>/dev/null || true
find "${ACTIVE_DIR}" -type f -exec chmod 644 {} + 2>/dev/null || true

echo "${THEME}" > "${ACTIVE_DIR}/.active-theme"
chmod 644 "${ACTIVE_DIR}/.active-theme" 2>/dev/null || true
echo "Done! Active theme set to '${THEME}'."
check_status
