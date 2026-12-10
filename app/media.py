"""ffmpeg helpers. ffmpeg comes from the imageio-ffmpeg package (no separate install)."""
import os
import re
import shutil
import subprocess

import cv2
import numpy as np

_FF = None
_NOWIN = 0x08000000 if os.name == "nt" else 0


def ff():
    global _FF
    if _FF is None:
        exe = None
        try:
            import imageio_ffmpeg
            exe = imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:
            exe = None
        if not exe or not os.path.exists(exe):
            exe = shutil.which("ffmpeg")
        if not exe:
            raise RuntimeError("ffmpeg bulunamadı. kur.bat dosyasını tekrar çalıştırın.")
        _FF = exe
    return _FF


def popen(args, **kw):
    if os.name == "nt":
        kw.setdefault("creationflags", _NOWIN)
    return subprocess.Popen(args, **kw)


def run(args, **kw):
    if os.name == "nt":
        kw.setdefault("creationflags", _NOWIN)
    return subprocess.run(args, **kw)


def even(x):
    return max(2, int(round(x / 2.0)) * 2)


def grab_frame(path, t, width=None):
    """Decode one frame (BGR ndarray) at time t. Respects rotation metadata."""
    vf = ["-vf", f"scale={int(width)}:-2"] if width else []
    args = [ff(), "-hide_banner", "-loglevel", "error", "-ss", f"{max(t, 0):.3f}",
            "-i", str(path), "-frames:v", "1", *vf, "-f", "image2pipe", "-vcodec", "png", "-"]
    r = run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if not r.stdout:
        raise RuntimeError("Videodan kare okunamadı: " + r.stderr.decode("utf-8", "replace")[-300:])
    img = cv2.imdecode(np.frombuffer(r.stdout, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise RuntimeError("Kare çözülemedi.")
    return img


def probe(path):
    r = run([ff(), "-hide_banner", "-i", str(path)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    txt = r.stderr.decode("utf-8", "replace")
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", txt)
    if not m:
        raise RuntimeError("Video okunamadı (süre bulunamadı). Dosya bozuk ya da desteklenmiyor olabilir.")
    dur = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    vline = next((ln for ln in txt.splitlines() if "Stream" in ln and " Video:" in ln), None)
    if vline is None:
        raise RuntimeError("Dosyada video akışı yok.")
    fps = 30.0
    m = re.search(r"(\d+(?:\.\d+)?)\s*fps", vline)
    if m:
        fps = float(m.group(1))
    img = grab_frame(path, min(1.0, dur / 2.0))
    h, w = img.shape[:2]
    return {"duration": dur, "fps": fps, "width": w, "height": h, "has_audio": " Audio:" in txt}


def extract_audio(src, wav):
    r = run([ff(), "-y", "-hide_banner", "-loglevel", "error", "-i", str(src), "-vn",
             "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(wav)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if r.returncode != 0 or not os.path.exists(wav):
        raise RuntimeError("Ses çıkarılamadı: " + r.stderr.decode("utf-8", "replace")[-300:])
