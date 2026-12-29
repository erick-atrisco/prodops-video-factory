"""Generate the ProdOps mascot poses on ComfyUI and key them to transparent PNGs.

Existing assets/mascot/<pose>.png files are skipped. The raw green-screen renders are kept in
build/mascot/, so deleting only the final PNG re-keys it without using the GPU.
Delete both to get a new render.
"""
import json, os, time, urllib.parse, urllib.request
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps

COMFY_URL = "http://razer-laptop:8188"
DENOISE = 0.87  # below 1.0 so the green start image survives as the backdrop
SEED = 61063  # shared by every pose so the character stays as consistent as SDXL allows
CHARACTER = ("cute chibi robot vinyl toy, entirely glossy matte-black body, big round black helmet head, black glass face screen "
             "with two (glowing cyan LED eyes:1.3), one small amber light on chest, stubby limbs, full body head to toe, "
             "flat bright green background, studio rim lighting")
NEGATIVE = ("(teal body:1.4), (blue body:1.4), green body, human, (orange eyes:1.4), floor, shadow, gradient, text, logo, "
            "multiple characters, cropped, close-up, blurry, deformed, extra limbs")
# pose: (action, extra negative, mirror). The mascot sits bottom-right, so "point" is mirrored to aim into the scene.
POSES = {
    "explain": ("(one hand raised waving, open palm, friendly explaining gesture:1.4)", "", False),
    "point": ("(pointing straight up at the sky with one index finger:1.6), arm raised vertically above head", ", mouse ears, bear ears", True),
    "alert": ("(both arms raised up in the air, surprised, wide round eyes:1.5)", "", False),
    "smug": ("(hugging own chest with both arms crossed:1.5), head tilted", ", mouse ears, bear ears", False),
}
RAW_DIR = os.path.join("build", "mascot")
OUT_DIR = os.path.join("assets", "mascot")

def generate(pose, action, extra_negative, out_path):
    wf = {
        "4": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "juggernautXL_v9.safetensors"}},
        # SDXL ignores "green screen" in text, so sampling starts from a solid #00FF00 image instead.
        "5": {"class_type": "VAEEncode", "inputs": {"pixels": ["10", 0], "vae": ["4", 2]}},
        "10": {"class_type": "EmptyImage", "inputs": {"width": 768, "height": 768, "batch_size": 1, "color": 0x00FF00}},
        "6": {"class_type": "CLIPTextEncode", "inputs": {"text": f"{action}, {CHARACTER}", "clip": ["4", 1]}},
        "7": {"class_type": "CLIPTextEncode", "inputs": {"text": NEGATIVE + extra_negative, "clip": ["4", 1]}},
        "3": {"class_type": "KSampler", "inputs": {
            "seed": SEED, "steps": 30, "cfg": 5.5,
            "sampler_name": "dpmpp_2m_sde", "scheduler": "karras", "denoise": DENOISE,
            "model": ["4", 0], "positive": ["6", 0], "negative": ["7", 0], "latent_image": ["5", 0]
        }},
        "8": {"class_type": "VAEDecode", "inputs": {"samples": ["3", 0], "vae": ["4", 2]}},
        "9": {"class_type": "SaveImage", "inputs": {"filename_prefix": f"mascot_{pose}", "images": ["8", 0]}}
    }
    req = urllib.request.Request(f"{COMFY_URL}/prompt", data=json.dumps({"prompt": wf}).encode(), headers={"Content-Type": "application/json"})
    pid = json.loads(urllib.request.urlopen(req, timeout=30).read())["prompt_id"]
    deadline = time.time() + 600
    while time.time() < deadline:
        hist = json.loads(urllib.request.urlopen(f"{COMFY_URL}/history/{pid}", timeout=30).read())
        if pid in hist:
            if hist[pid].get("status", {}).get("status_str") == "error":
                raise RuntimeError(f"ComfyUI failed on {pose}: {hist[pid]['status']}")
            if "9" in hist[pid].get("outputs", {}):
                img = hist[pid]["outputs"]["9"]["images"][0]
                query = urllib.parse.urlencode({"filename": img["filename"], "subfolder": img["subfolder"], "type": "output"})
                urllib.request.urlretrieve(f"{COMFY_URL}/view?{query}", out_path)
                return
        time.sleep(2)
    raise TimeoutError(f"ComfyUI did not finish {pose} in 10 minutes")

def key_green(src, dst, mirror=False, low=30, high=48):
    """Green screen to RGBA: matte from green dominance, then despill and feather the edge."""
    r, g, b = Image.open(src).convert("RGB").split()
    other = ImageChops.lighter(r, b)
    # How far green exceeds both other channels: 0 on the black body and cyan lights, large on the screen.
    excess = ImageChops.subtract(g, other)
    # Only key green that reaches the image border, plus strongly green gaps (between an arm and the body),
    # so faint green reflections inside the robot don't turn into holes.
    padded = ImageOps.expand(excess.point(lambda e: 255 if e > low else 0), 1, 255)
    ImageDraw.floodfill(padded, (0, 0), 128)
    outside = ImageOps.crop(padded, 1).point(lambda v: 255 if v == 128 else 0)
    screen = ImageChops.lighter(outside, excess.point(lambda e: 255 if e >= high else 0)).filter(ImageFilter.MaxFilter(3))
    ramp = excess.point(lambda e: 255 if e <= low else 0 if e >= high else round(255 * (high - e) / (high - low)))
    alpha = Image.composite(ramp, Image.new("L", g.size, 255), screen)
    # Pull the matte in 1px to drop the contaminated rim, then soften it.
    alpha = alpha.filter(ImageFilter.MinFilter(3)).filter(ImageFilter.GaussianBlur(0.8))
    # Keep only the robot: drop floor specks that aren't attached to it.
    solid = alpha.point(lambda a: 255 if a > 128 else 0)
    cx = solid.width // 2
    seed = next((x, y) for x in (cx, cx - 40, cx + 40) for y in range(solid.height // 2, solid.height) if solid.getpixel((x, y)))
    ImageDraw.floodfill(solid, seed, 128)
    body = solid.point(lambda v: 255 if v == 128 else 0).filter(ImageFilter.MaxFilter(7))
    alpha = ImageChops.multiply(alpha, body)
    # Despill: no pixel may be greener than its other channels allow.
    img = Image.merge("RGBA", (r, ImageChops.darker(g, other), b, alpha))
    if mirror:
        img = ImageOps.mirror(img)
    box = img.getchannel("A").point(lambda a: 255 if a > 16 else 0).getbbox()
    if not box:
        raise RuntimeError(f"{src}: nothing left after keying")
    img.crop(box).save(dst)
    clear = alpha.histogram()[0] / (alpha.width * alpha.height)
    print(f"  keyed {dst}: {box[2] - box[0]}x{box[3] - box[1]}, {clear:.0%} transparent")

if __name__ == "__main__":
    os.makedirs(RAW_DIR, exist_ok=True)
    os.makedirs(OUT_DIR, exist_ok=True)
    for pose, (action, extra_negative, mirror) in POSES.items():
        final = os.path.join(OUT_DIR, f"{pose}.png")
        if os.path.exists(final):
            print(f"{pose}: exists, skipping")
            continue
        raw = os.path.join(RAW_DIR, f"{pose}_raw.png")
        if not os.path.exists(raw):
            print(f"{pose}: rendering...", flush=True)
            generate(pose, action, extra_negative, raw)
        key_green(raw, final, mirror)
