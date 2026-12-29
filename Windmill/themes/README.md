# Windmill Theme Factory (`Windmill/themes`)

Orchestrates oneshot local homelab theme pack generation on `RTX-Greed` (`10.59.20.31`) using `stable-diffusion.cpp` and `gpu-lease`.

## How It Plays Nice with Hermes
1. **Prompt expansion first (`expand_prompts=True`):** Calls `http://llm.swage/v1` (Qwen4) *before* pausing `llama-server` to turn a 15-line `theme.yaml` into all 101 tailored prompts in `prompts.yaml`.
2. **Cooperative GPU lease:** `Themes/generate-theme.py` invokes `~/.local/bin/gpu-lease acquire theme-gen --quiet-secs 45`:
   - If `rtxserver` failover is healthy, drains only the active `/slots` request (`0s` quiet window).
   - If `RTX-Greed` is the sole LLM host, waits for 45s continuous idle on `/slots` so multi-turn Hermes agents are never interrupted between tool calls.
3. **Resumable + gaming yield:** Checks desktop/gaming busy processes between every image, skips already-generated PNGs on CephFS, runs `Themes/build-and-sync.sh` (incremental ~2s), and immediately restarts `llama-server.service` on exit.

## Manual CLI Equivalent on `RTX-Greed`
```bash
# Fast 4-step draft pack (~6-10 min for 101 images):
python3 ~/HomeLab-Infrastructure/Themes/generate-theme.py --theme expedition-colored-pencil --mode draft

# High-quality 20-step final pack (~25-30 min for 101 images):
python3 ~/HomeLab-Infrastructure/Themes/generate-theme.py --theme expedition-colored-pencil --mode final
```
