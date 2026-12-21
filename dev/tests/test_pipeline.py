import sys, time, json, os
sys.path.insert(0, "/home/claude/KlipAtolyesi")
import numpy as np, cv2
from app import config, media, reframe, captions, render

SRC = "/tmp/test_src.mp4"
meta = media.probe(SRC)
print("probe", meta)
proj = {"id": "t1", "path": SRC, **meta}
settings = dict(config.DEFAULTS)
settings["caption_style"] = "vurgulu"

# ---- 1) tracking accuracy
t0 = time.time()
samples = reframe.track_faces(SRC, 0, 12, meta["width"], meta["height"])
print("detector:", reframe.get_detector().kind, "samples", len(samples),
      "found", sum(1 for s in samples if s[1] is not None), f"{time.time()-t0:.1f}s")

def truth(t):
    pts = [(0, 420), (2.5, 420), (5.5, 960), (8.0, 960), (10.5, 560), (12, 560)]
    for (a, xa), (b, xb) in zip(pts, pts[1:]):
        if a <= t <= b:
            return xa + (xb - xa) * (t - a) / (b - a)
    return pts[-1][1]

errs = [abs(s[1] - truth(s[0])) for s in samples if s[1] is not None]
print("raw detection x error px: mean %.1f max %.1f" % (np.mean(errs), np.max(errs)))

n = 12 * 30
xs, ys, cw, ch, ratio, _pad = reframe.plan_camera(samples, n, 30, meta["width"], meta["height"], reframe.CLOSENESS["orta"], 1.0)
cam_c = xs + cw / 2
e2 = [abs(cam_c[i] - truth(i / 30)) for i in range(n)]
print("window", round(cw, 1), round(ch, 1), "ratio", round(ratio, 2))
print("camera centre vs truth px: mean %.1f max %.1f (window width %.0f)" % (np.mean(e2), np.max(e2), cw))
v = np.abs(np.diff(cam_c)) * 30
print("max camera speed px/s %.0f ; jitter (2nd diff) max %.2f px/frame^2" % (v.max(), np.abs(np.diff(cam_c, 2)).max()))

# ---- 2) captions look
words = []
txt = "Merhaba arkadaşlar, bugün çok güzel bir kahvaltı hazırladık. İstanbul'da ğüşiöç İI ıi harika değil mi?".split()
tt = 0.3
for w in txt:
    words.append({"w": w, "s": round(tt, 3), "e": round(tt + 0.33, 3)})
    tt += 0.38
print("words", len(words))
for style in ("vurgulu", "sade", "kutulu"):
    s2 = dict(settings, caption_style=style)
    tr = captions.CaptionTrack(words, s2)
    canvas = np.full((1920, 1080, 3), 90, np.uint8)
    tr.apply(canvas, 1.2)
    cv2.imwrite(f"/tmp/cap_{style}.png", canvas[1000:1500])

# ---- 3) full render of a 6 s clip with preview
clip = {"start": 2.0, "end": 8.5}
rel = [{"w": w["w"], "s": w["s"], "e": w["e"]} for w in words]
t0 = time.time()
jpg, info = render.preview_jpeg(proj, clip, settings, rel, 0.5)
open("/tmp/preview_mid.jpg", "wb").write(jpg)
print("preview", info, f"{time.time()-t0:.1f}s")
prog = []
t0 = time.time()
out = render.render_clip(proj, clip, settings, rel, "/tmp/out_test.mp4",
                         lambda f, m: prog.append(f), lambda: False)
print("render done", f"{time.time()-t0:.1f}s", os.path.getsize(out), "bytes")
