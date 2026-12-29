#!/usr/bin/env bash
set -euo pipefail

# Build derived homelab theme assets from raw masters on CephFS and publish to active/.
# Usage:
#   ./build-and-sync.sh <theme-name>           # Incremental build & publish to active/
#   ./build-and-sync.sh <theme-name> --force   # Force full rebuild of all assets
#   ./build-and-sync.sh <theme-name> --status  # Report generated vs. missing master slots

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
THEMES_ROOT="${THEMES_ROOT:-/mnt/sharedrive/Lab/themes}"
THEME="${1:-expedition-colored-pencil}"
MODE="${2:-build}"
FORCE_BUILD=0
[[ "${MODE}" == "--force" ]] && FORCE_BUILD=1

SRC_DIR="${THEMES_ROOT}/${THEME}"
ACTIVE_DIR="${THEMES_ROOT}/active"
MANIFEST="${SCRIPT_DIR}/themes/${THEME}/theme.yaml"

if [[ ! -f "${MANIFEST}" ]]; then
  echo "Error: Theme manifest not found: ${MANIFEST}" >&2
  exit 1
fi

if [[ ! -d "${SRC_DIR}" ]]; then
  echo "Error: CephFS theme directory not found: ${SRC_DIR}" >&2
  exit 1
fi

check_status() {
  python3 - "${MANIFEST}" "${SRC_DIR}" <<'PY'
import os, sys, re

manifest_path, src_dir = sys.argv[1], sys.argv[2]
with open(manifest_path) as f:
    lines = f.readlines()

in_slots = False
section = None
slots = {}
for raw in lines:
    line = raw.rstrip("\n")
    if line.startswith("slots:"):
        in_slots = True
        continue
    if not in_slots:
        continue
    if line and not line.startswith(" "):
        break
    m_sec = re.match(r"^  ([a-z0-9_-]+):\s*$", line)
    if m_sec:
        section = m_sec.group(1)
        slots[section] = []
        continue
    m_item = re.match(r"^    -\s+([^\s#]+)", line)
    if m_item and section:
        slots[section].append(m_item.group(1))

total = 0
present = 0
print(f"Theme master audit: {src_dir}\n")
for sec, items in slots.items():
    sec_present = 0
    missing = []
    for item in items:
        total += 1
        p = os.path.join(src_dir, sec, item)
        if os.path.isfile(p):
            present += 1
            sec_present += 1
        else:
            missing.append(item)
    status = "OK" if not missing else f"{len(missing)} missing"
    print(f"  {sec:12s}: {sec_present:2d}/{len(items):2d}  ({status})")
    if missing and len(missing) <= 8:
        for m in missing:
            print(f"      - missing: {sec}/{m}")
    elif missing:
        for m in missing[:5]:
            print(f"      - missing: {sec}/{m}")
        print(f"      - ... and {len(missing) - 5} more")

# Report any extra Emby library cards
bd_dir = os.path.join(src_dir, "backdrops")
if os.path.isdir(bd_dir):
    emby_cards = sorted(f for f in os.listdir(bd_dir) if f.startswith("emby-lib-"))
    if emby_cards:
        print(f"\n  Extra Emby library cards found: {len(emby_cards)}")
        for c in emby_cards:
            print(f"      + backdrops/{c}")

print(f"\nTotal canonical slots ready: {present}/{total}")
PY
}

if [[ "${MODE}" == "--status" ]]; then
  check_status
  exit 0
fi

if ! command -v magick >/dev/null 2>&1; then
  echo "Error: ImageMagick 'magick' is required." >&2
  exit 1
fi

echo "Building theme '${THEME}' -> ${ACTIVE_DIR}"
mkdir -p "${ACTIVE_DIR}"/{brand,icons,ssh-banners,backdrops,errors,devices,boot}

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

# Core-protected soft-halo dark-background matting for isolated icons/emblems.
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
    magick "${src}" -crop "${bbox}" +repage -resize "${inner}x${inner}" -background none -gravity center -extent "${size}x${size}" "${dst}"
  else
    magick "${src}" -resize "${size}x${size}" "${dst}"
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
    magick "${src}" -crop "${bbox}" +repage -resize "${w}x${h}" -background none -gravity center -extent "${w}x${h}" "${dst}"
  else
    magick "${src}" -resize "${w}x${h}" -background none -gravity center -extent "${w}x${h}" "${dst}"
  fi
}

# 1. Brand identity + derived favicons, Proxmox header logo, OVMF BMP
if [[ -f "${SRC_DIR}/brand/crest-emblem.png" ]] && needs_build "${SRC_DIR}/brand/crest-emblem.png" "${ACTIVE_DIR}/brand/crest-emblem.png"; then
  tmp_crest="$(mktemp --suffix=.png)"
  matte_dark_bg "${SRC_DIR}/brand/crest-emblem.png" "${tmp_crest}"
  fit_trimmed_square "${tmp_crest}" "${ACTIVE_DIR}/brand/crest-emblem.png" 1024 94
  fit_trimmed_square "${tmp_crest}" "${ACTIVE_DIR}/brand/favicon-512.png" 512 96
  fit_trimmed_square "${tmp_crest}" "${ACTIVE_DIR}/brand/apple-touch-icon.png" 180 92
  magick "${ACTIVE_DIR}/brand/favicon-512.png" -define icon:auto-resize=64,48,32,16 "${ACTIVE_DIR}/brand/favicon.ico"
  fit_trimmed_square "${tmp_crest}" "${ACTIVE_DIR}/boot/plymouth-emblem.png" 256 94
  # OVMF UEFI BIOS splash: 800x600 24-bit uncompressed BMP centered on pure black
  magick "${ACTIVE_DIR}/brand/crest-emblem.png" -resize 360x360 -background "#000000" -gravity center -extent 800x600 -alpha remove -type TrueColor BMP3:"${ACTIVE_DIR}/boot/ovmf-splash.bmp"
  rm -f "${tmp_crest}"
fi

if [[ -f "${SRC_DIR}/brand/crest-wide.png" ]] && needs_build "${SRC_DIR}/brand/crest-wide.png" "${ACTIVE_DIR}/brand/crest-wide.png"; then
  tmp_wide="$(mktemp --suffix=.png)"
  matte_dark_bg "${SRC_DIR}/brand/crest-wide.png" "${tmp_wide}"
  fit_trimmed_rect "${tmp_wide}" "${ACTIVE_DIR}/brand/crest-wide.png" 1200 320
  fit_trimmed_rect "${tmp_wide}" "${ACTIVE_DIR}/brand/proxmox-logo.png" 172 30
  rm -f "${tmp_wide}"
fi

for f in avatar-owner.png avatar-default.png; do
  if [[ -f "${SRC_DIR}/brand/${f}" ]] && needs_build "${SRC_DIR}/brand/${f}" "${ACTIVE_DIR}/brand/${f}"; then
    magick "${SRC_DIR}/brand/${f}" -resize 512x512 "${ACTIVE_DIR}/brand/${f}"
  fi
done

# 2. Canonical icons -> transparent matted, auto-zoomed 512px PNG + 128px PNG + multi-res ICO
shopt -s nullglob
for src in "${SRC_DIR}"/icons/*.png; do
  base="$(basename "${src}" .png)"
  needs_build "${src}" "${ACTIVE_DIR}/icons/${base}.png" || continue
  tmp_matted="$(mktemp --suffix=.png)"
  matte_dark_bg "${src}" "${tmp_matted}"
  fit_trimmed_square "${tmp_matted}" "${ACTIVE_DIR}/icons/${base}.png" 512 94
  fit_trimmed_square "${tmp_matted}" "${ACTIVE_DIR}/icons/${base}-128.png" 128 96
  magick "${ACTIVE_DIR}/icons/${base}-128.png" -define icon:auto-resize=64,32,16 "${ACTIVE_DIR}/icons/${base}.ico"
  rm -f "${tmp_matted}"
done

# 3. SSH timg banners -> 1024x512 8-bit RGB PNG (+ lowercase copy so Ansible hostname casing never mismatches)
for src in "${SRC_DIR}"/ssh-banners/*.png; do
  base="$(basename "${src}")"
  lower_base="$(printf '%s' "${base}" | tr '[:upper:]' '[:lower:]')"
  if needs_build "${src}" "${ACTIVE_DIR}/ssh-banners/${base}"; then
    magick "${src}" -resize 1024x512^ -gravity center -extent 1024x512 -strip PNG24:"${ACTIVE_DIR}/ssh-banners/${base}"
  fi
  if [[ "${lower_base}" != "${base}" ]] && needs_build "${ACTIVE_DIR}/ssh-banners/${base}" "${ACTIVE_DIR}/ssh-banners/${lower_base}"; then
    cp "${ACTIVE_DIR}/ssh-banners/${base}" "${ACTIVE_DIR}/ssh-banners/${lower_base}"
  fi
done
[[ -f "${ACTIVE_DIR}/ssh-banners/Vault.png" ]] && needs_build "${ACTIVE_DIR}/ssh-banners/Vault.png" "${ACTIVE_DIR}/ssh-banners/Vault-.png" && cp "${ACTIVE_DIR}/ssh-banners/Vault.png" "${ACTIVE_DIR}/ssh-banners/Vault-.png" || true
[[ -f "${ACTIVE_DIR}/ssh-banners/IPA.png" ]] && needs_build "${ACTIVE_DIR}/ssh-banners/IPA.png" "${ACTIVE_DIR}/ssh-banners/IPA-.png" && cp "${ACTIVE_DIR}/ssh-banners/IPA.png" "${ACTIVE_DIR}/ssh-banners/IPA-.png" || true

# 4. Backdrops -> optimized WebP (+ JPG for FreeIPA, PNG for blog-og)
for src in "${SRC_DIR}"/backdrops/*.png; do
  base="$(basename "${src}" .png)"
  if [[ "${base}" == "blog-og" ]]; then
    needs_build "${src}" "${ACTIVE_DIR}/backdrops/blog-og.png" || continue
    magick "${src}" -resize 1200x630^ -gravity center -extent 1200x630 -strip "${ACTIVE_DIR}/backdrops/blog-og.png"
  elif [[ "${base}" == "freeipa-login" ]]; then
    needs_build "${src}" "${ACTIVE_DIR}/backdrops/freeipa-login.jpg" || continue
    magick "${src}" -resize 1920x1080^ -gravity center -extent 1920x1080 -quality 88 -strip "${ACTIVE_DIR}/backdrops/freeipa-login.jpg"
    magick "${src}" -resize 1920x1080^ -gravity center -extent 1920x1080 -quality 86 "${ACTIVE_DIR}/backdrops/freeipa-login.webp"
  elif [[ "${base}" == emby-lib-* ]]; then
    needs_build "${src}" "${ACTIVE_DIR}/backdrops/${base}.webp" || continue
    magick "${src}" -resize 1280x720^ -gravity center -extent 1280x720 -quality 86 "${ACTIVE_DIR}/backdrops/${base}.webp"
  else
    needs_build "${src}" "${ACTIVE_DIR}/backdrops/${base}.webp" || continue
    magick "${src}" -resize 2560x1440\> -quality 86 "${ACTIVE_DIR}/backdrops/${base}.webp"
  fi
done

# 5. Traefik error vignettes -> 512px WebP + PNG
for src in "${SRC_DIR}"/errors/*.png; do
  base="$(basename "${src}" .png)"
  needs_build "${src}" "${ACTIVE_DIR}/errors/${base}.webp" || continue
  magick "${src}" -resize 512x512 -quality 88 "${ACTIVE_DIR}/errors/${base}.webp"
  magick "${src}" -resize 512x512 "${ACTIVE_DIR}/errors/${base}.png"
done

# 6. Devices -> full-res PNG copies
for src in "${SRC_DIR}"/devices/*.png; do
  base="$(basename "${src}")"
  needs_build "${src}" "${ACTIVE_DIR}/devices/${base}" || continue
  cp "${src}" "${ACTIVE_DIR}/devices/${base}"
done

# 7. Boot assets -> non-interlaced 8-bit RGB GRUB PNG + 128px Plymouth spinner
if [[ -f "${SRC_DIR}/boot/grub-splash.png" ]] && needs_build "${SRC_DIR}/boot/grub-splash.png" "${ACTIVE_DIR}/boot/grub-splash.png"; then
  magick "${SRC_DIR}/boot/grub-splash.png" -resize 1920x1080^ -gravity center -extent 1920x1080 -interlace none -strip PNG24:"${ACTIVE_DIR}/boot/grub-splash.png"
fi
if [[ -f "${SRC_DIR}/boot/plymouth-spinner.png" ]] && needs_build "${SRC_DIR}/boot/plymouth-spinner.png" "${ACTIVE_DIR}/boot/plymouth-spinner.png"; then
  tmp_spin="$(mktemp --suffix=.png)"
  matte_dark_bg "${SRC_DIR}/boot/plymouth-spinner.png" "${tmp_spin}" 1
  magick "${tmp_spin}" -resize 128x128 "${ACTIVE_DIR}/boot/plymouth-spinner.png"
  rm -f "${tmp_spin}"
fi

# Ensure world-readable permissions for non-root k3s pods mounting CephFS RO
find "${ACTIVE_DIR}" -type d -exec chmod 755 {} +
find "${ACTIVE_DIR}" -type f -exec chmod 644 {} +

echo "${THEME}" > "${ACTIVE_DIR}/.active-theme"
chmod 644 "${ACTIVE_DIR}/.active-theme"
echo "Done! Active theme set to '${THEME}'."
check_status
