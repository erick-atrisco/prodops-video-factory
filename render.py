import json, math, os, random, re, shutil, subprocess, sys, tempfile, time, urllib.parse, urllib.request
from PIL import Image, ImageDraw, ImageFilter, ImageFont

COMFY_URL = "http://razer-laptop:8188"
args = [a for a in sys.argv[1:] if not a.startswith("--")]
DRY_RUN = "--dry-run" in sys.argv
ep_file = args[0] if args else "episode.json"
ep = json.load(open(ep_file))
work = os.path.join("build", ep["title"])

FPS = 60
XFADE = 0.2  # also the gap between one scene's narration and the next
GRADE = "eq=contrast=1.08:saturation=1.18:brightness=-0.02,unsharp=5:5:0.85:5:5:0.4,vignette=PI/5"
VOICE_CHAIN = "highpass=f=80,acompressor"
LOUDNORM = "loudnorm=I=-14:TP=-1.5:LRA=11"
# PNGs are RGB; convert with the HD (BT.709) matrix so players show the intended colors.
TO_709 = "out_color_matrix=bt709:out_range=tv"

# (path, face index) - index 1 of HelveticaNeue.ttc is the Bold face
FONT, FONT_INDEX = next((f, i) for f, i in [
    ("/System/Library/Fonts/HelveticaNeue.ttc", 1),
    ("/System/Library/Fonts/Supplemental/Arial Bold.ttf", 0),
] if os.path.exists(f))
ACCENTS = ["#00E5FF", "#FFD500"]
CAP_Y = int(1920 * 0.72)
CAP_MAX_W = 880  # clear of TikTok's right-hand button rail
STROKE = 3
MOTIONS = ["zoom-in", "zoom-out", "pan-left", "pan-right"]
STOPWORDS = set("a an and are as at be but by for from has have if in is it its of on or so that the then this to was which who with you your".split())

def bare(word):
    return re.sub(r"[^A-Z0-9'-]", "", word.upper())

def split_clause(toks):
    """Best split into 2-3 word groups: avoid ending on a filler word or making a very long group."""
    def cost(group):
        dangling = group[-1] is not toks[-1] and bare(group[-1][0]).lower() in STOPWORDS
        chars = sum(w for _, w, _ in group)
        return 10 * dangling + max(chars - 17, 0) + (chars / 10) ** 2
    def best(rest):
        if len(rest) <= 1:
            return (0, [rest]) if rest else (0, [])
        options = []
        for k in (2, 3):
            if k <= len(rest) and len(rest) - k != 1:
                score, groups = best(rest[k:])
                options.append((score + cost(rest[:k]), [rest[:k]] + groups))
        return min(options, key=lambda o: o[0])
    return best(toks)[1]

def caption_chunks(line, speech_len):
    """Split narration into 2-3 word chunks with start/end times relative to the speech."""
    # "D N S" is spelled out for the voice but shown as "DNS". Timing follows the spoken form.
    tokens = []
    for m in re.finditer(r"(?:\b[A-Z] )+[A-Z]\b\S*|\S+", line):
        spoken = m.group()
        shown = spoken.replace(" ", "")
        pause = 4 if shown[-1] in ".?!" else 2 if shown[-1] in ",:;" else 0
        tokens.append((shown, len(spoken) + 1, pause))

    # Never let a chunk straddle punctuation (a lone opening word like "First," joins what follows).
    chunks, clause = [], []
    for n, tok in enumerate(tokens):
        clause.append(tok)
        if n == len(tokens) - 1 or (tok[2] and not (len(clause) == 1 and tok[2] == 2)):
            chunks += split_clause(clause)
            clause = []

    # say gives no word timestamps, so share the speech time by length, with extra for pauses.
    weights = [sum(w + p for _, w, p in c) for c in chunks]
    total = sum(weights) - chunks[-1][-1][2]
    out, t = [], 0.0
    for c, w in zip(chunks, weights):
        end = min(t + w / total * speech_len, speech_len)
        out.append(([tok[0].rstrip(".,:;") for tok in c], t, end))
        t = end
    return out

def make_caption_png(words, out_path, accent, keys):
    words = [w.upper() for w in words]
    hot = next((i for i, w in enumerate(words) if bare(w) in keys), None)
    if hot is None:
        hot = max(range(len(words)), key=lambda i: (bare(words[i]).lower() not in STOPWORDS, len(bare(words[i]))))

    size = 100
    while True:
        fnt = ImageFont.truetype(FONT, size, index=FONT_INDEX)
        width = fnt.getlength(" ".join(words))
        if width + 2 * STROKE <= CAP_MAX_W or size <= 48:
            break
        size -= 2

    placed, x = [], 540 - width / 2
    for i, word in enumerate(words):
        placed.append((x, CAP_Y, word, accent if i == hot else "white"))
        x += fnt.getlength(word + " ")

    shadow = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow)
    for x, y, word, _ in placed:
        sd.text((x, y + 8), word, font=fnt, anchor="lm", fill=(0, 0, 0, 230), stroke_width=STROKE + 3, stroke_fill=(0, 0, 0, 230))
    img = shadow.filter(ImageFilter.GaussianBlur(12))
    top = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))
    td = ImageDraw.Draw(top)
    for x, y, word, color in placed:
        td.text((x, y), word, font=fnt, anchor="lm", fill=color, stroke_width=STROKE, stroke_fill="#0A0A0A")
    Image.alpha_composite(img, top).save(out_path)

def duration(path):
    return float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path]).decode().strip())

def ffmpeg(*a):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *a], check=True)

def narrate(line, out_dir, idx):
    """TTS, then trim the silence say leaves at both ends so cuts stay tight and captions line up."""
    aiff = os.path.join(out_dir, f"scene_{idx:02d}.aiff")
    wav = os.path.join(out_dir, f"scene_{idx:02d}.wav")
    rate = str(ep.get("rate", 185))
    r = subprocess.run(["say", "-v", "Daniel (Enhanced)", "-r", rate, "-o", aiff, line])
    if r.returncode != 0:
        subprocess.run(["say", "-v", "Daniel", "-r", rate, "-o", aiff, line], check=True)
    trim = "silenceremove=start_periods=1:start_threshold=-50dB"
    ffmpeg("-i", aiff, "-af", f"aresample=48000,{trim},areverse,{trim},areverse", wav)
    return wav

def plan(i, s, out_dir):
    """Everything about a scene's timing and motion, shared by the dry run and the real render."""
    wav = narrate(s["voice_line"], out_dir, i)
    speech = duration(wav)
    # Scene 1 has no lead-in: the hook starts immediately.
    lead = XFADE if i > 1 else 0
    frames = round((lead + speech + XFADE) * FPS)
    motion = s.get("motion", MOTIONS[(i - 1) % len(MOTIONS)])
    if motion not in MOTIONS:
        sys.exit(f"scene {i}: unknown motion {motion!r}, expected one of {MOTIONS}")
    chunks = caption_chunks(s["voice_line"], speech)
    # Captions cover the whole clip: first from frame 0, last until the cut.
    timed = [(w, 0 if n == 0 else lead + a, frames / FPS if n == len(chunks) - 1 else lead + b)
             for n, (w, a, b) in enumerate(chunks)]
    return {"wav": wav, "lead": lead, "frames": frames, "dur": frames / FPS, "motion": motion, "chunks": timed}

def camera(motion, frames):
    p = f"on/{max(frames - 1, 1)}"
    z = {"zoom-in": f"1+0.12*{p}", "zoom-out": f"1.12-0.12*{p}"}.get(motion, "1.12")
    x = {"pan-left": f"(iw-iw/zoom)*(1-{p})", "pan-right": f"(iw-iw/zoom)*{p}"}.get(motion, "iw/2-(iw/zoom/2)")
    return f"zoompan=z='{z}':d={frames}:x='{x}':y='ih/2-(ih/zoom/2)':s=1080x1920:fps={FPS}"

def make_sfx(path):
    """Whoosh (band-passed noise swell) plus a low thump, peaking 0.18s in. No external files."""
    ffmpeg(
        "-f", "lavfi", "-i", "anoisesrc=color=pink:sample_rate=48000:duration=0.36:amplitude=0.6:seed=7",
        "-f", "lavfi", "-i", "aevalsrc='0.7*sin(2*PI*62*t)*exp(-22*t)':sample_rate=48000:duration=0.2",
        "-filter_complex",
        "[0:a]bandpass=f=1400:width_type=o:w=1.6,afade=t=in:d=0.18:curve=qua,afade=t=out:st=0.18:d=0.18[w];"
        "[1:a]adelay=170:all=1[t];[w][t]amix=inputs=2:duration=longest:normalize=0,volume=0.45",
        "-ac", "1", path)

def check_comfy():
    try:
        url = f"{COMFY_URL}/object_info/CheckpointLoaderSimple"
        info = json.loads(urllib.request.urlopen(url, timeout=8).read())
        found = "juggernautXL_v9.safetensors" in info["CheckpointLoaderSimple"]["input"]["required"]["ckpt_name"][0]
        print(f"ComfyUI: reachable, checkpoint {'found' if found else 'MISSING'}")
    except Exception as e:
        print(f"ComfyUI: NOT reachable ({e})")

def dry_run():
    with tempfile.TemporaryDirectory() as tmp:
        plans = [plan(i, s, tmp) for i, s in enumerate(ep["scenes"], 1)]
    total = sum(p["dur"] for p in plans) - XFADE * (len(plans) - 1)
    for i, p in enumerate(plans, 1):
        shown = p["dur"] - (XFADE if i < len(plans) else 0)
        cached = "cached" if os.path.exists(os.path.join(work, f"scene_{i:02d}.png")) else "to render"
        print(f"{i:02d} {shown:4.2f}s {p['motion']:9} image {cached:9} | " + " / ".join(" ".join(w) for w, _, _ in p["chunks"]))
    spans = [b - a for p in plans for _, a, b in p["chunks"]]
    print(f"\n{len(plans)} scenes, {total:.1f}s total, {len(spans)} captions ({min(spans):.2f}-{max(spans):.2f}s, mean {sum(spans) / len(spans):.2f}s)")
    check_comfy()

def render_image(prompt, neg, idx):
    local_png = os.path.join(work, f"scene_{idx:02d}.png")
    if os.path.exists(local_png):
        return local_png
    wf = {
        "4": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "juggernautXL_v9.safetensors"}},
        "5": {"class_type": "EmptyLatentImage", "inputs": {"width": 768, "height": 1280, "batch_size": 1}},
        "6": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["4", 1]}},
        "7": {"class_type": "CLIPTextEncode", "inputs": {"text": neg, "clip": ["4", 1]}},
        "3": {"class_type": "KSampler", "inputs": {
            "seed": random.randint(1, 2**31 - 1), "steps": 28, "cfg": 4.8,
            "sampler_name": "dpmpp_2m_sde", "scheduler": "karras", "denoise": 1.0,
            "model": ["4", 0], "positive": ["6", 0], "negative": ["7", 0], "latent_image": ["5", 0]
        }},
        "8": {"class_type": "VAEDecode", "inputs": {"samples": ["3", 0], "vae": ["4", 2]}},
        "9": {"class_type": "SaveImage", "inputs": {"filename_prefix": f"{ep['title']}_{idx:02d}", "images": ["8", 0]}}
    }
    req = urllib.request.Request(f"{COMFY_URL}/prompt", data=json.dumps({"prompt": wf}).encode(), headers={"Content-Type": "application/json"})
    pid = json.loads(urllib.request.urlopen(req).read())["prompt_id"]
    while True:
        hist = json.loads(urllib.request.urlopen(f"{COMFY_URL}/history/{pid}").read())
        if pid in hist and "outputs" in hist[pid]:
            fname = hist[pid]["outputs"]["9"]["images"][0]["filename"]
            urllib.request.urlretrieve(f"{COMFY_URL}/view?filename={urllib.parse.quote(fname)}&type=output", local_png)
            return local_png
        time.sleep(2)

if DRY_RUN:
    dry_run()
    sys.exit()

os.makedirs(work, exist_ok=True)
clips, lengths = [], []
for i, s in enumerate(ep["scenes"], 1):
    print(f"[{i}/{len(ep['scenes'])}] Daniel TTS + scene render...", flush=True)
    p = plan(i, s, work)
    frames, dur = p["frames"], p["dur"]
    png = render_image(f"{s['visual']}, {ep['style']}", ep["negative"], i)

    # "highlight" (or else "caption") names the words worth coloring.
    keys = {bare(w) for w in s.get("highlight", s.get("caption", "")).split()} - {""}
    keys = {k for k in keys if k.lower() not in STOPWORDS}
    inputs, overlays, last = ["-i", png], [], "bg"
    for n, (words, start, end) in enumerate(p["chunks"], 1):
        cap_png = os.path.join(work, f"cap_{i:02d}_{n:02d}.png")
        make_caption_png(words, cap_png, ACCENTS[(i - 1) % len(ACCENTS)], keys)
        inputs += ["-i", cap_png]
        overlays.append(
            f"[{n}:v]scale={TO_709},format=yuva444p[c{n}];"
            f"[{last}][c{n}]overlay=0:0:format=yuv444:enable='gte(t,{start:.4f})*lt(t,{end:.4f})'[o{n}]")
        last = f"o{n}"
    inputs += ["-i", p["wav"]]

    clip = os.path.join(work, f"scene_{i:02d}.mkv")
    fc = ";".join([
        f"[0:v]scale=2160:3840:force_original_aspect_ratio=increase:flags=lanczos:{TO_709},crop=2160:3840,format=yuv444p,"
        f"{camera(p['motion'], frames)},{GRADE}[bg]",
        *overlays,
        f"[{last}]format=yuv420p,setsar=1[v]",
        f"[{len(p['chunks']) + 1}:a]adelay={round(p['lead'] * 1000)}:all=1,apad,atrim=duration={dur:.6f}[a]",
    ])
    # Lossless intermediate: the picture is only lossy-encoded once, in the final pass.
    ffmpeg(*inputs, "-filter_complex", fc, "-map", "[v]", "-map", "[a]", "-frames:v", str(frames),
           "-c:v", "libx264", "-qp", "0", "-preset", "ultrafast", "-c:a", "pcm_s16le", clip)
    clips.append(clip)
    lengths.append(dur)

# Chain the scenes with video + audio crossfades
inputs = [arg for c in clips for arg in ("-i", c)]
graph, cuts, v, a, offset = [], [], "0:v", "0:a", 0.0
for i in range(1, len(clips)):
    offset += lengths[i - 1] - XFADE
    cuts.append(offset + XFADE / 2)
    graph.append(f"[{v}][{i}:v]xfade=transition=fadeblack:duration={XFADE}:offset={offset:.6f}[v{i}]")
    graph.append(f"[{a}][{i}:a]acrossfade=d={XFADE}[a{i}]")
    v, a = f"v{i}", f"a{i}"
graph.append(f"[{v}]null[vout]")

# Loudness is two-pass: measure the whole voice track, then normalize to the measured values.
probe = subprocess.run(
    ["ffmpeg", "-hide_banner", "-nostats", *inputs, "-filter_complex",
     ";".join([g for g in graph if "acrossfade" in g] + [f"[{a}]{VOICE_CHAIN},{LOUDNORM}:print_format=json[m]"]),
     "-map", "[m]", "-f", "null", "-"],
    check=True, capture_output=True, text=True).stderr
m = json.loads(probe[probe.rindex("{"):probe.rindex("}") + 1])
graph.append(
    f"[{a}]{VOICE_CHAIN},{LOUDNORM}:measured_I={m['input_i']}:measured_TP={m['input_tp']}:"
    f"measured_LRA={m['input_lra']}:measured_thresh={m['input_thresh']}:offset={m['target_offset']},"
    f"aresample=48000[voice]"
)

# Sound effects are mixed in after loudness normalization so they don't pump the voice level.
extra, count = [], len(clips)
if cuts:
    sfx = os.path.join(work, "sfx.wav")
    make_sfx(sfx)
    inputs += ["-i", sfx]
    graph.append(f"[{count}:a]asplit={len(cuts)}" + "".join(f"[s{n}]" for n in range(len(cuts))))
    for n, t in enumerate(cuts):
        graph.append(f"[s{n}]adelay={max(round((t - 0.18) * 1000), 0)}:all=1[fx{n}]")
        extra.append(f"[fx{n}]")
    count += 1
if os.path.exists("bg_beat.mp3"):
    inputs += ["-stream_loop", "-1", "-i", "bg_beat.mp3"]
    graph.append(f"[{count}:a]volume=0.14[beat]")
    extra.append("[beat]")

audio = "voice"
if extra:
    graph.append(f"[voice]{''.join(extra)}amix=inputs={len(extra) + 1}:duration=first:normalize=0,alimiter=limit=0.84:level=0[mix]")
    audio = "mix"

print("Final encode...", flush=True)
out_mp4 = os.path.join(work, f"{ep['title']}.mp4")
subprocess.run([
    "ffmpeg", "-y", "-loglevel", "error", *inputs,
    "-filter_complex", ";".join(graph), "-map", "[vout]", "-map", f"[{audio}]",
    "-c:v", "libx264", "-crf", "16", "-preset", "slow", "-profile:v", "high", "-pix_fmt", "yuv420p",
    "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
    "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", out_mp4
], check=True)

print(f"\nDONE: {out_mp4}")
if "--no-open" not in sys.argv:
    subprocess.run(["open", out_mp4])
