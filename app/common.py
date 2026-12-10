import json
import os
import re
import tempfile


class Cancelled(Exception):
    """Raised inside a job when the user pressed cancel."""


def mmss(sec):
    sec = max(0, int(sec))
    h, r = divmod(sec, 3600)
    m, s = divmod(r, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def tr_upper(s):
    """Turkish-aware upper-casing (i -> İ, ı -> I)."""
    return s.replace("i", "İ").replace("ı", "I").upper()


def safe_name(s, maxlen=60):
    """Keep letters of any language, digits, space and . _ - only."""
    out = "".join(c if (c.isalnum() or c in " ._-") else " " for c in str(s))
    out = " ".join(out.split()).strip(" .")
    return out[:maxlen].strip() or "klip"


def clean_path(p):
    p = str(p or "").strip().strip('"').strip("'").strip()
    return os.path.normpath(os.path.expandvars(p)) if p else ""


def read_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json(path, obj):
    path = str(path)
    d = os.path.dirname(path) or "."
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def hex_to_rgb(h, default=(255, 255, 255)):
    h = str(h or "").strip().lstrip("#")
    if re.fullmatch(r"[0-9a-fA-F]{6}", h):
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    return default
