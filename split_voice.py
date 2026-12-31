#!/usr/bin/env python3
"""Narrate a whole episode in one take, then slice it into one voice_file per scene.

    python3 split_voice.py episode.json --prompt        # teleprompter script
    python3 split_voice.py episode.json take.m4a        # slice it, write episode_voiced.json

Read the script straight through, pausing about 0.8s between scenes.
"""
import argparse, json, os, re, subprocess, sys, tempfile

RATE = 48000
PAD = 0.08  # kept around each slice so soft consonants are not clipped
FADE = 0.01
MIN_SPEECH = 0.3  # anything shorter is a click or a breath, not a scene
CLEANUP = "highpass=f=80,acompressor=threshold=-20dB:ratio=2:attack=10:release=150"

def ffmpeg(*a):
    """Run ffmpeg and return its log, which is where silencedetect reports."""
    r = subprocess.run(["ffmpeg", "-y", "-hide_banner", "-nostats", *a], capture_output=True, text=True, errors="replace")
    if r.returncode:
        sys.exit("ffmpeg failed:\n" + r.stderr[-2000:])
    return r.stderr

def duration(path):
    return float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path]).decode().strip())

def teleprompter(scenes):
    for i, s in enumerate(scenes, 1):
        print(f"Scene {i:02d}\n  {s['voice_line']}\n")

def detect(wav, length, noise, min_silence):
    """(start, end) of every stretch of speech: whatever lies between the silences."""
    log = ffmpeg("-i", wav, "-af", f"highpass=f=80,silencedetect=noise={noise:g}dB:d={min_silence:g}", "-f", "null", "-")
    starts = [float(x) for x in re.findall(r"silence_start: (-?[\d.]+)", log)]
    ends = [float(x) for x in re.findall(r"silence_end: (-?[\d.]+)", log)]
    ends += [length] * (len(starts) - len(ends))  # silence that runs to the end of the file
    speech, t = [], 0.0
    for a, b in zip(starts, ends):
        speech.append((t, max(a, 0.0)))
        t = b
    speech.append((t, length))
    return [(a, b) for a, b in speech if b - a >= MIN_SPEECH]

def misfit(speech, lines):
    """How badly chunk lengths disagree with line lengths (0 = perfectly proportional)."""
    spoken = sum(b - a for a, b in speech)
    chars = sum(len(line) for line in lines)
    return sum(((b - a) / spoken - len(line) / chars) ** 2 for (a, b), line in zip(speech, lines))

def split(wav, lines, noise, min_silence):
    """Detect with the requested settings; if the count is wrong, search around them."""
    length = duration(wav)
    speech = detect(wav, length, noise, min_silence)
    if len(speech) == len(lines):
        return speech, noise, min_silence

    print(f"Found {len(speech)} chunks for {len(lines)} scenes with noise={noise:g}dB, min-silence={min_silence:g}s. Auto-tuning...")
    tries = []
    for dn in (0, -5, 5, -10, 10, -15, 15):
        for k in (1, 0.85, 1.15, 0.7, 1.3, 0.55, 1.6, 2.0):
            n, d = noise + dn, round(max(min_silence * k, 0.15), 3)
            tries.append((detect(wav, length, n, d), n, d))
    matches = [t for t in tries if len(t[0]) == len(lines)]
    if matches:
        # The right count can still come from one bad split plus one bad merge, so take the best fit.
        # Among the settings that fit about as well, keep the most audio: a high threshold clips word endings.
        best = min(misfit(t[0], lines) for t in matches)
        return max((t for t in matches if misfit(t[0], lines) <= best * 1.5), key=lambda t: sum(b - a for a, b in t[0]))
    return min(tries, key=lambda t: abs(len(t[0]) - len(lines)))

def write_slices(wav, speech, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    length, paths = duration(wav), []
    for i, (a, b) in enumerate(speech):
        # Never pad past the middle of a pause, or a slice would pick up its neighbour.
        lo = (speech[i - 1][1] + a) / 2 if i else 0.0
        hi = (b + speech[i + 1][0]) / 2 if i + 1 < len(speech) else length
        start, end = max(a - PAD, lo), min(b + PAD, hi)
        path = os.path.join(out_dir, f"scene_{i + 1:02d}.wav")
        ffmpeg("-ss", f"{start:.4f}", "-t", f"{end - start:.4f}", "-i", wav, "-af",
               f"{CLEANUP},afade=t=in:d={FADE},afade=t=out:st={end - start - FADE:.4f}:d={FADE}",
               "-ar", str(RATE), "-ac", "1", "-c:a", "pcm_s16le", path)
        paths.append(path)
    return paths

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("episode", help="episode JSON")
    ap.add_argument("recording", nargs="?", help="one continuous take (wav, m4a, mp3, ...)")
    ap.add_argument("--prompt", action="store_true", help="print the teleprompter script and exit")
    ap.add_argument("--noise", default="-35", help="level below which audio counts as silence, in dB (default -35); write as --noise=-40dB")
    ap.add_argument("--min-silence", type=float, default=0.5, help="shortest pause that separates scenes, in seconds (default 0.5)")
    args = ap.parse_args()

    with open(args.episode) as f:
        ep = json.load(f)
    scenes = ep["scenes"]
    lines = [s["voice_line"] for s in scenes]
    if args.prompt:
        return teleprompter(scenes)
    if not args.recording:
        ap.error("give a recording to split, or --prompt")
    if not os.path.isfile(args.recording):
        ap.error(f"recording not found: {args.recording}")
    try:
        noise = float(args.noise.lower().removesuffix("db"))
    except ValueError:
        ap.error(f"--noise must be a number of dB, got {args.noise!r}")

    # Both paths are relative to the episode file, which is how render.py resolves voice_file.
    base = os.path.dirname(os.path.abspath(args.episode))
    rel_dir = os.path.join("voices", ep["title"])

    with tempfile.TemporaryDirectory() as tmp:
        # Decode once, so detection and slicing share exact timestamps whatever the input format.
        wav = os.path.join(tmp, "take.wav")
        ffmpeg("-i", args.recording, "-vn", "-ar", str(RATE), "-ac", "1", "-c:a", "pcm_s16le", wav)
        speech, noise, min_silence = split(wav, lines, noise, args.min_silence)
        matched = len(speech) == len(lines)
        # A bad split goes in its own folder, so it cannot replace takes an earlier voiced JSON points to.
        out_dir = os.path.join(base, rel_dir) if matched else os.path.join(base, rel_dir, "mismatch")
        if not matched and os.path.isdir(out_dir):
            for name in os.listdir(out_dir):
                if re.fullmatch(r"scene_\d+\.wav", name):
                    os.remove(os.path.join(out_dir, name))
        paths = write_slices(wav, speech, out_dir)

    print(f"\nUsed noise={noise:g}dB, min-silence={min_silence:g}s")
    for i, (a, b) in enumerate(speech):
        line = f"  {lines[i]}" if matched else ""
        print(f"  {i + 1:02d}  {a:7.2f}-{b:7.2f}s  ({b - a:4.2f}s){line}")

    if not matched:
        print(f"\nWARNING: found {len(speech)} chunks but the episode has {len(lines)} scenes. No voiced JSON written.\n"
              f"Listen to the chunks in {out_dir} to find the extra or missing break, then re-record\n"
              "with clearer pauses (about 0.8s between scenes only) or adjust --noise / --min-silence.", file=sys.stderr)
        sys.exit(1)

    # Chunks far from their expected length usually mean a break landed in the wrong place.
    per_char = sum(b - a for a, b in speech) / sum(map(len, lines))
    odd = [f"{i:02d}" for i, ((a, b), line) in enumerate(zip(speech, lines), 1) if not 0.6 <= (b - a) / (len(line) * per_char) <= 1.6]
    if odd:
        print(f"\nWARNING: scene(s) {', '.join(odd)} are unusually long or short for their text. Listen before rendering.", file=sys.stderr)

    for scene, path in zip(scenes, paths):
        scene["voice_file"] = os.path.relpath(path, base)
    out_json = os.path.splitext(os.path.abspath(args.episode))[0] + "_voiced.json"
    with open(out_json, "w") as f:
        json.dump(ep, f, indent=2, ensure_ascii=False)
        f.write("\n")
    print(f"\nWrote {len(paths)} slices to {out_dir}\nWrote {out_json}\nNext: python3 render.py {os.path.relpath(out_json)} --dry-run")

if __name__ == "__main__":
    main()
