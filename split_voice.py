#!/usr/bin/env python3
"""Record voice_file takes for an episode: one take sliced per scene, or one line at a time.

    python3 split_voice.py episode.json --prompt        # teleprompter script
    python3 split_voice.py episode.json take.m4a        # slice it, write episode_voiced.json

    python3 split_voice.py episode.json --record        # record line by line (macOS)
    python3 split_voice.py episode.json --record --start 7 --device 1
    python3 split_voice.py --list-devices

For a one-take recording, read the script straight through, pausing about 0.8s between scenes.
"""
import argparse, json, os, re, shutil, signal, subprocess, sys, tempfile, termios, time

RATE = 48000
PAD = 0.08  # kept around each slice so soft consonants are not clipped
FADE = 0.01
MIN_SPEECH = 0.3  # anything shorter is a click or a breath, not a scene
CLEANUP = "highpass=f=80,acompressor=threshold=-20dB:ratio=2:attack=10:release=150"

# --record: gentle trim of a single line
TRIM_NOISE = -45  # dB; low, so quiet word beginnings and endings count as speech
TRIM_GAP = 0.25  # pauses shorter than this stay part of the same stretch of speech
CLICK = 0.1  # an isolated sound shorter than this is the Enter key, not a word
PAD_HEAD, PAD_TAIL = 0.15, 0.25
# What render.py does to every voice_file, so the total printed here matches the video.
RENDER_TRIM = "silenceremove=start_periods=1:start_threshold=-40dB"
FPS, XFADE = 60, 0.2  # as in render.py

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

def detect(wav, length, noise, min_silence, min_speech=MIN_SPEECH):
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
    return [(a, b) for a, b in speech if b - a >= min_speech]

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

def list_devices():
    # ffmpeg always "fails" here, since listing opens no input, so read the log rather than the exit code.
    log = subprocess.run(["ffmpeg", "-hide_banner", "-f", "avfoundation", "-list_devices", "true", "-i", ""],
                         capture_output=True, text=True, errors="replace").stderr
    _, found, audio = log.partition("AVFoundation audio devices:")
    devices = re.findall(r"\] \[(\d+)\] (.*?)(?: +\[uid:.*\])?$", audio, re.M)
    if not found or not devices:
        sys.exit("No avfoundation audio inputs found. ffmpeg said:\n" + log[-2000:])
    print("Audio inputs (use with --device <index>):")
    for index, name in devices:
        print(f"  {index}  {name}")

def mic_input(device):
    return ["-f", "avfoundation", "-i", f":{'default' if device is None else device}"]

def ask(prompt):
    if sys.stdin.isatty():
        termios.tcflush(sys.stdin, termios.TCIFLUSH)  # an extra Enter typed earlier must not answer this
    return input(prompt).strip().lower()

def capture(device, raw):
    """Record from the mic into raw, from one Enter press to the next."""
    ask("  Press Enter to record (Ctrl-C to quit) ")
    with tempfile.TemporaryFile("w+", errors="replace") as log:
        # Its own session, so Ctrl-C reaches only this script, which then stops ffmpeg cleanly.
        proc = subprocess.Popen(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *mic_input(device), "-vn", "-ac", "1",
                                 "-c:a", "pcm_s16le", "-flush_packets", "1", raw],
                                stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
        try:
            # The mic takes a moment to open; speaking before audio arrives would lose the first word.
            deadline = time.monotonic() + 10
            while not (os.path.exists(raw) and os.path.getsize(raw) > 8192):
                if proc.poll() is not None or time.monotonic() > deadline:
                    log.seek(0)
                    sys.exit("\nNo audio from the microphone. Check --list-devices, and allow your terminal under\n"
                             "System Settings > Privacy & Security > Microphone.\n" + log.read()[-2000:])
                time.sleep(0.02)
            ask("  \033[31m● RECORDING\033[0m  speak, then press Enter ")
            time.sleep(0.25)  # capture lags the mic slightly; don't cut off the last word
        finally:
            if proc.poll() is None:
                proc.send_signal(signal.SIGINT)  # ffmpeg finishes the file header before exiting
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()

def clean_take(raw, out):
    """Trim the silence around one line and apply the vocal cleanup. False if there was no speech."""
    length = duration(raw)
    speech = detect(raw, length, TRIM_NOISE, TRIM_GAP, CLICK)
    if not speech:
        return False
    start, end = max(speech[0][0] - PAD_HEAD, 0.0), min(speech[-1][1] + PAD_TAIL, length)
    ffmpeg("-ss", f"{start:.4f}", "-t", f"{end - start:.4f}", "-i", raw, "-af",
           f"{CLEANUP},afade=t=in:d={FADE},afade=t=out:st={end - start - FADE:.4f}:d={FADE}",
           "-ar", str(RATE), "-ac", "1", "-c:a", "pcm_s16le", out)
    return True

def episode_length(paths, tmp):
    """Length of the rendered video, computed the way render.py does it."""
    trimmed, frames = os.path.join(tmp, "trimmed.wav"), 0
    for i, path in enumerate(paths):
        ffmpeg("-i", path, "-af", f"aresample={RATE},{RENDER_TRIM},areverse,{RENDER_TRIM},areverse", "-ac", "1", trimmed)
        frames += round(((XFADE if i else 0) + duration(trimmed) + XFADE) * FPS)
    return frames / FPS - XFADE * (len(paths) - 1)

def write_voiced(episode, ep):
    out_json = os.path.splitext(os.path.abspath(episode))[0] + "_voiced.json"
    with open(out_json, "w") as f:
        json.dump(ep, f, indent=2, ensure_ascii=False)
        f.write("\n")
    return out_json

def record(episode, ep, device, start):
    scenes = ep["scenes"]
    base = os.path.dirname(os.path.abspath(episode))
    out_dir = os.path.join(base, "voices", ep["title"])
    paths = [os.path.join(out_dir, f"scene_{i:02d}.wav") for i in range(1, len(scenes) + 1)]
    os.makedirs(out_dir, exist_ok=True)

    with tempfile.TemporaryDirectory() as tmp:
        raw, take = os.path.join(tmp, "raw.wav"), os.path.join(tmp, "take.wav")
        i = start
        try:
            for i in range(start, len(scenes) + 1):
                print(f"\n── Scene {i:02d} of {len(scenes):02d} " + "─" * 30)
                print(f"\n    \033[1m{scenes[i - 1]['voice_line']}\033[0m\n")
                while True:
                    if os.path.exists(raw):
                        os.remove(raw)
                    capture(device, raw)
                    if not clean_take(raw, take):
                        print("  Heard no speech. Try again (check the mic and its input level).")
                        continue
                    print(f"  Duration: {duration(take):.2f}s")
                    while (choice := ask("  Enter = keep, r = redo, p = play: ")) not in ("", "r"):
                        if choice == "p":
                            subprocess.run(["afplay", take])
                    if not choice:
                        break
                # Only an accepted take replaces what was there before.
                shutil.move(take, paths[i - 1])
                print(f"  Saved {os.path.relpath(paths[i - 1])}")
        except (KeyboardInterrupt, EOFError):
            sys.exit(f"\n\nStopped at scene {i:02d}. Accepted takes are saved; no voiced JSON written.\n"
                     f"Resume with: python3 split_voice.py {episode} --record --start {i}"
                     + (f" --device {device}" if device is not None else ""))

        # With --start, earlier scenes keep the takes from a previous run.
        for scene, path in zip(scenes, paths):
            if os.path.exists(path):
                scene["voice_file"] = os.path.relpath(path, base)
        out_json = write_voiced(episode, ep)
        print(f"\nWrote {out_json}")

        missing = [i for i, path in enumerate(paths, 1) if not os.path.exists(path)]
        if missing:
            print(f"WARNING: no take for scene(s) {', '.join(f'{i:02d}' for i in missing)}, so no episode total.\n"
                  f"Record them with --start {missing[0]}.", file=sys.stderr)
            return
        print(f"Total episode duration: {episode_length(paths, tmp):.1f}s (target 61-65s)")
        print(f"Next: python3 render.py {os.path.relpath(out_json)} --dry-run")

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("episode", nargs="?", help="episode JSON")
    ap.add_argument("recording", nargs="?", help="one continuous take (wav, m4a, mp3, ...)")
    ap.add_argument("--prompt", action="store_true", help="print the teleprompter script and exit")
    ap.add_argument("--noise", default="-35", help="level below which audio counts as silence, in dB (default -35); write as --noise=-40dB")
    ap.add_argument("--min-silence", type=float, default=0.5, help="shortest pause that separates scenes, in seconds (default 0.5)")
    ap.add_argument("--record", action="store_true", help="record one line at a time from the mic (macOS)")
    ap.add_argument("--device", type=int, help="with --record: audio input index (default: the macOS default input)")
    ap.add_argument("--start", type=int, help="with --record: first scene to record, to resume or re-record (default 1)")
    ap.add_argument("--list-devices", action="store_true", help="list audio inputs and exit")
    args = ap.parse_args()

    if args.list_devices:
        return list_devices()
    if not args.episode:
        ap.error("the episode JSON is required")
    if args.record and (args.prompt or args.recording):
        ap.error("--record cannot be combined with --prompt or a recording")
    if not args.record and (args.device is not None or args.start is not None):
        ap.error("--device and --start only apply to --record")

    with open(args.episode) as f:
        ep = json.load(f)
    scenes = ep["scenes"]
    lines = [s["voice_line"] for s in scenes]
    if args.prompt:
        return teleprompter(scenes)
    if args.record:
        start = 1 if args.start is None else args.start
        if not 1 <= start <= len(scenes):
            ap.error(f"--start must be between 1 and {len(scenes)}")
        return record(args.episode, ep, args.device, start)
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
    out_json = write_voiced(args.episode, ep)
    print(f"\nWrote {len(paths)} slices to {out_dir}\nWrote {out_json}\nNext: python3 render.py {os.path.relpath(out_json)} --dry-run")

if __name__ == "__main__":
    main()
