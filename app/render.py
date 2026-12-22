"""Render one clip: decode -> reframe -> burn captions -> encode (H.264 + AAC), no watermark."""
import os
import subprocess
import tempfile

import cv2
import numpy as np

from . import config, media, reframe
from .captions import CaptionTrack, HookTitle
from .common import Cancelled

OW, OH = config.OUT_W, config.OUT_H


def _tail(path, n=600):
    try:
        with open(path, "rb") as f:
            return f.read()[-n:].decode("utf-8", "replace").strip()
    except OSError:
        return ""


def clip_parts(clip):
    """[(from, to)] in source seconds: normally the clip itself; with a mini trailer, the trailer first. Parts made for
    other start/end times (the clip was edited since) are ignored."""
    start, end = float(clip["start"]), float(clip["end"])
    parts = clip.get("parts")
    if parts and clip.get("parts_for") == [round(start, 2), round(end, 2)]:
        return [(max(start, float(a)), min(end, float(b))) for a, b in parts if min(end, b) - max(start, a) > 0.2], bool(clip.get("loop"))
    return [(start, end)], False


def render_clip(proj, clip, settings, words, out_path, progress, cancel, preview=False):
    """progress(frac 0..1, message). preview=True: small, fast, low-quality file for quick viewing."""
    src = proj["path"]
    fps = int(settings.get("fps", 30))
    if preview:
        fps = min(fps, 30)
    start = float(clip["start"])
    parts, loop = clip_parts(clip)
    counts = [max(1, int(round((b - a) * fps))) for a, b in parts]
    lens = [n / fps for n in counts] if len(parts) > 1 else [float(clip["end"]) - start]
    dur, n = sum(lens), sum(counts)
    plan_n = max(1, int(round((float(clip["end"]) - start) * fps)))

    plan = reframe.get_plan(proj, clip, settings, fps,
                            progress=lambda f, m: progress(f * 0.25, m), cancel=cancel)
    hook = HookTitle(clip.get("hook_title", ""))

    fsz = plan.Wf * plan.Hf * 3

    def decoder(a, length):
        return [media.ff(), "-hide_banner", "-loglevel", "error", "-ss", f"{a:.3f}",
                "-t", f"{length + 0.5:.3f}", "-i", str(src), "-an",
                "-vf", f"fps={fps},{plan.vf()}", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]

    def captions_of(a, b):
        if len(parts) == 1:
            return CaptionTrack(words, settings)
        ra, rb = a - start, b - start
        own = [dict(w, s=max(0.0, w["s"] - ra), e=min(rb - ra, w["e"] - ra)) for w in words if ra <= (w["s"] + w["e"]) / 2 < rb]
        return CaptionTrack(own, settings)

    # even loudness (-14 LUFS, what phones play comfortably), then tiny fades so the cut does not click
    norm = "loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000," if settings.get("loudnorm", True) else ""
    inputs, audio = [], []
    if len(parts) == 1:
        inputs = ["-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", str(src)]
        audio = ["-map", "1:a:0?", "-af",
                 norm + f"afade=t=in:d=0.04,afade=t=out:st={max(0.0, dur - 0.12):.3f}:d=0.12"]
    elif proj.get("has_audio", True):
        graph = []
        for k, ((a, _), length) in enumerate(zip(parts, lens)):
            inputs += ["-ss", f"{a:.3f}", "-t", f"{length:.3f}", "-i", str(src)]
            graph.append(f"[{k + 1}:a:0]asetpts=PTS-STARTPTS,apad=whole_dur={length:.4f},atrim=duration={length:.4f},"
                         f"afade=t=in:d=0.03,afade=t=out:st={max(0.0, length - 0.03):.3f}:d=0.03[p{k}]")
        # a looping clip must not fade away at the end: it runs straight back into its own first sentence
        tail = "anull" if loop else f"afade=t=out:st={max(0.0, dur - 0.12):.3f}:d=0.12"
        graph.append("".join(f"[p{k}]" for k in range(len(parts))) + f"concat=n={len(parts)}:v=0:a=1,{norm}{tail}[a]")
        audio = ["-filter_complex", ";".join(graph), "-map", "[a]"]
    enc_cmd = [media.ff(), "-y", "-hide_banner", "-loglevel", "error",
               "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{OW}x{OH}", "-r", str(fps), "-i", "-",
               *inputs, "-map", "0:v:0", *audio,
               *(["-vf", "scale=540:960:flags=fast_bilinear"] if preview else []),
               "-c:v", "libx264", "-preset", "ultrafast" if preview else str(settings.get("preset", "fast")),
               "-crf", "26" if preview else str(int(settings.get("crf", 16))),
               "-pix_fmt", "yuv420p", "-profile:v", "high", "-r", str(fps),
               "-c:a", "aac", "-b:a", "96k" if preview else "192k",
               "-t", f"{dur:.3f}", "-movflags", "+faststart", str(out_path)]

    os.makedirs(os.path.dirname(str(out_path)), exist_ok=True)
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
            last, done = None, 0
            for part, ((a, b), count, length) in enumerate(zip(parts, counts, lens)):
                caps = captions_of(a, b)
                offset = int(round((a - start) * fps))
                close(dec)
                dec = media.popen(decoder(a, length), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
                for i in range(count):
                    if cancel():
                        raise Cancelled()
                    buf = dec.stdout.read(fsz)
                    if len(buf) == fsz:
                        last = np.frombuffer(buf, np.uint8).reshape(plan.Hf, plan.Wf, 3)
                    elif last is None:
                        raise RuntimeError("Videodan kare okunamadı (seçilen aralık geçersiz olabilir).")
                    plan.compose(last, min(offset + i, plan_n - 1), out)
                    caps.apply(out, i / float(fps))
                    if part == 0:
                        hook.apply(out, i / float(fps))
                    try:
                        enc.stdin.write(out.tobytes())
                    except (BrokenPipeError, OSError):
                        break
                    if done % 15 == 0:
                        progress(0.25 + 0.75 * done / n, "Klip oluşturuluyor...")
                    done += 1
            try:
                enc.stdin.close()
            except OSError:
                pass
            rc = enc.wait()
        if rc != 0:
            raise RuntimeError("Video yazılamadı: " + _tail(logf.name))
        ok = True
        progress(1.0, "Tamamlandı")
        return out_path
    finally:
        close(dec)
        close(enc)
        try:
            os.remove(logf.name)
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
