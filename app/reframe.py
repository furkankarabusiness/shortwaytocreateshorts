"""Vertical reframing: face tracking + a smooth 'virtual camera', or a blurred-background layout."""
import subprocess
import urllib.request

import cv2
import numpy as np

from . import config, media
from .common import Cancelled

OW, OH = config.OUT_W, config.OUT_H
YUNET_FILE = config.MODEL_DIR / "face_detection_yunet_2023mar.onnx"
YUNET_URL = ("https://github.com/opencv/opencv_zoo/raw/main/models/"
             "face_detection_yunet/face_detection_yunet_2023mar.onnx")


# ----------------------------------------------------------------------------- detection
class FaceDetector:
    def __init__(self):
        self.kind = "yok"
        self.yn = None
        self.cascades = []
        self._init_yunet()
        if self.yn is None:
            self._init_haar()

    # YuNet (better with angles / partial occlusion). Downloaded once; Haar is the fallback.
    def _init_yunet(self):
        try:
            if not hasattr(cv2, "FaceDetectorYN"):
                return
            if not YUNET_FILE.exists() or YUNET_FILE.stat().st_size < 100_000:
                try:
                    req = urllib.request.Request(YUNET_URL, headers={"User-Agent": "KlipAtolyesi"})
                    with urllib.request.urlopen(req, timeout=25) as r:
                        data = r.read()
                    if len(data) > 100_000:
                        tmp = YUNET_FILE.with_suffix(".tmp")
                        tmp.write_bytes(data)
                        tmp.replace(YUNET_FILE)
                except Exception:
                    pass
            if YUNET_FILE.exists() and YUNET_FILE.stat().st_size > 100_000:
                buf = np.frombuffer(YUNET_FILE.read_bytes(), np.uint8)
                self.yn = cv2.FaceDetectorYN.create("onnx", buf, np.empty(0, np.uint8),
                                                    (320, 320), 0.6, 0.3, 500)
                self.kind = "yunet"
        except Exception:
            self.yn = None

    def _load_cascade(self, name):
        path = config.MODEL_DIR / name
        casc = cv2.CascadeClassifier()
        try:
            # read through memory: works with non-ASCII folder names on Windows
            fs = cv2.FileStorage(path.read_text(encoding="utf-8"),
                                 cv2.FILE_STORAGE_READ | cv2.FILE_STORAGE_MEMORY)
            ok = casc.read(fs.getFirstTopLevelNode())
            fs.release()
            if ok and not casc.empty():
                return casc
        except Exception:
            pass
        casc = cv2.CascadeClassifier(str(path))
        return casc if not casc.empty() else None

    def _init_haar(self):
        for name, flip in (("haarcascade_frontalface_alt2.xml", False),
                           ("haarcascade_frontalface_default.xml", False),
                           ("haarcascade_profileface.xml", False),
                           ("haarcascade_profileface.xml", True)):
            c = self._load_cascade(name)
            if c is not None:
                self.cascades.append((c, flip))
        self.kind = "haar" if self.cascades else "yok"

    def detect(self, img):
        """Returns [(cx, cy, w, h, score)] in the pixel space of img."""
        h, w = img.shape[:2]
        out = []
        if self.yn is not None:
            try:
                self.yn.setInputSize((w, h))
                _, faces = self.yn.detect(img)
                if faces is not None:
                    for f in faces:
                        x, y, fw, fh = (float(v) for v in f[:4])
                        if fw > 8 and fh > 8:
                            out.append((x + fw / 2, y + fh / 2, fw, fh, float(f[-1])))
                return out
            except Exception:
                self.yn = None            # YuNet misbehaved: continue with Haar
                self._init_haar()
        gray = cv2.equalizeHist(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY))
        minsz = max(24, int(w * 0.04))
        for casc, flip in self.cascades:
            g = cv2.flip(gray, 1) if flip else gray
            rects = casc.detectMultiScale(g, scaleFactor=1.1, minNeighbors=5, minSize=(minsz, minsz))
            for (x, y, fw, fh) in rects:
                if flip:
                    x = w - (x + fw)
                out.append((x + fw / 2.0, y + fh / 2.0, float(fw), float(fh), 1.0))
            if out:
                break
        return out


_DET = None


def get_detector():
    global _DET
    if _DET is None:
        _DET = FaceDetector()
    return _DET


def _pick(faces, prev):
    if not faces:
        return None
    best, best_s = None, -1.0
    for f in faces:
        s = f[2] * f[3]
        if prev is not None:
            d = np.hypot(f[0] - prev[0], f[1] - prev[1]) / max(prev[2], 1.0)
            if d < 1.5:
                s *= 1.6
        if s > best_s:
            best, best_s = f, s
    return best


def track_faces(src, start, dur, W, H, fps_det=8, progress=None, cancel=None):
    """Sample faces at fps_det. Returns [(t, cx, cy, fw, fh) or (t, None...)] in source pixels."""
    det = get_detector()
    dw = media.even(min(640, W))
    dh = media.even(dw * H / W)
    cmd = [media.ff(), "-hide_banner", "-loglevel", "error", "-ss", f"{start:.3f}", "-t", f"{dur:.3f}",
           "-i", str(src), "-an", "-vf", f"fps={fps_det},scale={dw}:{dh}",
           "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    p = media.popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    fsz = dw * dh * 3
    sx, sy = W / dw, H / dh
    total = max(1, int(dur * fps_det))
    samples, prev, i = [], None, 0
    try:
        while True:
            if cancel and cancel():
                raise Cancelled()
            buf = p.stdout.read(fsz)
            if len(buf) < fsz:
                break
            img = np.frombuffer(buf, np.uint8).reshape(dh, dw, 3)
            f = _pick(det.detect(img), prev)
            t = i / float(fps_det)
            if f is not None:
                prev = f
                samples.append((t, f[0] * sx, f[1] * sy, f[2] * sx, f[3] * sy))
            else:
                samples.append((t, None, None, None, None))
            i += 1
            if progress and i % 8 == 0:
                progress(min(1.0, i / total), "Yüz takibi yapılıyor...")
    finally:
        try:
            p.stdout.close()
        except Exception:
            pass
        p.kill()
        p.wait()
    return samples


# ----------------------------------------------------------------------------- camera planning
# Face width / output width. The numbers describe the *visible* face (YuNet's box is close to it; the
# Haar box is ~1.2x too wide and is scaled down first), so "orta" gives a clear talking-head shot.
CLOSENESS = {"uzak": 0.27, "orta": 0.33, "yakin": 0.41}
MAX_FACE = 0.46          # the face is never wider than this share of the frame (no extreme close-ups)
FACE_Y = 0.40            # face centre, from the top of the 9:16 picture (clear of the platforms' top bar)
HAAR_BOX = 0.85          # Haar boxes overestimate the face; scale them before sizing the window
KEY_TOL = 0.020          # keyframes keep the face within +-2% of the window of the exact centre
KEY_GAP = 0.35           # seconds: minimum distance between two camera keyframes
ZOOM_DEAD = 0.12         # the face may grow/shrink 12% before the camera starts zooming (no constant breathing)
ZOOM_SIGMA = 10.0        # zoom follows a heavily smoothed face size (samples at 8/s -> about 1.2 s)
OVER_X, OVER_Y = 0.12, 0.10   # how far the window may overhang the picture (blur fills it) to keep the face centred


def base_window(W, H):
    """Largest 9:16 window that fits inside the frame."""
    if W / float(H) >= 9.0 / 16.0:
        return H * 9.0 / 16.0, float(H)
    return float(W), W * 16.0 / 9.0


def window_size(W, H, zoom):
    cw0, ch0 = base_window(W, H)
    z = max(1.0, float(zoom))
    return cw0 / z, ch0 / z


def _medfilt(a, k=5):
    if len(a) < k:
        return a
    r = k // 2
    p = np.pad(a, r, mode="edge")
    return np.median(np.lib.stride_tricks.sliding_window_view(p, k), axis=1)


def _gsmooth(a, sigma):
    if sigma < 0.5 or len(a) < 3:
        return a
    r = int(3 * sigma)
    k = np.exp(-0.5 * (np.arange(-r, r + 1) / sigma) ** 2)
    k /= k.sum()
    return np.convolve(np.pad(a, r, mode="edge"), k, mode="valid")


def _pchip(x, y, xi):
    """Monotone cubic Hermite (Fritsch-Carlson): glides that ease in and out, never overshoot."""
    x, y, xi = np.asarray(x, float), np.asarray(y, float), np.asarray(xi, float)
    n = len(x)
    if n == 1:
        return np.full(xi.shape, y[0])
    h, d = np.diff(x), np.diff(y) / np.diff(x)
    m = np.zeros(n)
    if n == 2:
        m[:] = d[0]
    else:
        for k in range(1, n - 1):
            if d[k - 1] * d[k] > 0:
                w1, w2 = 2 * h[k] + h[k - 1], h[k] + 2 * h[k - 1]
                m[k] = (w1 + w2) / (w1 / d[k - 1] + w2 / d[k])
        m[0], m[-1] = d[0] * 0.5, d[-1] * 0.5            # start and end gently
    i = np.clip(np.searchsorted(x, xi, side="right") - 1, 0, n - 2)
    t = np.clip((xi - x[i]) / h[i], 0.0, 1.0)
    t2, t3 = t * t, t * t * t
    return ((2 * t3 - 3 * t2 + 1) * y[i] + (t3 - 2 * t2 + t) * h[i] * m[i]
            + (-2 * t3 + 3 * t2) * y[i + 1] + (t3 - t2) * h[i] * m[i + 1])


def keyframes(t, v, tol, min_gap=KEY_GAP, max_keys=400):
    """Pick camera keyframes the way an editor would: start and end first, then a key wherever the smooth
    path between the keys drifts more than `tol` away from where the face really is. Returns indices."""
    n = len(t)
    keys = [0, n - 1] if n > 1 else [0]
    while len(keys) < max_keys and n > 2:
        err = np.abs(_pchip(t[keys], v[keys], t) - v)
        for k in keys:                                   # no new key too close to an existing one
            err[np.abs(t - t[k]) < min_gap] = 0.0
        j = int(np.argmax(err))
        if err[j] <= tol:
            break
        keys = sorted(keys + [j])
    return keys


def _fill(t_out, ts, vals, valid):
    """Face track -> a value for every output time (gaps are bridged)."""
    return np.interp(t_out, ts[valid], vals[valid])


def _range_v(total, size, over):
    """_range for arrays of window sizes."""
    big = size > total
    return np.where(big, total - size, -over), np.where(big, 0.0, total - size + over)


def plan_camera(samples, n, fps, W, H, face_frac, zoom=1.0, shift_x=0.0, shift_y=0.0,
                allow_pad=True, face_y=FACE_Y, box_scale=1.0, info=None, dynamic=True):
    """Window size follows the face size (so the face is never huge) and a keyframed camera keeps the face
    in the middle of it. The window may leave the picture (blurred fill) when allow_pad is set."""
    cw0, ch0 = base_window(W, H)
    ts = np.array([s[0] for s in samples], dtype=float)
    cx = np.array([np.nan if s[1] is None else s[1] for s in samples], dtype=float)
    cy = np.array([np.nan if s[2] is None else s[2] for s in samples], dtype=float)
    fw = np.array([np.nan if s[3] is None else s[3] for s in samples], dtype=float)
    valid = ~np.isnan(cx)
    ratio = float(valid.mean()) if len(valid) else 0.0
    z = max(1.0, float(zoom))
    portrait_src = W / float(H) < 0.6              # already vertical: never shrink it with bars
    can_pad = bool(allow_pad) and not portrait_src
    if valid.sum() < 3 or ratio < 0.08:
        cw, ch = cw0 / z, ch0 / z
        return (np.full(n, (W - cw) / 2.0), np.full(n, (H - ch) / 2.0), cw, ch, ratio, False)

    face_w = float(np.median(fw[valid])) * float(box_scale)
    cw = face_w / max(0.08, min(float(face_frac), MAX_FACE)) / z
    lo_w = cw0 / 1.6
    hi_w = float(W) if can_pad else cw0                # at most the whole frame width (picture band + blur)
    cw = float(np.clip(cw, lo_w, hi_w))
    if can_pad:                                        # extra zoom may never bring the face closer than MAX_FACE
        cw = max(cw, min(face_w / MAX_FACE, hi_w))
    ch = cw * 16.0 / 9.0
    t_out = np.arange(n) / float(fps)

    # 1) where the face is, 8 times a second: outliers out, noise smoothed
    tv = ts[valid]
    fxs = _gsmooth(_medfilt(cx[valid]), 1.0)
    fys = _gsmooth(_medfilt(cy[valid]), 1.0)
    if dynamic and len(tv) >= 16:
        cws = _adaptive_width(_gsmooth(_medfilt(fw[valid], 7), ZOOM_SIGMA) * float(box_scale), face_w, cw, lo_w, hi_w, can_pad)
        if cws is not None:
            return _plan_dynamic(tv, fxs, fys, cws, t_out, W, H, float(shift_x), float(shift_y), float(face_y), can_pad,
                                 ratio, face_w, info)
    tx_s = fxs - cw / 2.0 + float(shift_x) * cw         # window left edge that puts the face in the middle
    ty_s = fys - float(face_y) * ch + float(shift_y) * ch
    # 2) clamp the target to where the window may be (inside the picture, a little overhang when padding)
    ox, oy = (OVER_X * cw, OVER_Y * ch) if can_pad else (0.0, 0.0)
    xl, xh = _range(W, cw, ox)
    yl, yh = _range(H, ch, oy)
    tx_s, ty_s = np.clip(tx_s, xl, xh), np.clip(ty_s, yl, yh)
    # 3) keyframes + eased glide between them (hold while the face stays near the middle)
    kx = keyframes(tv, tx_s, KEY_TOL * cw)
    ky = keyframes(tv, ty_s, KEY_TOL * ch)
    xs = _pchip(tv[kx], tx_s[kx], t_out)
    ys = _pchip(tv[ky], ty_s[ky], t_out)
    xs, ys = np.clip(xs, xl, xh), np.clip(ys, yl, yh)
    if info is not None:
        info.update(keys_x=len(kx), keys_y=len(ky), face_w=face_w, face_ratio=face_w / cw, can_pad=can_pad)
    pad = bool(cw > W + 1 or ch > H + 1 or xs.min() < -1 or ys.min() < -1
               or (xs + cw).max() > W + 1 or (ys + ch).max() > H + 1)
    return xs, ys, cw, ch, ratio, pad


def _adaptive_width(fws, face_w, cw, lo_w, hi_w, can_pad):
    """Window width per face sample when the person walks towards/away from the camera, else None (fixed window).
    The face stays at the chosen size: the window follows the face size once it drifts beyond a dead band."""
    r = np.log(np.maximum(fws, 1e-6) / max(face_w, 1e-6))
    d = np.sign(r) * np.maximum(0.0, np.abs(r) - ZOOM_DEAD)
    if np.abs(d).max() < 0.04:
        return None
    cws = np.clip(cw * np.exp(d), lo_w, hi_w)
    if can_pad:
        cws = np.maximum(cws, np.minimum(fws / MAX_FACE, hi_w))
    return _gsmooth(cws, ZOOM_SIGMA * 0.6)


def _plan_dynamic(tv, fxs, fys, cws, t_out, W, H, sx, sy, face_y, can_pad, ratio, face_w, info):
    chs = cws * 16.0 / 9.0
    cxt = fxs + sx * cws                                    # window centre that keeps the face in the middle
    cyt = fys + (0.5 - face_y) * chs + sy * chs
    tol = KEY_TOL * float(cws.mean())
    kx, ky = keyframes(tv, cxt, tol), keyframes(tv, cyt, tol * 16.0 / 9.0)
    cxo, cyo = _pchip(tv[kx], cxt[kx], t_out), _pchip(tv[ky], cyt[ky], t_out)
    cw_o = np.interp(t_out, tv, cws)
    ch_o = cw_o * 16.0 / 9.0
    ox, oy = (OVER_X * cw_o, OVER_Y * ch_o) if can_pad else (0.0, 0.0)
    xl, xh = _range_v(W, cw_o, ox)
    yl, yh = _range_v(H, ch_o, oy)
    xs, ys = np.clip(cxo - cw_o / 2.0, xl, xh), np.clip(cyo - ch_o / 2.0, yl, yh)
    if info is not None:
        info.update(keys_x=len(kx), keys_y=len(ky), face_w=face_w, face_ratio=face_w / float(cw_o.min()), can_pad=can_pad,
                    zoom_range=(float(cw_o.min()), float(cw_o.max())))
    pad = bool((cw_o > W + 1).any() or (ch_o > H + 1).any() or xs.min() < -1 or ys.min() < -1
               or (xs + cw_o).max() > W + 1 or (ys + ch_o).max() > H + 1)
    return xs, ys, cw_o, ch_o, ratio, pad


def _range(total, size, over=0.0):
    """Allowed window start positions: inside the frame (plus `over` of overhang), or around it when larger."""
    if size > total:                                  # window bigger than the picture: no overhang needed
        return float(total) - float(size), 0.0
    return -over, float(total) - float(size) + over


# ----------------------------------------------------------------------------- plans
def warp_window(feed, wx, wy, ww, wh, dst):
    sx, sy = OW / ww, OH / wh
    m = np.array([[sx, 0, -wx * sx], [0, sy, -wy * sy]], np.float32)
    return cv2.warpAffine(feed, m, (OW, OH), dst=dst, flags=cv2.INTER_CUBIC,
                          borderMode=cv2.BORDER_REPLICATE)


def blurred_cover(feed, cx, bg_out):
    """Dark blurred 9:16 cover of the feed around horizontal centre cx (feed pixels) -> bg_out."""
    hf, wf = feed.shape[:2]
    if wf / float(hf) >= 9.0 / 16.0:
        cwb = max(2, int(hf * 9.0 / 16.0))
        x0 = int(min(max(0, cx - cwb / 2.0), wf - cwb))
        part = feed[:, x0:x0 + cwb]
    else:
        chb = max(2, int(wf * 16.0 / 9.0))
        y0 = int(max(0, (hf - chb) // 2))
        part = feed[y0:y0 + chb, :]
    small = cv2.resize(part, (54, 96), interpolation=cv2.INTER_AREA)
    small = cv2.GaussianBlur(small, (0, 0), 2.0)
    big = cv2.resize(small, (OW, OH), interpolation=cv2.INTER_CUBIC)
    cv2.convertScaleAbs(big, dst=bg_out, alpha=0.55, beta=0)


class CropPlan:
    kind = "crop"

    def __init__(self, xs, ys, cw, ch, W, H, ratio, det_kind, pad=False, info=None):
        self.xs, self.ys = xs, ys
        self.dyn = np.ndim(cw) > 0                    # window size changes with the face size (smooth zoom)
        self.cw = np.asarray(cw, float) if self.dyn else cw
        self.ch = np.asarray(ch, float) if self.dyn else ch
        cw, ch_min = (float(self.cw.max()), float(self.ch.min())) if self.dyn else (cw, ch)
        self.info = info or {}
        self.n = len(xs)
        self.ratio, self.det_kind, self.pad = ratio, det_kind, pad
        x0 = max(0, int(np.floor(xs.min())))
        y0 = max(0, int(np.floor(ys.min())))
        x1 = min(W, int(np.ceil((xs + self.cw).max())))
        y1 = min(H, int(np.ceil((ys + self.ch).max())))
        x0 -= x0 % 2
        y0 -= y0 % 2
        x1 = min(W, x1 + (x1 % 2))
        y1 = min(H, y1 + (y1 % 2))
        self.X0, self.Y0, self.cwid, self.chei = x0, y0, x1 - x0, y1 - y0
        f = min(1.0, OH / ch_min)
        self.Wf = media.even(self.cwid * f) if f < 1 else self.cwid
        self.Hf = media.even(self.chei * f) if f < 1 else self.chei
        self.fx, self.fy = self.Wf / self.cwid, self.Hf / self.chei
        self._bg = np.empty((OH, OW, 3), np.uint8) if pad else None
        self._fg = np.empty((OH, OW, 3), np.uint8) if pad else None
        self._mask_key, self._mask3 = None, None
        self.note = ""
        if ratio < 0.08:
            self.note = "Yüz bulunamadı; kadraj ortadan alındı."
        else:
            k = max(self.info.get("keys_x", 0), self.info.get("keys_y", 0))
            self.note = ("Yüz sürekli ortada tutuldu" + (", yüz boyutu değişince kadraj yumuşakça yakınlaştı/uzaklaştı" if self.dyn else "") + (f" ({k} kamera anahtar karesi)" if k else "")
                         + ("; boşluklar bulanık dolgu ile dolduruldu." if pad else "."))
            if not pad and not self.info.get("can_pad", True) and self.info.get("face_ratio", 0) > MAX_FACE:
                self.note += (f" Yüz çekimde kameraya çok yakın (kadrajın %{int(self.info['face_ratio'] * 100)}'i); "
                              "bulanıksız modda bundan uzağa gidilemez. İstersen ayarlardan bulanık dolguyu aç.")

    def vf(self):
        s = f"crop={self.cwid}:{self.chei}:{self.X0}:{self.Y0}"
        if self.Wf != self.cwid or self.Hf != self.chei:
            s += f",scale={self.Wf}:{self.Hf}:flags=bicubic"
        return s

    def feed_from_full(self, img):
        c = img[self.Y0:self.Y0 + self.chei, self.X0:self.X0 + self.cwid]
        if self.Wf != self.cwid or self.Hf != self.chei:
            c = cv2.resize(c, (self.Wf, self.Hf), interpolation=cv2.INTER_AREA)
        return np.ascontiguousarray(c)

    def _alpha3(self, rx0, ry0, rx1, ry1):
        key = (rx0, ry0, rx1, ry1)
        if key != self._mask_key:
            m = np.zeros((OH, OW), np.uint8)
            m[max(0, ry0):max(0, ry1), max(0, rx0):max(0, rx1)] = 255
            m = cv2.GaussianBlur(m, (0, 0), 7.0)
            self._mask3 = cv2.merge([m, m, m])
            self._inv3 = cv2.bitwise_not(self._mask3)
            self._mask_key = key
        return self._mask3, self._inv3

    def compose(self, feed, i, out):
        i = min(max(i, 0), self.n - 1)
        wx, wy = (self.xs[i] - self.X0) * self.fx, (self.ys[i] - self.Y0) * self.fy
        ww, wh = (self.cw[i] if self.dyn else self.cw) * self.fx, (self.ch[i] if self.dyn else self.ch) * self.fy
        if not self.pad:
            warp_window(feed, wx, wy, ww, wh, out)
            return
        sx, sy = OW / ww, OH / wh
        m = np.array([[sx, 0, -wx * sx], [0, sy, -wy * sy]], np.float32)
        cv2.warpAffine(feed, m, (OW, OH), dst=self._fg, flags=cv2.INTER_CUBIC,
                       borderMode=cv2.BORDER_REPLICATE)
        # where the real picture lives inside the output (everything else is padding)
        rx0, rx1 = int(round(-wx * sx)), int(round((self.Wf - wx) * sx))
        ry0, ry1 = int(round(-wy * sy)), int(round((self.Hf - wy) * sy))
        rx0, ry0 = max(0, rx0), max(0, ry0)
        rx1, ry1 = min(OW, rx1), min(OH, ry1)
        if rx0 <= 0 and ry0 <= 0 and rx1 >= OW and ry1 >= OH:
            out[:] = self._fg
            return
        wcx = wx + ww / 2.0
        blurred_cover(feed, wcx, self._bg)
        a, inv = self._alpha3(rx0, ry0, rx1, ry1)
        cv2.add(cv2.multiply(self._fg, a, scale=1.0 / 255.0),
                cv2.multiply(self._bg, inv, scale=1.0 / 255.0), dst=out)


class BlurPlan:
    kind = "blur"

    def __init__(self, W, H, n):
        self.n = n
        self.Wf = OW
        self.Hf = media.even(OW * H / W)
        self.note = ""
        self.ratio, self.det_kind = 1.0, "-"

    def vf(self):
        return f"scale={self.Wf}:{self.Hf}:flags=bicubic"

    def feed_from_full(self, img):
        return cv2.resize(img, (self.Wf, self.Hf), interpolation=cv2.INTER_AREA)

    def compose(self, feed, i, out):
        hf = self.Hf
        cw = max(2, int(hf * 9 / 16))
        x0 = max(0, (self.Wf - cw) // 2)
        small = cv2.resize(feed[:, x0:x0 + cw], (54, 96), interpolation=cv2.INTER_AREA)
        small = cv2.GaussianBlur(small, (0, 0), 2.0)
        bg = cv2.resize(small, (OW, OH), interpolation=cv2.INTER_CUBIC)
        cv2.convertScaleAbs(bg, dst=out, alpha=0.55, beta=0)
        y0 = int((OH - hf) * 0.38)   # sits a bit above centre so captions fit below it
        out[y0:y0 + hf, :] = feed


_PLANS = {}
_SAMPLES = {}


def get_samples(proj, clip, progress=None, cancel=None):
    """Face tracking is the slow part: do it once per clip range and reuse it for previews/revisions."""
    W, H = proj["width"], proj["height"]
    key = (proj["id"], round(clip["start"], 2), round(clip["end"], 2))
    if key not in _SAMPLES:
        dur = clip["end"] - clip["start"]
        _SAMPLES[key] = track_faces(proj["path"], clip["start"], dur, W, H, progress=progress, cancel=cancel)
        if len(_SAMPLES) > 30:
            _SAMPLES.pop(next(iter(_SAMPLES)))
    return _SAMPLES[key]


def get_plan(proj, clip, settings, fps, progress=None, cancel=None):
    W, H = proj["width"], proj["height"]
    dur = clip["end"] - clip["start"]
    n = max(1, int(round(dur * fps)))
    layout = settings.get("layout", "crop")
    zoom = float(settings.get("zoom", 1.0))
    face_frac = CLOSENESS.get(settings.get("closeness", "orta"), CLOSENESS["orta"])
    sx, sy = float(settings.get("shift_x", 0.0) or 0.0), float(settings.get("shift_y", 0.0) or 0.0)
    pad_ok = bool(settings.get("allow_pad", False))
    dyn = bool(settings.get("dynamic_zoom", True))
    key = (proj["id"], round(clip["start"], 2), round(clip["end"], 2), fps, round(zoom, 2), layout,
           face_frac, round(sx, 3), round(sy, 3), pad_ok, dyn)
    if key in _PLANS:
        return _PLANS[key]
    if layout == "blur" and W / float(H) > 0.7:
        plan = BlurPlan(W, H, n)
    else:
        samples = get_samples(proj, clip, progress=progress, cancel=cancel)
        kind = get_detector().kind
        info = {}
        xs, ys, cw, ch, ratio, pad = plan_camera(samples, n, fps, W, H, face_frac, zoom, sx, sy, pad_ok,
                                                 box_scale=(HAAR_BOX if kind == "haar" else 1.0), info=info, dynamic=dyn)
        plan = CropPlan(xs, ys, cw, ch, W, H, ratio, kind, pad, info)
    if len(_PLANS) > 60:
        _PLANS.pop(next(iter(_PLANS)))
    _PLANS[key] = plan
    return plan
