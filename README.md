# prodops-video-factory

A local, zero-cost distributed video pipeline that turns declarative JSON scripts into 1080x1920 60fps vertical explainers for cloud, networking, and infrastructure topics.

## Architecture

- **Orchestrator (macOS / Apple Silicon):** Python, Pillow, FFmpeg, and offline macOS TTS (`say -v "Daniel (Enhanced)"`)—with optional per-scene recorded mic audio (`voice_file`).
- **GPU Worker (Headless Debian 13 / RTX 2060 6 GB):** Runs ComfyUI (`juggernautXL_v9.safetensors`) over Tailscale with `PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True` and `--lowvram --reserve-vram 0.5` for zero-OOM 6 GB VRAM rendering.
- **Post-Processing:** 2x Lanczos upscale before alternating zoom/pan camera motion, micro-contrast sharpening (`unsharp`), BT.709 color tagging, synthesized FFmpeg transition SFX, Pillow kinetic 2–3 word captions, optional transparent mascot overlays, and `-14 LUFS` loudness normalization.

## Features

- **Declarative JSON episodes:** Define visual style bibles, scene prompts, voice lines, camera motion, and mascot poses in a single JSON file (`episode.json`, `episode_dns.json`).
- **Content-addressed scene caching:** ComfyUI PNGs are cached by a hash of prompt, negative prompt, seed, checkpoint and resolution, so caption, pacing, or audio tweaks re-encode without hitting the GPU and only changed scenes re-render.
- **Animated diagram scenes:** `"type": "diagram"` draws nodes, edges and labeled packet hops natively at 1080x1920 60fps (`episode_dns_diagrams.json`).
- **Reusable mascot generator (`make_mascot.py`):** Generates consistent mascot poses via `#00FF00` latent initialization + Pillow chroma-key/despill into transparent RGBA PNGs (`assets/mascot/`).
- **Dry-run verification:** Preview scene durations, motion assignments, and caption chunks before rendering (`--dry-run`).
- **Optional background beat:** Drop any loopable track at `bg_beat.mp3` to auto-loop and mix under the narration.

## Quick Start

### 1. Start the ComfyUI GPU Worker
```bash
PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True \
python main.py --listen 0.0.0.0 --port 8188 --lowvram --reserve-vram 0.5
```

### 2. Set Up the Orchestrator (macOS)
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install pillow
```

### 3. Generate Mascot Poses & Render an Episode
```bash
python make_mascot.py
python render.py episode_dns.json --dry-run
python render.py episode_dns.json
```

## Project Structure

- `render.py` — Main pipeline (TTS/audio, ComfyUI API client, Pillow captions/mascot compositing, FFmpeg assembly)
- `diagram.py` — Pillow renderer for animated diagram scenes
- `make_mascot.py` — ComfyUI + Pillow chroma-key mascot pose generator
- `episode.json` / `episode_dns.json` — Declarative episode definitions
- `CLAUDE.md` — Project architecture and episode authoring guidelines
