"""Word-highlighted burned-in captions, drawn with Pillow and composited with OpenCV."""
import bisect
import functools
import io
import os
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

from . import config
from .common import hex_to_rgb, tr_upper

OW, OH = config.OUT_W, config.OUT_H

STYLES = {
    # upper: UPPERCASE text; hi: how the spoken word is highlighted; stroke/shadow: relative to font size;
    # fill: "col" = text colour setting, "hi" = highlight colour setting; preset: suggested slider values
    "vurgulu": {"upper": True, "hi": "color", "font": "poppins", "stroke": 0.10, "shadow": 0.0, "fill": "col"},
    "sade": {"upper": False, "hi": None, "font": "poppins", "stroke": 0.10, "shadow": 0.0, "fill": "col"},
    "kutulu": {"upper": True, "hi": "box", "font": "poppins", "stroke": 0.10, "shadow": 0.0, "fill": "col"},
    # reference-inspired looks (thick outlined caps / clean geometric caps / gold lowercase)
    "kalin": {"upper": True, "hi": None, "font": "montserrat", "weight": 900, "stroke": 0.12, "shadow": 0.55,
              "fill": "col", "preset": {"caption_size": 76, "caption_y": 62, "caption_words": 3}},
    "kalin_sari": {"upper": True, "hi": None, "font": "montserrat", "weight": 900, "stroke": 0.12, "shadow": 0.55,
                   "fill": "hi", "preset": {"caption_size": 76, "caption_y": 62, "caption_words": 3}},
    "minimal": {"upper": True, "hi": None, "font": "outfit", "stroke": 0.0, "shadow": 0.45, "fill": "col",
                "preset": {"caption_size": 66, "caption_y": 50, "caption_words": 3}},
    "altin": {"upper": False, "hi": None, "font": "montserrat", "weight": 700, "stroke": 0.0, "shadow": 0.35,
              "fill": "hi", "preset": {"caption_size": 56, "caption_y": 57, "caption_words": 2}},
}
PRESETS = {k: v["preset"] for k, v in STYLES.items() if "preset" in v}

_FONT_FILES = {"poppins": "Poppins-Bold.ttf", "montserrat": "Montserrat-Variable.ttf", "outfit": "Outfit-Bold.ttf"}
_FALLBACK_FONTS = [
    "C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/segoeuib.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
]


@functools.lru_cache(maxsize=8)
def _font_bytes(name="poppins"):
    cands = [config.FONT_DIR / _FONT_FILES.get(name, "Poppins-Bold.ttf"), config.FONT_DIR / "Poppins-Bold.ttf"]
    for p in cands + [Path(x) for x in _FALLBACK_FONTS]:
        try:
            if os.path.exists(p):
                return open(p, "rb").read()
        except OSError:
            continue
    raise RuntimeError("Altyazı yazı tipi bulunamadı (app/fonts klasörü).")


@functools.lru_cache(maxsize=96)
def _font(name, weight, size):
    f = ImageFont.truetype(io.BytesIO(_font_bytes(name)), int(size))
    if name == "montserrat":
        try:
            f.set_variation_by_axes([int(weight or 800)])
        except Exception:                      # variable fonts unsupported: use the bold fallback
            f = ImageFont.truetype(io.BytesIO(_font_bytes("poppins")), int(size))
    return f


def build_chunks(words, max_words):
    chunks, cur = [], []
    for w in words:
        if cur:
            last = cur[-1]["w"][-1:]
            gap = w["s"] - cur[-1]["e"]
            if (len(cur) >= max_words or gap > 0.6 or last in ".?!…"
                    or (last in ",;:" and len(cur) >= 2)):
                chunks.append(cur)
                cur = []
        cur.append(w)
    if cur:
        chunks.append(cur)
    return chunks


class CaptionTrack:
    def __init__(self, words, settings):
        self.style = STYLES.get(settings.get("caption_style", "vurgulu"))
        self.enabled = bool(self.style and words)
        if not self.enabled:
            return
        self.size = int(settings.get("caption_size", 80))
        self.cy = float(settings.get("caption_y", 66)) / 100.0 * OH
        self.col = hex_to_rgb(settings.get("caption_color"), (255, 255, 255))
        self.hi = hex_to_rgb(settings.get("caption_hi_color"), (255, 212, 0))
        self.max_w = int(OW * 0.9)
        chunks = build_chunks(words, max(1, int(settings.get("caption_words", 3))))
        self.chunks = []
        for k, ch in enumerate(chunks):
            disp = [self._disp(w["w"]) for w in ch]
            keep = [(w, d) for w, d in zip(ch, disp) if d]
            if not keep:
                continue
            t0 = keep[0][0]["s"] - 0.04
            t1 = keep[-1][0]["e"] + 0.15
            self.chunks.append({"t0": t0, "t1": t1, "starts": [w["s"] for w, _ in keep],
                                "texts": [d for _, d in keep]})
        for k, c in enumerate(self.chunks):
            c["t1"] = max(c["t1"], c["t0"] + 0.3)
            if k + 1 < len(self.chunks):
                c["t1"] = min(c["t1"], self.chunks[k + 1]["t0"])
        self.t0s = [c["t0"] for c in self.chunks]
        self.cache = {}

    def _disp(self, t):
        t = t.strip().strip(".,;:…")
        return tr_upper(t) if self.style["upper"] else t

    # -- rendering
    def _fnt(self, size):
        return _font(self.style.get("font", "poppins"), self.style.get("weight", 700), size)

    def _render(self, texts, active):
        st = self.style
        size = self.size
        font = self._fnt(size)
        widths = [font.getlength(t) for t in texts]
        space = size * 0.28
        total = sum(widths) + space * (len(texts) - 1)
        while total > self.max_w and size > self.size * 0.55:
            size -= 4
            font = self._fnt(size)
            widths = [font.getlength(t) for t in texts]
            space = size * 0.28
            total = sum(widths) + space * (len(texts) - 1)
        stroke = int(round(size * st.get("stroke", 0.1)))
        if st.get("stroke", 0.1) > 0:
            stroke = max(2, stroke)
        shadow = float(st.get("shadow", 0.0))
        pad = stroke + int(size * 0.5)
        asc, desc = font.getmetrics()
        line_h = asc + desc
        size_px = (int(total) + 2 * pad, line_h + 2 * pad)
        img = Image.new("RGBA", size_px, (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        base = self.hi if st.get("fill") == "hi" else self.col
        x = float(pad)
        xs = []
        for i, t in enumerate(texts):
            on = (i == active)
            fill, sw = base, stroke
            if st["hi"] == "color" and on:
                fill = self.hi
            if st["hi"] == "box" and on:
                d.rounded_rectangle([x - 0.14 * size, pad + 0.06 * size, x + widths[i] + 0.14 * size,
                                     pad + line_h - 0.02 * size], radius=0.28 * size,
                                    fill=self.hi + (255,))
                fill, sw = (20, 20, 20), 0
            d.text((x, pad), t, font=font, fill=fill + (255,), stroke_width=sw,
                   stroke_fill=(0, 0, 0, 255))
            xs.append((x, t, sw))
            x += widths[i] + space
        if shadow > 0:                                   # soft drop shadow under the whole line
            m = Image.new("L", size_px, 0)
            md = ImageDraw.Draw(m)
            for x_, t, sw in xs:
                md.text((x_, pad), t, font=font, fill=255, stroke_width=sw)
            m = m.filter(ImageFilter.GaussianBlur(max(1.0, size * 0.04)))
            m = ImageChops.offset(m, 0, int(size * 0.05))
            sh = Image.new("RGBA", size_px, (0, 0, 0, 0))
            sh.putalpha(m.point(lambda v: int(v * shadow)))
            img = Image.alpha_composite(sh, img)
        arr = np.asarray(img)
        a = arr[:, :, 3:4]
        bgr = arr[:, :, :3][:, :, ::-1]
        prem = ((bgr.astype(np.uint16) * a) // 255).astype(np.uint8)
        inv = np.repeat(255 - a, 3, axis=2).astype(np.uint8)
        h, w = prem.shape[:2]
        x0 = (OW - w) // 2
        y0 = int(min(max(0, self.cy - h / 2.0), OH - h))
        return x0, y0, np.ascontiguousarray(prem), np.ascontiguousarray(inv)

    def overlay_at(self, t):
        if not self.enabled or not self.chunks:
            return None
        k = bisect.bisect_right(self.t0s, t) - 1
        if k < 0:
            return None
        c = self.chunks[k]
        if t > c["t1"]:
            return None
        a = max(0, bisect.bisect_right(c["starts"], t) - 1)
        key = (k, a)
        if key not in self.cache:
            self.cache[key] = self._render(c["texts"], a)
        return self.cache[key]

    def nearest_time(self, t):
        """t itself if a caption is on screen, else the start of the closest caption (for previews)."""
        if not self.enabled or not self.chunks or self.overlay_at(t) is not None:
            return t
        best = min(self.chunks, key=lambda c: min(abs(c["t0"] - t), abs(c["t1"] - t)))
        return min(max(t, best["t0"] + 0.08), best["t1"] - 0.05)

    def apply(self, frame, t):
        ov = self.overlay_at(t)
        if ov is None:
            return
        x0, y0, prem, inv = ov
        h, w = prem.shape[:2]
        roi = frame[y0:y0 + h, x0:x0 + w]
        tmp = cv2.multiply(roi, inv, scale=1.0 / 255.0)
        frame[y0:y0 + h, x0:x0 + w] = cv2.add(tmp, prem)
