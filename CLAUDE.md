# ProdOps Video Factory — Director Spec

## Pipeline
- GPU Worker: ComfyUI on `http://razer-laptop:8188` (`juggernautXL_v9.safetensors`, RTX 2060 6GB, `--lowvram`).
- Runner: `python3 render.py episode.json` (defaults to `episode.json`). Narrates with macOS `say`, renders 768x1280 frames on `razer-laptop`, and builds a 1080x1920 9:16 60fps MP4 with FFmpeg.
- Flags: `--dry-run` prints scene timing, caption chunks, image cache status and ComfyUI reachability without rendering; `--no-open` skips opening the finished video.
- Requires: macOS (`say`, `open`, system fonts), `ffmpeg`/`ffprobe`, Pillow (installed in `.venv/`).
- Voice: `Daniel (Enhanced)`, falling back to `Daniel`.
- Output: `build/<title>/<title>.mp4`.
- Image cache: an existing `build/<title>/scene_NN.png` is reused even if its prompt changed. Delete it to re-render that scene.

## Video Treatment (automatic)
- Captions are generated from `voice_line` in 2–3 word chunks, one highlighted word each, alternating cyan/yellow by scene. Timing is estimated from text length.
- Camera motion cycles `zoom-in`, `zoom-out`, `pan-left`, `pan-right`.
- Audio: two-pass loudness normalization (-14 LUFS), whoosh/thump on each cut, and `bg_beat.mp3` as a music bed if present (not tracked in git).
- Scenes are joined with 0.2s fade-through-black crossfades.

## `episode.json` Fields
- Top level: `title` (also the build folder name), `style`, `negative`, `scenes`; optional `rate` (`say` words per minute, default 185).
- Per scene: `voice_line`, `visual` (`style` is appended to it); optional `motion` (one of the four above), `highlight` (words to color).
- `caption` is **not drawn on screen**. It only picks highlight words when `highlight` is absent.
- `voice` is ignored.

## Rules for High-End Scenes (`episode.json`)
1. **Hook in Scene 1 (< 3 seconds):** Start with a concrete prod disaster or sharp visual metaphor—never "Hey guys, today we're learning..."
2. **Visual Consistency:** Reuse the exact same `style` camera/lighting bible across all scenes (`shot on ARRI Alexa, 35mm anamorphic lens, moody teal and amber lighting, shallow depth of field, ultra-crisp textures, photorealistic, subtle 35mm film grain`).
3. **One Clear Focal Subject per Frame:** Avoid cluttered multi-character prompts—SDXL (`juggernautXL_v9`) looks most cinematic on dramatic medium shots, close-ups, and clean wide environments.
4. **No Text in Image Prompts:** Never ask ComfyUI to draw words/labels; on-screen text comes from `voice_line` so FFmpeg renders crisp typography.
5. **Spoken Acronyms:** Space out letters in `voice_line` (`D N S`) so they are spelled aloud; captions show `DNS`.
6. **Pacing:** 4–6 scenes, 12–18 words per `voice_line` (~25–35 seconds total).
