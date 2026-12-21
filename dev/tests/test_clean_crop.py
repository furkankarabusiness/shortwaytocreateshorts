"""v0.7.3: plain crop without any blur is the default; notes must not switch the blur on; real frames have no blur bands."""
import os, sys, tempfile, json
os.environ["KLIP_HOME"] = tempfile.mkdtemp(prefix="kh_cc_")
sys.path.insert(0, "/home/claude/KlipAtolyesi")
import numpy as np, cv2
from app import reframe as R, config, localai, revise

fails = []
def ok(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name, extra if not cond else "")
    if not cond: fails.append(name)

# ---- 1. defaults + migration
ok("default: no blur fill", config.DEFAULTS["allow_pad"] is False and config.load_settings()["allow_pad"] is False)
config.write_json(config.SETTINGS_FILE, {"_v": 4, "allow_pad": True, "hints": "Hale", "closeness": "yakin", "layout": "crop"})
config._upgrade_settings()
s = config.read_json(config.SETTINGS_FILE, {})
ok("migration v4 -> v5 turns blur off, keeps the rest", s["_v"] == 5 and s["allow_pad"] is False and s["hints"] == "Hale" and s["closeness"] == "yakin", s)
config.write_json(config.SETTINGS_FILE, {"_v": 5, "allow_pad": True})
config._upgrade_settings()
ok("a later explicit choice is not overwritten again", config.read_json(config.SETTINGS_FILE, {})["allow_pad"] is True)
config.write_json(config.SETTINGS_FILE, {"_v": 1, "allow_pad": True, "notes": ""})
config._upgrade_settings()
s = config.read_json(config.SETTINGS_FILE, {})
ok("very old settings -> v5 and no blur", s["_v"] == 5 and s["allow_pad"] is False and s["fps"] == 60, s)
os.remove(config.SETTINGS_FILE)

# ---- 2. notes / commands
eff = {"closeness": "orta", "allow_pad": False}
for txt in (config.DEFAULT_NOTES, "Yüzüm hiçbir zaman çok yakın olmasın.", "yüzüm uzak olsun ama çok da uzak olmasın"):
    r = localai.parse_command(txt, eff, "settings")
    ok(f"notes do not turn the blur on: {txt[:40]!r}", "allow_pad" not in r, r)
r = localai.parse_command("daha uzak dursun", eff, "clip")
ok("explicit per-clip 'daha uzak' still may open the blur", r.get("allow_pad") is True, r)
clip = {"ov": {}}
msg = revise.apply_quick(clip, {"closeness": "orta", "allow_pad": False}, "uzaklastir")
ok("quick 'Uzaklaştır' says the blur was opened", clip["ov"].get("allow_pad") is True and "bulanık dolgu" in msg, msg)
clip = {"ov": {}}
msg = revise.apply_quick(clip, {"closeness": "orta", "allow_pad": True}, "uzaklastir")
ok("quick 'Uzaklaştır' with blur already on: no extra text", "bulanık" not in msg, msg)
r = localai.parse_command("bulanık dolgu olmasın", {"allow_pad": True}, "clip")
ok("'bulanık olmasın' still turns it off", r.get("allow_pad") is False, r)

# ---- 3. real frames: a close-up vlog (face ~20% of the picture width)
vid = "/tmp/vlog_src.mp4"
if not os.path.exists(vid):
    os.system(f"python3 /home/claude/mk_vlog_video.py {vid}")
cap = cv2.VideoCapture(vid)
W, H, vfps = int(cap.get(3)), int(cap.get(4)), cap.get(5)
smp = R.track_faces(vid, 0, 9, W, H)
kind = R.get_detector().kind
box = R.HAAR_BOX if kind == "haar" else 1.0
nn = 9 * 30

def build(allow_pad):
    info = {}
    xs, ys, cw, ch, ratio, pad = R.plan_camera(smp, nn, 30, W, H, R.CLOSENESS["orta"], allow_pad=allow_pad, box_scale=box, info=info)
    return R.CropPlan(xs, ys, cw, ch, W, H, ratio, kind, pad, info), (xs, ys, cw, ch)

def edge_detail(plan, frac=0.10):
    """mean |Laplacian| in the top and bottom bands of the output: ~0 = blurred fill, high = real picture."""
    vals = []
    for tt in (1.0, 3.0, 5.5, 7.5):
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(tt * vfps)); _, fr = cap.read()
        o = np.empty((R.OH, R.OW, 3), np.uint8)
        plan.compose(plan.feed_from_full(fr), int(tt * 30), o)
        g = cv2.cvtColor(o, cv2.COLOR_BGR2GRAY)
        lap = np.abs(cv2.Laplacian(g, cv2.CV_32F))
        b = int(R.OH * frac)
        vals.append((float(lap[:b].mean()), float(lap[-b:].mean())))
    return np.array(vals)

clean, (xs, ys, cw, ch) = build(False)
fill, (xs2, ys2, cw2, ch2) = build(True)
cw0, ch0 = R.base_window(W, H)
ok("clean: window never larger than the picture (no zoom-out)", cw <= cw0 + 1 and ch <= H + 1, (cw, ch))
ok("clean: plan has no padding", clean.pad is False)
ok("blur mode (control): this close-up DOES need padding", fill.pad is True and ch2 > H, (ch2, H))
dc, df = edge_detail(clean), edge_detail(fill)
print("   top/bottom detail  clean:", np.round(dc.mean(0), 2), " blur-fill:", np.round(df.mean(0), 2))
ok("clean: top and bottom bands show the real picture (not blurred)", dc.min() > 1.0 and dc.min() > 2.5 * df.max(), (dc.min(), df.max()))
ok("control: blur-fill bands really are flat", df.max() < 1.0, df)
print("   note:", clean.note)
ok("clean: note is honest when the face is large", "ortada" in clean.note, clean.note)
fr_ratio = clean.info.get("face_ratio", 0)
print("   face_ratio in clean crop:", round(fr_ratio, 3))
if fr_ratio > R.MAX_FACE:
    ok("clean: note warns that the face stays big", "bulanıksız" in clean.note, clean.note)
else:
    ok("clean: no warning needed", "bulanıksız" not in clean.note)

# face stays centred in the clean crop
det = R.get_detector()
res = []
for tt in np.linspace(0.4, 8.5, 9):
    cap.set(cv2.CAP_PROP_POS_FRAMES, int(tt * vfps)); _, fr = cap.read()
    o = np.empty((R.OH, R.OW, 3), np.uint8)
    clean.compose(clean.feed_from_full(fr), int(tt * 30), o)
    f = det.detect(cv2.resize(o, (540, 960)))
    f = max(f, key=lambda z: z[2] * z[3]) if f else None
    if f is not None:
        res.append((f[0] / 540, f[1] / 960, f[2] / 540 * box))
ok("clean: face found in output frames", len(res) >= 7, len(res))
if res:
    res = np.array(res)
    print("   clean output face x:", np.round(res[:, 0], 3), "y:", np.round(res[:, 1], 3), "w:", np.round(res[:, 2], 3))
    ok("clean: face centred horizontally (|x-0.5|<0.07)", np.abs(res[:, 0] - 0.5).max() < 0.07)

# ---- 4. a smaller face (wide shot): zoom in works without any blur
Ssmall = [(t_, 960. + 200 * np.sin(t_), 500., 110., 120.) for t_ in np.arange(0, 9, 1 / 8.)]
info = {}
xs, ys, cw, ch, ratio, pad = R.plan_camera(Ssmall, nn, 30, W, H, R.CLOSENESS["orta"], allow_pad=False, info=info)
ok("small face: tighter window, no pad", cw < cw0 and not pad, (cw, cw0, pad))
ok("small face: face fraction hits the target", abs(info["face_ratio"] - R.CLOSENESS["orta"]) < 0.02 or cw <= cw0 / 1.6 + 1, info)

print("ALL PASS" if not fails else f"FAILS: {fails}")
sys.exit(1 if fails else 0)
