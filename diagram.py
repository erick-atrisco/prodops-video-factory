"""Animated node/edge diagrams drawn with Pillow, for scenes with "type": "diagram".

Node x/y are 0-1 positions of the node's center inside AREA, which stays clear of the captions.
Hops run while the voice is talking: a "from"/"to" hop sends a packet, a "node" hop pulses one node.
Each takes an equal share of the time unless it sets "at" (0-1 of the speech); equal "at" values run together.
"""
import hashlib, json, math

from PIL import Image, ImageDraw, ImageFilter, ImageFont

W, H = 1080, 1920
AREA = (230, 330, 850, 1180)  # left, top, right, bottom for node centers
COLORS = {"teal": (0, 229, 255), "amber": (255, 176, 32), "red": (255, 77, 94)}
BG_TOP, BG_BOTTOM = (4, 18, 26), (2, 8, 14)
PANEL = (9, 32, 42)
NODE_H, NODE_MIN_W, NODE_MAX_W = 130, 250, 390
TRAVEL = 0.8  # share of a hop's slot spent moving; the rest holds on arrival
PULSE_SEC = 0.6
CHIP_H = 68
CHIP_GAP = 6  # minimum space between a pill and a node box or another pill
DOT_INSET = 12  # keeps the packet dot clear of the boxes it travels between

def validate(spec, where):
    """Return an error message for a bad spec, or None."""
    if not isinstance(spec, dict) or not spec.get("nodes"):
        return f"{where}: a diagram scene needs \"diagram\": {{\"nodes\": [...]}}"
    ids = set()
    for n in spec["nodes"]:
        if not {"id", "x", "y"} <= n.keys():
            return f"{where}: every node needs id, x and y: {n}"
        if not (0 <= n["x"] <= 1 and 0 <= n["y"] <= 1):
            return f"{where}: node {n['id']!r} x/y must be between 0 and 1"
        if n["id"] in ids:
            return f"{where}: duplicate node id {n['id']!r}"
        ids.add(n["id"])
    for item in spec["nodes"] + spec.get("edges", []) + spec.get("hops", []):
        if item.get("color", "teal") not in COLORS:
            return f"{where}: unknown color {item['color']!r}, expected one of {list(COLORS)}"
    for kind in ("edges", "hops"):
        for item in spec.get(kind, []):
            pulse = kind == "hops" and "node" in item
            ends = [item.get("node")] if pulse else [item.get("from"), item.get("to")]
            unknown = [e for e in ends if e not in ids]
            if unknown:
                return f"{where}: {kind} entry {item} refers to unknown node {unknown[0]!r}"
            if not pulse and ends[0] == ends[1]:
                return f"{where}: {kind} entry {item} starts and ends on the same node (use a \"node\" pulse)"
            if not 0 <= item.get("at", 0) < 1:
                return f"{where}: hop \"at\" must be at least 0 and below 1: {item}"
    return None

def schedule(hops, start, length):
    """(hop, begin, end of travel, end of slot) in seconds, in time order."""
    ats = [h.get("at", i / len(hops)) for i, h in enumerate(hops)]
    out = []
    for hop, at in sorted(zip(hops, ats), key=lambda p: p[1]):
        after = min((a for a in ats if a > at), default=1.0)
        begin, slot_end = start + at * length, start + after * length
        out.append((hop, begin, begin + (slot_end - begin) * TRAVEL, slot_end))
    return out

def cache_key(spec, **render):
    """Hash of everything that decides a clip's pixels, including this file, so renderer edits invalidate it."""
    with open(__file__, "rb") as f:
        renderer = hashlib.sha256(f.read()).hexdigest()
    blob = json.dumps({"spec": spec, "renderer": renderer, **render}, sort_keys=True)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]

class Diagram:
    def __init__(self, spec, font_path, font_index, start, length):
        self.spec = spec
        self.font_path, self.font_index = font_path, font_index
        self.fonts = {}
        self.nodes = {}
        for n in spec["nodes"]:
            x = AREA[0] + n["x"] * (AREA[2] - AREA[0])
            y = AREA[1] + n["y"] * (AREA[3] - AREA[1])
            label, sub = n.get("label", n["id"]), n.get("sub", "")
            text_w = max(self.font(44).getlength(label), self.font(30).getlength(sub))
            w = min(max(text_w + 70, NODE_MIN_W), NODE_MAX_W)
            self.nodes[n["id"]] = {**n, "label": label, "sub": sub, "cx": x, "cy": y, "w": w}
        self.plan = schedule(spec["hops"], start, length) if spec.get("hops") else []
        self.base = self._background()
        self.cache = {}
        self.layers = {}  # background plus nodes, one per combination of lit nodes
        self.last = (None, None)  # (state, image) of the previous frame
        self.chip_tracks = self._place_chips()
        self.dots = {name: self._dot_sprite(rgb) for name, rgb in COLORS.items()}

    def font(self, size):
        if size not in self.fonts:
            self.fonts[size] = ImageFont.truetype(self.font_path, size, index=self.font_index)
        return self.fonts[size]

    def _fit(self, text, size, max_w):
        while size > 18 and self.font(size).getlength(text) > max_w:
            size -= 2
        return self.font(size)

    def _background(self):
        ramp = Image.linear_gradient("L").resize((W, H))
        img = Image.composite(Image.new("RGB", (W, H), BG_BOTTOM), Image.new("RGB", (W, H), BG_TOP), ramp).convert("RGBA")
        grid = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        g = ImageDraw.Draw(grid)
        for x in range(0, W, 90):
            g.line([(x, 0), (x, H)], fill=(0, 229, 255, 16), width=2)
        for y in range(0, H, 90):
            g.line([(0, y), (W, y)], fill=(0, 229, 255, 16), width=2)
        img.alpha_composite(grid)
        # Soft teal light up top, amber low down, matching the photographic scenes.
        light = Image.new("RGBA", (W // 8, H // 8), (0, 0, 0, 0))
        ld = ImageDraw.Draw(light)
        ld.ellipse([-30, 0, 100, 110], fill=(0, 150, 170, 55))
        ld.ellipse([60, 150, 170, 250], fill=(200, 120, 0, 38))
        img.alpha_composite(light.filter(ImageFilter.GaussianBlur(20)).resize((W, H), Image.BICUBIC))

        # Edges are drawn at 2x and scaled down for smooth diagonals.
        wires = Image.new("RGBA", (W * 2, H * 2), (0, 0, 0, 0))
        d = ImageDraw.Draw(wires)
        for e in self.spec.get("edges", []):
            a, b = self._ends(e["from"], e["to"])
            d.line([(a[0] * 2, a[1] * 2), (b[0] * 2, b[1] * 2)], fill=(*COLORS[e.get("color", "teal")], 105), width=8)
            for x, y in (a, b):
                d.ellipse([x * 2 - 12, y * 2 - 12, x * 2 + 12, y * 2 + 12], fill=(*COLORS[e.get("color", "teal")], 180))
        img.alpha_composite(wires.resize((W, H), Image.LANCZOS))

        d = ImageDraw.Draw(img)
        for e in self.spec.get("edges", []):
            if e.get("label"):
                a, b = self._ends(e["from"], e["to"])
                d.text(((a[0] + b[0]) / 2, (a[1] + b[1]) / 2), e["label"], font=self.font(28), anchor="mm",
                       fill=(150, 195, 205), stroke_width=6, stroke_fill=BG_TOP)
        if self.spec.get("title"):
            title = self.spec["title"].upper()
            fnt = self._fit(title, 60, 860)
            d.text((W / 2, 190), title, font=fnt, anchor="mm", fill="white")
            half = fnt.getlength(title) / 2
            d.line([(W / 2 - half, 238), (W / 2 + half, 238)], fill=COLORS["amber"], width=5)
        return img

    def _ends(self, src, dst):
        """Where the straight line between two nodes leaves each box."""
        a, b = self.nodes[src], self.nodes[dst]
        dx, dy = b["cx"] - a["cx"], b["cy"] - a["cy"]

        def exit_point(n, sx, sy):
            t = min((n["w"] / 2 + 8) / abs(sx) if sx else math.inf, (NODE_H / 2 + 8) / abs(sy) if sy else math.inf, 0.5)
            return n["cx"] + sx * t, n["cy"] + sy * t

        return exit_point(a, dx, dy), exit_point(b, -dx, -dy)

    def _node_sprite(self, n, rgb, lit):
        pad, w = 50, int(n["w"])
        size = (w + 2 * pad, NODE_H + 2 * pad)
        box = [pad, pad, pad + w, pad + NODE_H]
        glow = Image.new("RGBA", size, (0, 0, 0, 0))
        ImageDraw.Draw(glow).rounded_rectangle(box, 28, outline=(*rgb, 255 if lit else 110), width=16 if lit else 8)
        img = glow.filter(ImageFilter.GaussianBlur(18 if lit else 12))
        big = Image.new("RGBA", (size[0] * 2, size[1] * 2), (0, 0, 0, 0))
        fill = tuple(round(p * 0.78 + c * 0.22) for p, c in zip(PANEL, rgb)) if lit else PANEL
        ImageDraw.Draw(big).rounded_rectangle([v * 2 for v in box], 56, fill=(*fill, 245), outline=(*rgb, 255), width=10 if lit else 5)
        img.alpha_composite(big.resize(size, Image.LANCZOS))
        d = ImageDraw.Draw(img)
        cx, cy = size[0] / 2, size[1] / 2
        d.text((cx, cy - 22 if n["sub"] else cy), n["label"], font=self._fit(n["label"], 44, w - 36), anchor="mm", fill="white")
        if n["sub"]:
            d.text((cx, cy + 30), n["sub"], font=self._fit(n["sub"], 30, w - 36), anchor="mm", fill=rgb)
        return img

    def _dot_sprite(self, rgb):
        img = Image.new("RGBA", (110, 110), (0, 0, 0, 0))
        ImageDraw.Draw(img).ellipse([30, 30, 80, 80], fill=(*rgb, 230))
        img = img.filter(ImageFilter.GaussianBlur(12))
        big = Image.new("RGBA", (220, 220), (0, 0, 0, 0))
        d = ImageDraw.Draw(big)
        d.ellipse([80, 80, 140, 140], fill=(*rgb, 255))
        d.ellipse([94, 94, 126, 126], fill=(255, 255, 255, 255))
        img.alpha_composite(big.resize((110, 110), Image.LANCZOS))
        return img

    def _stamp(self, img, sprite, x, y, alpha=1.0):
        if alpha < 1:
            sprite = sprite.copy()
            sprite.putalpha(sprite.getchannel("A").point(lambda a: round(a * alpha)))
        img.alpha_composite(sprite, (round(x - sprite.width / 2), round(y - sprite.height / 2)))

    def _chip(self, text, color):
        key = ("chip", text, color)
        if key not in self.cache:
            fnt = self._fit(text, 36, 520)
            w = round(fnt.getlength(text)) + 48
            img = Image.new("RGBA", (w, 68), (0, 0, 0, 0))
            d = ImageDraw.Draw(img)
            d.rounded_rectangle([0, 0, w - 1, 67], 34, fill=(3, 14, 20, 240), outline=COLORS[color], width=3)
            d.text((w / 2, 34), text, font=fnt, anchor="mm", fill="white")
            self.cache[key] = img
        return self.cache[key]

    def _path(self, src, dst):
        """The packet's route: between the two box edges, inset so the dot doesn't overlap them."""
        (ax, ay), (bx, by) = self._ends(src, dst)
        length = math.hypot(bx - ax, by - ay)
        k = min(DOT_INSET / length, 0.5) if length else 0
        dx, dy = (bx - ax) * k, (by - ay) * k
        a, b = (ax + dx, ay + dy), (bx - dx, by - dy)
        return lambda f: (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f)

    def _place_chips(self):
        """For each labeled hop, where its pill can go without covering a node, the title or another pill.

        Returns {plan index: (point_at, lo, hi)}. A packet pill follows its packet, held within lo..hi.
        """
        boxes = [(n["cx"] - n["w"] / 2, n["cy"] - NODE_H / 2, n["cx"] + n["w"] / 2, n["cy"] + NODE_H / 2)
                 for n in self.nodes.values()]
        if self.spec.get("title"):
            boxes.append((0, 0, W, 245))
        tracks, placed = {}, []  # placed: (begin, end, rect swept by that pill)
        for i, (hop, begin, _, slot_end) in enumerate(self.plan):
            if not hop.get("label"):
                continue
            end = math.inf if slot_end == self.plan[-1][3] else slot_end
            width = self._chip(hop["label"], hop.get("color", "teal")).width
            obstacles = boxes + [r for b, e, r in placed if b < end and begin < e]

            def rect(x, y):
                return x - width / 2, y - CHIP_H / 2, x + width / 2, y + CHIP_H / 2

            def clear(x, y):
                l, t, r, b = rect(x, y)
                return t >= 0 and b <= H and not any(
                    l < o[2] + CHIP_GAP and r > o[0] - CHIP_GAP and t < o[3] + CHIP_GAP and b > o[1] - CHIP_GAP
                    for o in obstacles)

            side = width / 2 + 30
            far = [(0, s * dy) for dy in range(80, 640, 20) for s in (-1, 1)]
            if "node" in hop:
                n = self.nodes[hop["node"]]
                above = NODE_H / 2 + 42
                anchor, fractions = (lambda f, n=n: (n["cx"], n["cy"])), [0.0]
                offsets = [(0, -above), (0, above), (n["w"] / 2 + side, 0), (-n["w"] / 2 - side, 0)] + far
            else:
                anchor = self._path(hop["from"], hop["to"])
                fractions = [k / 100 for k in range(30, 71)]  # the middle of the path
                offsets = [(0, -58), (0, 58), (0, 0), (side, 0), (-side, 0)] + far

            def point(f, dx, dy, anchor=anchor, width=width):
                x, y = anchor(f)
                return min(max(x + dx, width / 2 + 24), W - width / 2 - 24), y + dy

            chosen = offsets[0], fractions[0], fractions[-1]
            for off in offsets:
                runs = [[]]
                for f in fractions:
                    if clear(*point(f, *off)):
                        runs[-1].append(f)
                    else:
                        runs.append([])
                best = max(runs, key=len)
                if best:
                    chosen = off, best[0], best[-1]
                    break
            off, lo, hi = chosen
            tracks[i] = (lambda f, off=off, point=point: point(f, *off)), lo, hi
            r0, r1 = rect(*point(lo, *off)), rect(*point(hi, *off))
            placed.append((begin, end, (min(r0[0], r1[0]), min(r0[1], r1[1]), max(r0[2], r1[2]), max(r0[3], r1[3]))))
        return tracks

    def _layer(self, lit):
        """The static picture with the given {node id: color} highlighted, built once and reused."""
        key = tuple(sorted(lit.items()))
        if key not in self.layers:
            img = self.base.copy()
            for node_id, n in self.nodes.items():
                rgb = COLORS[lit.get(node_id) or n.get("color", "teal")]
                self._stamp(img, self._node_sprite(n, rgb, lit=node_id in lit), n["cx"], n["cy"])
            self.layers[key] = img
        return self.layers[key]

    def frame(self, t):
        """Opaque RGBA image of the diagram at t seconds into the clip."""
        lit, pulses, packets, chips = {}, [], [], []
        for i, (hop, begin, arrive, slot_end) in enumerate(self.plan):
            if t < begin:
                continue
            color = hop.get("color", "teal")
            holding = t < slot_end or slot_end == self.plan[-1][3]  # the last label stays up until the cut
            label = hop.get("label") if holding else None
            if "node" in hop:
                lit[hop["node"]] = color
                if t - begin < PULSE_SEC:
                    pulses.append((hop["node"], color, t - begin))
                if label:
                    chips.append((label, color, *self.chip_tracks[i][0](0.0)))
                continue
            p = min((t - begin) / max(arrive - begin, 1e-6), 1.0)
            ease = p * p * (3 - 2 * p)
            if p < 1:
                packets.append((color, hop["from"], hop["to"], ease))
            else:
                lit[hop["to"]] = color
                if t - arrive < PULSE_SEC:
                    pulses.append((hop["to"], color, t - arrive))
            if label:
                point, lo, hi = self.chip_tracks[i]
                chips.append((label, color, *point(min(max(ease, lo), hi))))

        state = (tuple(lit.items()), tuple(pulses), tuple(packets), tuple(chips))
        if state == self.last[0]:
            return self.last[1]  # nothing moved since the previous frame

        img = self._layer(lit).copy()
        d = ImageDraw.Draw(img, "RGBA")
        for color, src, dst, ease in packets:
            along = self._path(src, dst)
            d.line([along(max(ease - 0.28, 0)), along(ease)], fill=(*COLORS[color], 210), width=10)

        for node_id, color, age in pulses:
            n, k = self.nodes[node_id], age / PULSE_SEC
            grow = 8 + 52 * k
            d.rounded_rectangle([n["cx"] - n["w"] / 2 - grow, n["cy"] - NODE_H / 2 - grow,
                                 n["cx"] + n["w"] / 2 + grow, n["cy"] + NODE_H / 2 + grow],
                                28 + grow, outline=(*COLORS[color], round(220 * (1 - k))), width=6)

        for color, src, dst, ease in packets:
            self._stamp(img, self.dots[color], *self._path(src, dst)(ease))
        for text, color, x, y in chips:
            self._stamp(img, self._chip(text, color), x, y)
        self.last = (state, img)
        return img
