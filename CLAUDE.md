# ProdOps Video Factory — Director Spec

## Pipeline
- GPU Worker: ComfyUI on `http://razer-laptop:8188` (`juggernautXL_v9.safetensors`, RTX 2060 6GB, `--lowvram`).
- Runner: `python3 render.py episode.json` (defaults to `episode.json`). Narrates with macOS `say`, renders 768x1280 frames on `razer-laptop`, and builds a 1080x1920 9:16 60fps MP4 with FFmpeg.
- Flags: `--dry-run` prints scene timing, caption chunks, image cache hits/misses, diagram scenes and ComfyUI reachability without rendering; `--no-open` skips opening the finished video; `--draft` encodes the final pass faster (`-crf 23 -preset veryfast`, saved as `<title>_draft.mp4`).
- Requires: macOS (`say`, `open`, system fonts), `ffmpeg`/`ffprobe`, Pillow (installed in `.venv/`).
- Voice: `Daniel (Enhanced)`, falling back to `Daniel`.
- Output: `build/<title>/<title>.mp4`.
- Mascot: `python3 make_mascot.py` renders any missing `assets/mascot/<pose>.png` (raw renders are kept in `build/mascot/`).
- Diagram cache: `build/cache/diag_<hash>.mp4` holds each diagram animation without captions or audio. The hash covers the `diagram` spec, scene timing, fps, font and `diagram.py` itself.
- Image cache: `build/cache/img_<hash>.png`, shared by all episodes. The hash is SHA-256 of prompt (`visual` + `style`), `negative`, `seed`, checkpoint and resolution. Changing any of them re-renders only that scene; `--dry-run` prints each hash as HIT or MISS. Delete the file for a new take of the same prompt. Images from the older `build/<title>/img_<hash>.png` scheme are moved into the cache on the next render.

## Video Treatment (automatic)
- Captions are generated from `voice_line` in 2–3 word chunks, one highlighted word each, alternating cyan/yellow by scene. Timing is estimated from text length.
- Camera motion cycles `zoom-in`, `zoom-out`, `pan-left`, `pan-right`.
- Audio: two-pass loudness normalization (-14 LUFS), whoosh/thump on each cut, and `bg_beat.mp3` as a music bed if present (not tracked in git).
- Scenes are joined with 0.2s fade-through-black crossfades.

## `episode.json` Fields
- Top level: `title` (also the build folder name), `style`, `negative`, `scenes`; optional `rate` (`say` words per minute, default 185).
- Per scene: `voice_line`, `visual` (`style` is appended to it); optional `motion` (one of the four above), `highlight` (words to color), `mascot`, `mascot_side`, `voice_file`.
- Per scene, optional `seed` (integer): fixes the ComfyUI seed; change it for a new take. Without it each fresh render is random.
- Per scene, optional `type`: `image` (default) or `diagram`.
- `mascot`: `explain` | `point` | `alert` | `smug`. Drawn above the captions with a drop shadow; it hops and swells with the narration's RMS loudness and rests during pauses. Use it on key scenes (hook, twist, ending), not every scene.
- `mascot_side`: `right` (default) | `left`. The pose is mirrored on the left.
- `voice_file`: path to your own WAV/MP3 take (relative to the episode file), used instead of TTS. It is silence-trimmed and leveled. Keep `voice_line` matching what you say, since captions come from it.
- `caption` is **not drawn on screen**. It only picks highlight words when `highlight` is absent.
- `voice` is ignored.

## Diagram Scenes (`"type": "diagram"`)
Drawn in Pillow (`diagram.py`), no GPU. `visual` and `motion` are not used. See `episode_dns_diagrams.json`.
- `diagram.title` (optional): heading above the diagram.
- `diagram.nodes`: `id`, `x`, `y` (0-1, center of the node inside the safe area); optional `label`, `sub`, `color` (`teal` | `amber` | `red`).
- `diagram.edges`: `from`, `to`; optional `label`, `color`.
- `diagram.hops`: a packet (`from`, `to`) or a pulse on one node (`node`); optional `label`, `color`, `at` (0-1 of the narration; equal values run together). Without `at`, hops share the narration evenly.
- Keep it to about 4 nodes and 3 hops so each hop is readable. Lines are straight, so don't place a third node between two connected ones. On a scene with a mascot, leave the bottom corner on its side empty.

## Rules for High-End Scenes (`episode.json`)
1. **Hook in Scene 1 (< 3 seconds):** Start with a concrete prod disaster or sharp visual metaphor—never "Hey guys, today we're learning..."
2. **Visual Consistency:** Reuse the exact same `style` camera/lighting bible across all scenes (`shot on ARRI Alexa, 35mm anamorphic lens, moody teal and amber lighting, shallow depth of field, ultra-crisp textures, photorealistic, subtle 35mm film grain`).
3. **One Clear Focal Subject per Frame:** Avoid cluttered multi-character prompts—SDXL (`juggernautXL_v9`) looks most cinematic on dramatic medium shots, close-ups, and clean wide environments.
4. **No Text in Image Prompts:** Never ask ComfyUI to draw words/labels; on-screen text comes from `voice_line` so FFmpeg renders crisp typography.
5. **Spoken Acronyms:** Space out letters in `voice_line` (`D N S`) so they are spelled aloud; captions show `DNS`. Likewise `Any cast` is spoken correctly and captioned `Anycast`.
6. **Pacing:** Target **61–65 seconds** so the video qualifies for TikTok Creator Rewards (over 1 minute): 18–20 scenes, 8–11 words per `voice_line`. Confirm the total with `--dry-run` before rendering, and again after adding any `voice_file`.
7. **Arc:** Hook, explanation, a twist in the last third, then a payoff ending.
