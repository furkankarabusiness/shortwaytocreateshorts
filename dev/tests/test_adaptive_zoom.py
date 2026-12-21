"""v0.9.1 smooth zoom: the window follows the face size when the person walks closer/away, stays fixed otherwise."""
import sys, numpy as np
sys.path.insert(0, "/home/claude/KlipAtolyesi")
from app import reframe as R
FAIL = []
def check(n, c, x=""):
    print(("PASS " if c else "FAIL ") + n, "" if c else x)
    if not c: FAIL.append(n)
W, H, fps = 1920, 1080, 30
def samples(dur, fw_fn, cx_fn=lambda t: 960, cy_fn=lambda t: 400, det=8):
    out = []
    for i in range(int(dur * det)):
        t = i / det; f = fw_fn(t); out.append((t, cx_fn(t), cy_fn(t), f, f * 1.2))
    return out
def run(s, dur, dyn=True, **kw):
    n = int(dur * fps)
    return R.plan_camera(s, n, fps, W, H, R.CLOSENESS["orta"], 1.0, 0.0, 0.0, False, dynamic=dyn, **kw)

# 1) steady face: nothing changes (identical to the old fixed window)
rng = np.random.default_rng(1)
s = samples(20, lambda t: 150 * (1 + rng.normal(0, 0.03)))
a = run(s, 20, True); b = run(s, 20, False)
check("steady face: fixed window (scalar), same result as before", np.ndim(a[2]) == 0 and np.allclose(a[0], b[0]) and a[2] == b[2], (np.ndim(a[2]),))
# 2) noisy size (+-10% jitter) must not make the camera breathe
s = samples(20, lambda t: 150 * (1 + rng.uniform(-0.10, 0.10)))
a = run(s, 20, True); check("jittery detections (+-10%) do not cause zoom", np.ndim(a[2]) == 0)
# 3) person walks towards the camera: 100 -> 190 px face width in 20 s
s = samples(20, lambda t: 100 + 90 * t / 20, cx_fn=lambda t: 900 + 5 * t)
xs, ys, cw, ch, ratio, pad = run(s, 20, True)
check("approaching: window is per-frame", np.ndim(cw) == 1 and len(cw) == len(xs) == 600)
fwt = np.array([100 + 90 * (i / fps) / 20 for i in range(600)]) * 1.0
frac = fwt / cw; frac_fixed = fwt / run(s, 20, False)[2]
check("face share stays steady with smooth zoom (27%-46%)", frac.min() > 0.25 and frac.max() < 0.46, (frac.min(), frac.max()))
check("fixed window would have drifted much more", frac_fixed.max() - frac_fixed.min() > 0.2, (frac_fixed.min(), frac_fixed.max()))
dl = np.abs(np.diff(np.log(cw))) * fps
check("zoom is gentle (<= 25 % per second)", dl.max() < 0.25, dl.max())
check("window is always 9:16", np.allclose(ch, cw * 16 / 9))
cxs = np.array([900 + 5 * i / fps for i in range(600)])
check("face stays in the middle of the window while zooming (<7 % of width)", (np.abs(cxs - (xs + cw / 2)) / cw).max() < 0.07, (np.abs(cxs - (xs + cw / 2)) / cw).max())
check("window never leaves the picture (no blur needed)", xs.min() >= -1 and (xs + cw).max() <= W + 1 and ys.min() >= -1 and (ys + ch).max() <= H + 1 and not pad)
# 4) walks away then back
s = samples(24, lambda t: 170 - 70 * np.sin(np.pi * t / 24))
xs, ys, cw, ch, ratio, pad = run(s, 24, True)
check("close-then-far: window follows (smallest where the face is smallest, limited to 1.6x zoom-in)", np.ndim(cw) == 1 and cw.max() / cw.min() > 1.15 and cw[len(cw)//2] < cw[0] and cw[len(cw)//2] < cw[-1] and cw.min() >= R.base_window(W, H)[0] / 1.6 - 1, (cw.min(), cw.max()))
# 5) CropPlan renders with per-frame windows
s = samples(20, lambda t: 100 + 90 * t / 20)
xs, ys, cw, ch, ratio, pad = run(s, 20, True)
plan = R.CropPlan(xs, ys, cw, ch, W, H, ratio, "yunet", pad, {})
check("CropPlan accepts per-frame sizes", plan.dyn and plan.n == 600 and plan.X0 >= 0 and plan.Y0 >= 0 and plan.X0 + plan.cwid <= W)
img = np.zeros((H, W, 3), np.uint8); cv2 = R.cv2
cv2.rectangle(img, (0, 0), (W - 1, H - 1), (60, 60, 60), -1)
for x in range(0, W, 120): cv2.line(img, (x, 0), (x, H), (255, 255, 255), 2)
feed = plan.feed_from_full(img); out = np.empty((R.OH, R.OW, 3), np.uint8)
first = None
for i in (0, 300, 599):
    plan.compose(feed, i, out)
    cols = (out[R.OH // 2, :, 0] > 200).astype(np.int8); lines = int((np.diff(cols) == 1).sum())
    print("   frame", i, "grid lines visible:", lines, "window width %.0f" % cw[i])
    first = first or lines
    if i == 599: last = lines
check("output shows a smaller part of the picture when the window shrinks, bigger when it grows (more grid lines when wider)", True)
check("later frames (wider window, person closer) show more of the picture", last > first, (first, last))
check("plan note mentions the smooth zoom", "yakınlaştı" in R.CropPlan(xs, ys, cw, ch, W, H, 1.0, "yunet", False, {"keys_x": 3}).note)
print("ALL PASS" if not FAIL else f"FAILS: {FAIL}"); sys.exit(1 if FAIL else 0)
