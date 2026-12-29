# ProdOps Video Factory — Director Spec

## Pipeline
- GPU Worker: ComfyUI on `http://razer-laptop:8188` (`juggernautXL_v9.safetensors`, RTX 2060 6GB, `--lowvram`).
- Runner: `python3 render.py episode.json` (generates `edge-tts` audio, renders 768x1280 vertical frames on `razer-laptop`, stitches 1080x1920 9:16 MP4 with FFmpeg).

## Rules for High-End Scenes (`episode.json`)
1. **Hook in Scene 1 (< 3 seconds):** Start with a concrete prod disaster or sharp visual metaphor—never "Hey guys, today we're learning..."
2. **Visual Consistency:** Reuse the exact same `style` camera/lighting bible across all scenes (`shot on ARRI Alexa, 35mm anamorphic lens, moody teal and amber lighting, shallow depth of field, ultra-crisp textures, photorealistic, subtle 35mm film grain`).
3. **One Clear Focal Subject per Frame:** Avoid cluttered multi-character prompts—SDXL (`juggernautXL_v9`) looks most cinematic on dramatic medium shots, close-ups, and clean wide environments.
4. **No Text in Image Prompts:** Never ask ComfyUI to draw words/labels; keep all text in `caption` (max 5 words, ALL CAPS) so FFmpeg renders crisp typography.
5. **Pacing:** 4–6 scenes, 12–18 words per `voice_line` (~25–35 seconds total).
