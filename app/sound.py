"""Audio of a finished short, made as a plain WAV first and only then put into the video.

Why not inside ffmpeg's filter graph: loudnorm after concat gives the first 3 seconds broken time stamps (all samples squeezed
into the first 0.6 s, then a hole). Players crackle, then go silent until second 3. With a WAV there are no time stamps to break,
and `problem` listens to the finished file the way a player does before anything is uploaded."""
import json
import re
import subprocess
import wave

import numpy as np

from . import media

SR = 48000
TARGET, PEAK, MAX_GAIN = -14.0, 0.84, 18.0        # LUFS, limiter ceiling (-1.5 dB), never push a quiet clip more than this


def _pcm(args):
    r = media.run([media.ff(), "-hide_banner", "-loglevel", "error", *args, "-ac", "2", "-ar", str(SR), "-f", "s16le", "-"],
                  stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return np.frombuffer(r.stdout[:len(r.stdout) // 4 * 4], np.int16).reshape(-1, 2)


def as_played(path, start=None, length=None):
    """The samples where a player puts them: holes in the time stamps are really silent here."""
    cut = ([] if start is None else ["-ss", f"{start:.3f}"]) + ([] if length is None else ["-t", f"{length:.3f}"])
    return _pcm([*cut, "-i", str(path), "-vn", "-map", "0:a:0", "-af", "aresample=async=1:min_hard_comp=0.02:first_pts=0"])


def _write(path, x):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(x.astype(np.int16).tobytes())


def loudness(wav):
    """Whole-file loudness in LUFS, None when it is silent."""
    r = media.run([media.ff(), "-hide_banner", "-nostats", "-i", str(wav), "-af", "loudnorm=print_format=json", "-f", "null", "-"],
                  stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", r.stderr.decode("utf-8", "replace"))
    try:
        v = float(json.loads(m.group(0))["input_i"])
        return v if v > -60 else None
    except (AttributeError, KeyError, ValueError):
        return None


def build(src, start, dur, out, normalize=True):
    """Seconds start..start+dur of src as a clean WAV of exactly that length. False when there is no sound at all."""
    n = int(round(dur * SR))
    x = as_played(src, start, dur + 0.3)[:n].astype(np.float32)
    if not len(x) or not np.any(x):
        return False
    if len(x) < n:
        x = np.vstack([x, np.zeros((n - len(x), 2), np.float32)])
    _write(out, x)
    lufs = loudness(out) if normalize else None
    if lufs is not None:                             # ONE gain for the whole clip: nothing is pumped up and down
        x *= 10 ** (min(MAX_GAIN, TARGET - lufs) / 20)
        top = PEAK * 32767
        knee = top * 0.7                             # only the peaks above the knee are rounded off (no hard clipping)
        a = np.abs(x)
        over = a > knee
        x[over] = np.sign(x[over]) * (knee + (top - knee) * np.tanh((a[over] - knee) / (top - knee)))
    k = min(n // 4, int(0.015 * SR))
    if k:
        x[:k] *= np.linspace(0, 1, k, dtype=np.float32)[:, None]
    k = min(n // 4, int(0.12 * SR))
    if k:
        x[-k:] *= np.linspace(1, 0, k, dtype=np.float32)[:, None]
    _write(out, x)
    return True


def _levels(x, step=SR // 10):
    m = x.astype(np.float32).mean(axis=1) / 32768.0
    m = m[:len(m) // step * step].reshape(-1, step)
    return 20 * np.log10(np.sqrt((m ** 2).mean(axis=1)) + 1e-5)


def _read(path):
    with wave.open(str(path), "rb") as w:
        return np.frombuffer(w.readframes(w.getnframes()), np.int16).reshape(-1, 2)


def problem(video, wav):
    """Listens to the finished file as a player would and compares it with the WAV it was made from.
    -> "" when it is fine, otherwise what is wrong."""
    want, got = _levels(_read(wav)), _levels(as_played(video))
    if len(got) < len(want) - 3:
        return f"ses erken bitiyor ({len(got) / 10:.1f} / {len(want) / 10:.1f} sn)"
    n = min(len(want), len(got))
    want, got = want[:n], got[:n]
    loud = want > -45
    # a tenth of a second may land one block earlier or later (codec delay)
    pad = np.pad(want, 1, mode="edge")
    near = np.min(np.abs(np.stack([pad[:-2], pad[1:-1], pad[2:]]) - got), axis=0)
    bad = (near > 6) & loud
    head = slice(0, 40)
    if loud[head].any() and bad[head].sum() > max(1, 0.05 * loud[head].sum()):
        return "ilk saniyelerin sesi bozuk"
    if loud.any() and bad.sum() > 0.05 * loud.sum():
        return "ses bozuk"
    return ""


def quiet_head(wav16, start, end, limit=2.0):
    """How many seconds after `start` the talking really begins (speech recognition often puts the first word too early)."""
    try:
        with wave.open(str(wav16), "rb") as w:
            sr = w.getframerate()
            w.setpos(min(w.getnframes(), int(start * sr)))
            x = np.frombuffer(w.readframes(int((end - start) * sr)), np.int16).astype(np.float32)
    except (OSError, wave.Error, EOFError):
        return 0.0
    step = max(1, sr // 25)
    x = x[:len(x) // step * step].reshape(-1, step)
    if not len(x):
        return 0.0
    db = 20 * np.log10(np.sqrt((x ** 2).mean(axis=1)) + 1)
    line = np.percentile(db, 80) - 15
    for i in range(min(len(db) - 1, int(limit * 25))):
        if db[i] > line and db[i + 1] > line:
            return i / 25.0
    return 0.0
