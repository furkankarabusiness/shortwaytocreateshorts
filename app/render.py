"""Render one clip: decode -> reframe -> burn captions -> encode (H.264 + AAC), no watermark."""
import os
import subprocess
import tempfile

import cv2
import numpy as np

from . import config, media, reframe, sound
from .captions import CaptionTrack, HookTitle
from .common import Cancelled

OW, OH = config.OUT_W, config.OUT_H


def _tail(path, n=600):
    try:
        with open(path, "rb") as f:
            return f.read()[-n:].decode("utf-8", "replace").strip()
    except OSError:
        return ""


def render_clip(proj, clip, settings, words, out_path, progress, cancel, preview=False):
    """progress(frac 0..1, message). preview=True: small, fast, low-quality file for quick viewing."""
    src = proj["path"]
    fps = int(settings.get("fps", 30))
    if preview:
        fps = min(fps, 30)
    start = float(clip["start"])
    dur = float(clip["end"]) - start
    n = max(1, int(round(dur * fps)))

    plan = reframe.get_plan(proj, clip, settings, fps,
                            progress=lambda f, m: progress(f * 0.25, m), cancel=cancel)
    hook = HookTitle(clip.get("hook_title", ""))

    fsz = plan.Wf * plan.Hf * 3

    decoder = [media.ff(), "-hide_banner", "-loglevel", "error", "-ss", f"{start:.3f}",
               "-t", f"{dur + 0.5:.3f}", "-i", str(src), "-an",
               "-vf", f"fps={fps},{plan.vf()}", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    caps = CaptionTrack(words, settings)

    # the sound is finished (one even loudness, -14 LUFS) as a file of its own before the video is written
    os.makedirs(os.path.dirname(str(out_path)), exist_ok=True)
    tmpw = tempfile.NamedTemporaryFile(prefix="klip_ses_", suffix=".wav", delete=False)
    tmpw.close()
    try:
        has_sound = bool(proj.get("has_audio", True)) and sound.build(src, start, dur, tmpw.name, settings.get("loudnorm", True))
    except BaseException:
        os.remove(tmpw.name)
        raise
    inputs, audio = (["-i", tmpw.name], ["-map", "1:a:0"]) if has_sound else ([], [])
    enc_cmd = [media.ff(), "-y", "-hide_banner", "-loglevel", "error",
               "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{OW}x{OH}", "-r", str(fps), "-i", "-",
               *inputs, "-map", "0:v:0", *audio,
               *(["-vf", "scale=540:960:flags=fast_bilinear"] if preview else []),
               "-c:v", "libx264", "-preset", "ultrafast" if preview else str(settings.get("preset", "fast")),
               "-crf", "26" if preview else str(int(settings.get("crf", 16))),
               "-pix_fmt", "yuv420p", "-profile:v", "high", "-r", str(fps),
               "-c:a", "aac", "-b:a", "96k" if preview else "192k",
               "-t", f"{dur:.3f}", "-movflags", "+faststart", str(out_path)]

    logf = tempfile.NamedTemporaryFile(prefix="klip_enc_", suffix=".log", delete=False)
    logf.close()
    dec = enc = None
    ok = False

    def close(p):
        if p is not None:
            for stream in (p.stdin, p.stdout):
                try:
                    if stream:
                        stream.close()
                except OSError:
                    pass
            if p.poll() is None:
                p.kill()
            p.wait()

    try:
        with open(logf.name, "wb") as errf:
            enc = media.popen(enc_cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=errf)
            out = np.empty((OH, OW, 3), np.uint8)
            last = None
            dec = media.popen(decoder, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            for i in range(n):
                if cancel():
                    raise Cancelled()
                buf = dec.stdout.read(fsz)
                if len(buf) == fsz:
                    last = np.frombuffer(buf, np.uint8).reshape(plan.Hf, plan.Wf, 3)
                elif last is None:
                    raise RuntimeError("Videodan kare okunamadı (seçilen aralık geçersiz olabilir).")
                plan.compose(last, i, out)
                caps.apply(out, i / float(fps))
                hook.apply(out, i / float(fps))
                try:
                    enc.stdin.write(out.tobytes())
                except (BrokenPipeError, OSError):
                    break
                if i % 15 == 0:
                    progress(0.25 + 0.75 * i / n, "Klip oluşturuluyor...")
            try:
                enc.stdin.close()
            except OSError:
                pass
            rc = enc.wait()
        if rc != 0:
            raise RuntimeError("Video yazılamadı: " + _tail(logf.name))
        if has_sound and not preview:
            wrong = sound.problem(out_path, tmpw.name)
            if wrong:                                    # a short with broken sound is never handed over
                raise RuntimeError("Klibin sesi kontrolden geçmedi: " + wrong)
        ok = True
        progress(1.0, "Tamamlandı")
        return out_path
    finally:
        close(dec)
        close(enc)
        for f in (logf.name, tmpw.name):
            try:
                os.remove(f)
            except OSError:
                pass
        if not ok:
            try:
                os.remove(str(out_path))
            except OSError:
                pass


def preview_jpeg(proj, clip, settings, words, pos, cancel=lambda: False):
    """Single finished-look frame (reframe + caption) at relative position pos (0..1)."""
    fps = int(settings.get("fps", 30))
    dur = float(clip["end"]) - float(clip["start"])
    plan = reframe.get_plan(proj, clip, settings, fps, cancel=cancel)
    caps = CaptionTrack(words, settings)
    t_rel = min(caps.nearest_time(min(max(pos, 0.0), 1.0) * dur), dur)
    img = media.grab_frame(proj["path"], float(clip["start"]) + t_rel)
    feed = plan.feed_from_full(img)
    out = np.empty((OH, OW, 3), np.uint8)
    plan.compose(feed, int(t_rel * fps), out)
    caps.apply(out, t_rel)
    small = cv2.resize(out, (540, 960), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 88])
    if not ok:
        raise RuntimeError("Önizleme oluşturulamadı.")
    return buf.tobytes(), {"note": plan.note, "detector": plan.det_kind, "found": round(plan.ratio, 2)}


def cover_frame(proj):
    """A 1080x1920 background made from one frame of the user's video (9:16 crop around the face)."""
    img = media.grab_frame(proj["path"], max(0.0, proj["duration"] * 0.3))
    h, w = img.shape[:2]
    cx = w / 2.0
    try:
        k = 640.0 / w if w > 640 else 1.0
        small = cv2.resize(img, (int(w * k), int(h * k))) if k != 1.0 else img
        face = reframe._pick(reframe.get_detector().detect(small), None)
        if face is not None:
            cx = face[0] / k
    except Exception:
        pass
    if w / float(h) > 9.0 / 16.0:
        cw = int(h * 9.0 / 16.0)
        x0 = int(min(max(0, cx - cw / 2.0), w - cw))
        img = img[:, x0:x0 + cw]
    else:
        ch = int(w * 16.0 / 9.0)
        y0 = max(0, (h - ch) // 2)
        img = img[y0:y0 + ch, :]
    return cv2.resize(img, (OW, OH), interpolation=cv2.INTER_AREA if img.shape[1] > OW else cv2.INTER_CUBIC)


def style_preview_jpeg(bg, words, settings):
    if bg is None:
        yy = np.linspace(0, 1, OH, dtype=np.float32)[:, None, None]
        bg = np.broadcast_to((np.array([70, 50, 40], np.float32) * (1 - yy) + np.array([30, 25, 20], np.float32) * yy),
                             (OH, OW, 3)).astype(np.uint8).copy()
    out = bg.copy()
    caps = CaptionTrack(words, settings)
    if caps.enabled and len(words) > 1:
        caps.apply(out, caps.nearest_time(words[1]["s"] + 0.05))
    small = cv2.resize(out, (360, 640), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 86])
    if not ok:
        raise RuntimeError("Stil önizlemesi oluşturulamadı.")
    return buf.tobytes()
