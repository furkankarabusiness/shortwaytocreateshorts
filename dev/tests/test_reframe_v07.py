"""v0.7 reframing: keyframed camera keeps the face centred, closer, inside the platform safe zone."""
import os, sys, tempfile
os.environ["KLIP_HOME"] = tempfile.mkdtemp(prefix="kh_rf_")
sys.path.insert(0, "/home/claude/KlipAtolyesi")
import numpy as np, cv2
from app import reframe as R, config, localai

fails = []
def ok(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name, extra if not cond else "")
    if not cond: fails.append(name)

# ---- 1. unit: synthetic wandering face
fps, dur = 60, 10
n = fps * dur
ts = np.arange(0, dur, 1 / 8.)
rng = np.random.default_rng(3)
cx = 960 + 400 * np.sin(ts / 2.2) + rng.normal(0, 4, len(ts))
cy = 450 + 60 * np.sin(ts / 1.3) + rng.normal(0, 3, len(ts))
S = [(t, x, y, 300., 330.) for t, x, y in zip(ts, cx, cy)]
t = np.arange(n) / fps
for name in ("uzak", "orta", "yakin"):
    info = {}
    xs, ys, cw, ch, ratio, pad = R.plan_camera(S, n, fps, 1920, 1080, R.CLOSENESS[name], info=info)
    offx = (np.interp(t, ts, cx) - (xs + cw / 2)) / cw
    offy = (np.interp(t, ts, cy) - (ys + R.FACE_Y * ch)) / ch
    vis = 300 / cw
    ok(f"{name}: face centred horizontally (max {abs(offx).max():.3f})", abs(offx).max() < 0.03)
    ok(f"{name}: face at safe height (max {abs(offy).max():.3f})", abs(offy).max() < 0.03)
    ok(f"{name}: face width {vis:.2f} of picture", abs(vis - R.CLOSENESS[name]) < 0.01)
    ok(f"{name}: few keyframes {info['keys_x']},{info['keys_y']}", info["keys_x"] < 40 and info["keys_y"] < 40)
ok("orta is clearly closer than the old 0.21", R.CLOSENESS["orta"] >= 0.30)
ok("never extreme close-up", R.MAX_FACE <= 0.48)

# ---- 2. smoothness: no jumps between frames (max speed)
xs, ys, cw, ch, *_ = R.plan_camera(S, n, fps, 1920, 1080, R.CLOSENESS["orta"])
ok("camera glides (no frame jump > 1.5% of width)", np.abs(np.diff(xs)).max() < 0.015 * cw, np.abs(np.diff(xs)).max())
# a face that stands still: camera must hold
Sstill = [(t_, 900. + rng.normal(0, 3), 500. + rng.normal(0, 3), 300., 330.) for t_ in ts]
info = {}
xs, ys, cw, ch, *_ = R.plan_camera(Sstill, n, fps, 1920, 1080, R.CLOSENESS["orta"], info=info)
ok("still face -> hold (<=3 keys)", info["keys_x"] <= 3 and (xs.max() - xs.min()) < 0.02 * cw, (info, xs.max() - xs.min()))

# ---- 3. face near the frame edge: overhang lets it get (nearly) centred, no crash, no NaN
Sedge = [(t_, 140. + 20 * np.sin(t_), 500., 300., 330.) for t_ in ts]
xs, ys, cw, ch, ratio, pad = R.plan_camera(Sedge, n, fps, 1920, 1080, R.CLOSENESS["orta"])
off = (np.interp(t, ts, [s[1] for s in Sedge]) - (xs + cw / 2)) / cw
ok("edge face: finite and pad flagged", np.isfinite(xs).all() and pad)
ok("edge face: still within 30% of centre", abs(off).max() < 0.30, abs(off).max())
# padding off: window stays inside the picture
xs, ys, cw, ch, ratio, pad = R.plan_camera(Sedge, n, fps, 1920, 1080, R.CLOSENESS["orta"], allow_pad=False)
ok("no-pad: inside the picture", xs.min() >= -1 and ys.min() >= -1 and (xs + cw).max() <= 1921 and (ys + ch).max() <= 1081 and not pad)
# detection gaps
Sgap = [(t_, (None if 3 < t_ < 5 else 960.), (None if 3 < t_ < 5 else 450.), 300., 330.) for t_ in ts]
Sgap = [(a, b, c, (d if b is not None else None), (e if b is not None else None)) for a, b, c, d, e in Sgap]
xs, ys, cw, ch, ratio, pad = R.plan_camera(Sgap, n, fps, 1920, 1080, R.CLOSENESS["orta"])
ok("gaps bridged", np.isfinite(xs).all() and 0.5 < ratio < 1)
ok("no face -> centre crop", np.allclose(R.plan_camera([(0, None, None, None, None)] * 20, n, fps, 1920, 1080, 0.3)[0], (1920 - 607.5) / 2, atol=1))
# portrait source
xs, ys, cw, ch, ratio, pad = R.plan_camera([(t_, 540., 900., 300., 330.) for t_ in ts], n, fps, 1080, 1920, 0.33)
ok("portrait source: no shrink bars", not pad and cw <= 1080 + 1)
# pchip never overshoots
tk, vk = np.array([0, 1, 2, 3.]), np.array([0, 10, 10, 0.])
v = R._pchip(tk, vk, np.linspace(0, 3, 300))
ok("pchip no overshoot", v.min() >= -1e-9 and v.max() <= 10 + 1e-9)

# ---- 4. real frames: render the vlog test video and measure the face in the OUTPUT
vid = "/tmp/vlog_src.mp4"
if not os.path.exists(vid):
    os.system(f"python3 /home/claude/mk_vlog_video.py {vid}")
cap = cv2.VideoCapture(vid)
W, H, vfps = int(cap.get(3)), int(cap.get(4)), cap.get(5)
smp = R.track_faces(vid, 0, 9, W, H)
kind = R.get_detector().kind
nn = 9 * 30
info = {}
xs, ys, cw, ch, ratio, pad = R.plan_camera(smp, nn, 30, W, H, R.CLOSENESS["orta"],
                                           box_scale=(R.HAAR_BOX if kind == "haar" else 1.0), info=info)
plan = R.CropPlan(xs, ys, cw, ch, W, H, ratio, kind, pad, info)
ok("plan note mentions centring + keyframes", "ortada" in plan.note and "anahtar" in plan.note, plan.note)
det = R.get_detector()
res = []
for tt in np.linspace(0.4, 8.5, 9):
    cap.set(cv2.CAP_PROP_POS_FRAMES, int(tt * vfps))
    _, fr = cap.read()
    o = np.empty((R.OH, R.OW, 3), np.uint8)
    plan.compose(plan.feed_from_full(fr), int(tt * 30), o)
    f = det.detect(cv2.resize(o, (540, 960)))
    f = max(f, key=lambda z: z[2] * z[3]) if f else None
    if f is not None:
        res.append((f[0] / 540, f[1] / 960, f[2] / 540 * (R.HAAR_BOX if kind == "haar" else 1.0)))
ok("face found in output frames", len(res) >= 7, len(res))
if res:
    res = np.array(res)
    print("   output face x:", np.round(res[:, 0], 3), "y:", np.round(res[:, 1], 3), "w:", np.round(res[:, 2], 3))
    ok("OUTPUT face centred horizontally (|x-0.5|<0.06)", np.abs(res[:, 0] - 0.5).max() < 0.06)
    ok("OUTPUT face in safe height band 0.20..0.62", (res[:, 1] > 0.20).all() and (res[:, 1] < 0.62).all())
    ok("OUTPUT face 0.27..0.42 of width (not far, not extreme)", (res[:, 2] > 0.26).all() and (res[:, 2] < 0.43).all())

# ---- 5. parser + migration wording
eff = {"closeness": "orta", "allow_pad": True}
ok("'fazla uzak duruyor' -> closer", localai.parse_command("Gördüğün gibi fazla uzak duruyor videolarım.", eff, "clip").get("closeness") == "yakin")
ok("'yüzümü sürekli ortada tut' understood", localai.parse_command("Yüzümü sürekli ortada tut", eff, "clip").get("understood"))
r = localai.parse_command(config.DEFAULT_NOTES, eff, "settings")
ok("default notes -> closeness orta", r.get("closeness", "orta") == "orta", r)
ok("default notes mention centring", "sürekli ortada" in config.DEFAULT_NOTES)
print("ALL PASS" if not fails else f"FAILS: {fails}")
sys.exit(1 if fails else 0)
