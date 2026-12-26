# Themes (`HomeLab-Infrastructure/Themes`)

Theme-swappable branding manifests, Gemini prompt templates, CSS/HTML overlays, and build tooling for Swage's homelab (**Expedition** Proxmox cluster, k3s/Flux stack, workstations, and boot splashscreens).

## Storage Split (GitHub + CephFS)

- **This directory (`HomeLab-Infrastructure/Themes`)**: Text-only — `theme.yaml`, prompt sheets, CSS/HTML templates, and `build-and-sync.sh`. Binary artwork is blocked by `Themes/.gitignore` so repo history stays tiny even across multiple visual themes.
- **CephFS (`/mnt/sharedrive/Lab/themes/`)**: Raw Gemini masters live under `/mnt/sharedrive/Lab/themes/<theme-name>/`; built, derived outputs live under `/mnt/sharedrive/Lab/themes/active/` (mounted read-only by k3s `ceph-csi-cephfs` and read by Ansible).

## Usage

Check which slots are generated vs. missing for a theme:

```bash
./build-and-sync.sh expedition-colored-pencil --status
```

Build derived assets (favicons, WebPs, resized icons, Proxmox header logo, OVMF BMP, GRUB PNG) and publish to `/mnt/sharedrive/Lab/themes/active/`:

```bash
./build-and-sync.sh expedition-colored-pencil
```

## Directory Contract

```text
/mnt/sharedrive/Lab/themes/<theme-name>/
├── brand/         # 4 master identity PNGs
├── icons/         # 47 canonical 1024x1024 transparent PNGs
├── ssh-banners/   # 22 1024x512 dark-paper PNGs
├── backdrops/     # 13 16:9 scenes (+ emby-lib-*.png)
├── errors/        # 7 1024x1024 Traefik error vignettes
├── devices/       # 6 workstation & phone wallpapers/lockscreens
└── boot/          # grub-splash.png + plymouth-spinner.png
```
