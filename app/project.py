"""Per-video project data: probe info, cached transcript, clips, caption words."""
import hashlib
import os
import re
import threading
from pathlib import Path

from . import config, localai, media
from .common import clean_path, read_json, write_json

LOCK = threading.RLock()
_TR = {}


def pid_for(path):
    st = os.stat(path)
    raw = f"{os.path.abspath(path)}|{st.st_size}|{int(st.st_mtime)}"
    return hashlib.sha1(raw.encode("utf-8", "replace")).hexdigest()[:12]


def proj_dir(proj):
    return config.DATA / proj["id"]


def save(proj):
    with LOCK:
        write_json(proj_dir(proj) / "project.json", proj)


def open_project(path):
    path = clean_path(path)
    if not path or not os.path.isfile(path):
        raise FileNotFoundError(f"Dosya bulunamadı: {path}")
    pid = pid_for(path)
    d = config.DATA / pid
    d.mkdir(parents=True, exist_ok=True)
    proj = read_json(d / "project.json")
    if not proj or proj.get("path") != path:
        meta = media.probe(path)
        proj = {"id": pid, "path": path, "name": Path(path).stem, "next_id": 1,
                "clips": [], "transcript_sig": None, **meta}
        save(proj)
    return proj


# ------------------------------------------------------------------ transcript
def transcript_sig(settings):
    return "|".join([str(settings.get("whisper_model")), str(settings.get("language")),
                     (settings.get("hints") or "").strip()])


def load_transcript(proj):
    key = (proj["id"], proj.get("transcript_sig"))
    if key in _TR:
        return _TR[key]
    tr = read_json(proj_dir(proj) / "transcript.json")
    if tr:
        _TR[key] = tr
    return tr


def save_transcript(proj, tr, sig):
    write_json(proj_dir(proj) / "transcript.json", tr)
    proj["transcript_sig"] = sig
    _TR[(proj["id"], sig)] = tr
    save(proj)


# ------------------------------------------------------------------ words
def parse_fixes(text):
    fixes = []
    for line in (text or "").splitlines():
        if "=" in line:
            a, b = line.split("=", 1)
            a, b = a.strip(), b.strip()
            if a and b:
                fixes.append((a.lower().split(), b.split()))
    return fixes


def _core(w):
    return re.sub(r"^[\W_]+|[\W_]+$", "", w, flags=re.U).lower()


def retime(words, new_tokens):
    """Give new_tokens the timing of `words` (same count: 1-to-1, otherwise proportional)."""
    if not words or not new_tokens:
        return []
    n1, n2 = len(words), len(new_tokens)
    if n1 == n2:
        return [{"w": t, "s": w["s"], "e": w["e"]} for t, w in zip(new_tokens, words)]
    from .listen import align, core
    same = {core(w["w"]) for w in words} & {core(t) for t in new_tokens}
    if len(same) >= 0.3 * min(n1, n2):                    # mostly the same speech: every known word keeps its own time
        return align(words, new_tokens)

    def pos(x):
        i = min(int(x), n1 - 1)
        return words[i]["s"] + (x - i) * (words[i]["e"] - words[i]["s"])

    out = []
    for j, t in enumerate(new_tokens):
        a, b = j * n1 / n2, (j + 1) * n1 / n2
        out.append({"w": t, "s": round(pos(a), 3), "e": round(pos(b), 3)})
    return out


def apply_fixes(words, fixes):
    if not fixes:
        return words
    out, i = [], 0
    cores = [_core(w["w"]) for w in words]
    while i < len(words):
        hit = None
        for key, repl in fixes:
            k = len(key)
            if i + k <= len(words) and cores[i:i + k] == key:
                hit = (k, repl)
                break
        if hit:
            k, repl = hit
            tail = re.search(r"[\W_]+$", words[i + k - 1]["w"], flags=re.U)
            repl = list(repl)
            if tail:
                repl[-1] = repl[-1] + tail.group(0)
            out.extend(retime(words[i:i + k], repl))
            i += k
        else:
            out.append(words[i])
            i += 1
    return out


def base_words(proj, start, end, settings):
    tr = load_transcript(proj)
    if not tr:
        return []
    ws = [w for seg in tr["segments"] for w in seg["words"]
          if w["e"] > start + 0.02 and w["s"] < end - 0.02]
    dur = end - start
    words = [{"w": w["w"], "s": max(0.0, round(w["s"] - start, 3)),
              "e": min(dur, round(w["e"] - start, 3))} for w in ws]
    words = apply_fixes(words, parse_fixes(settings.get("fixes", "")))
    return localai.fuzzy_names(words, settings.get("hints", ""), retime)


def clip_words(proj, clip, settings):
    words = base_words(proj, float(clip["start"]), float(clip["end"]), settings)
    ov = (clip.get("text_override") or "").strip()
    if ov and words:
        words = retime(words, ov.split())
    return words


def clip_text(proj, clip, settings):
    return " ".join(w["w"] for w in base_words(proj, float(clip["start"]), float(clip["end"]), settings))


# ------------------------------------------------------------------ per-clip overrides
OV_KEYS = {"closeness", "layout", "allow_pad", "zoom", "shift_x", "shift_y", "caption_style",
           "caption_size", "caption_y", "caption_words", "caption_color", "caption_hi_color"}


def effective(settings, clip):
    """Global settings + this clip's own overrides (set by revisions)."""
    s = dict(settings)
    for k, v in (clip.get("ov") or {}).items():
        if k in OV_KEYS and v is not None:
            s[k] = v
    return s
