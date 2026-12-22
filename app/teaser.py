"""Mini trailer (cold open) and loop ending.

The most striking sentence of a clip is played first, then the clip from its start. When that sentence is the LAST thing
said, the clip stops right before it instead, so the video runs straight back into it when it loops.
Nothing is forced: a clip with no sentence worth it stays as it is.
"""
import re
import wave

import numpy as np

from . import gemini
from .clips import HOOKS

_END = re.compile(r"[.?!…]$")
_SOFT = {"ee", "eee", "ıı", "ııı", "hmm", "şey", "yani", "evet", "tamam", "neyse", "işte", "hani", "selam", "merhaba",
         "arkadaşlar", "peki", "ve", "ama", "çünkü", "sonra"}
_BAD_END = {"ve", "ama", "çünkü", "ki", "da", "de", "bir", "şu", "bu", "yani", "gibi", "için", "ile"}


def _plain(word):
    return re.sub(r"[^\wçğıöşüâîû]", "", word.replace("İ", "i").replace("I", "ı").lower())


def _fold(s):
    return s.replace("İ", "i").replace("I", "i").lower().translate(str.maketrans("ışğüöç", "isguoc"))


def sentences(words):
    out, first = [], 0
    for i, w in enumerate(words):
        gap = words[i + 1]["s"] - w["e"] if i + 1 < len(words) else 99.0
        if _END.search(w["w"].strip()) or gap >= 0.6:
            out.append((first, i))
            first = i + 1
    return out


def candidates(words, dur):
    """Short, whole sentences from the later part of the clip (the start is already at the start)."""
    out = []
    for i0, i1 in sentences(words):
        s, e = words[i0]["s"], words[i1]["e"]
        if s < max(4.0, dur * 0.3) or not 0.6 <= e - s <= 3.2 or not 2 <= i1 - i0 + 1 <= 10:
            continue
        if _plain(words[i0]["w"]) in _SOFT or _plain(words[i1]["w"]) in _BAD_END:
            continue
        a = min(s, max(s - 0.1, words[i0 - 1]["e"] + 0.02 if i0 else 0.0))
        nxt = words[i1 + 1]["s"] - 0.02 if i1 + 1 < len(words) else dur
        out.append({"i0": i0, "i1": i1, "a": a, "b": max(e, min(e + 0.2, nxt, dur)),
                    "text": " ".join(w["w"] for w in words[i0:i1 + 1])})
    return out


def loudness(wav, start, end):
    """-> f(a, b): how loud a..b (seconds inside the clip) is next to the whole clip; None without audio."""
    try:
        with wave.open(str(wav), "rb") as w:
            sr = w.getframerate()
            w.setpos(min(w.getnframes(), int(start * sr)))
            x = np.frombuffer(w.readframes(int((end - start) * sr)), np.int16).astype(np.float32)
    except (OSError, wave.Error, EOFError):
        return None
    step = max(1, sr // 4)
    blocks = [float(np.sqrt(np.mean(x[i:i + step] ** 2))) for i in range(0, max(1, len(x) - step + 1), step)] if len(x) else []
    base = float(np.median(blocks)) if blocks else 0.0
    if base <= 0:
        return None

    def ratio(a, b):
        part = x[int(a * sr):int(b * sr)]
        return float(np.sqrt(np.mean(part ** 2))) / base if len(part) else 1.0
    return ratio


def score(cand, ratio=None):
    text, folded = cand["text"], " " + _fold(cand["text"]) + " "
    n = (2.0 if "?" in text else 0.0) + (1.5 if "!" in text else 0.0)
    n += min(2, sum(1 for h in HOOKS if h in folded))
    if ratio:
        n += max(-1.0, min(2.0, 2.0 * (ratio(cand["a"], cand["b"]) - 1.0)))
    return n


def _ai_pick(settings, words, cands):
    """Index into cands, -1 for "none is worth it"."""
    lines = "\n".join(f"[{k}] {c['text']}" for k, c in enumerate(cands))
    prompt = ("Bir Türkçe günlük vlog Short'unun konuşma metni aşağıda. Videonun EN BAŞINA 'mini fragman' olarak "
              "konabilecek, izleyiciyi merak ettirecek ya da güldürecek TEK cümleyi adaylardan seç. Cümle tek başına "
              "duyulunca da anlamlı olmalı. Hiçbiri yeterince vurucu değilse -1 ver.\n\n"
              f"Metin: {' '.join(w['w'] for w in words)}\n\nAdaylar:\n{lines}")
    schema = {"type": "OBJECT", "properties": {"pick": {"type": "INTEGER"}}, "required": ["pick"]}
    obj, _ = gemini.ask_json(settings, prompt, schema, timeout=45)
    k = int(obj.get("pick", -1))
    return k if 0 <= k < len(cands) else -1


def plan(words, dur, settings, ratio=None):
    """words: the clip's words, times counted from the clip start.
    -> {"parts": [[a, b], ...], "loop": bool} in the same times, or None to leave the clip as it is."""
    cands = candidates(words, dur)
    if not cands:
        return None
    pick = None
    if gemini.ai_ready(settings):
        try:
            k = _ai_pick(settings, words, cands)
            if k < 0:
                return None
            pick = cands[k]
        except Exception:
            pick = None
    if pick is None:
        best = max(cands, key=lambda c: score(c, ratio))
        if score(best, ratio) < 1.5:
            return None
        pick = best
    head = [round(pick["a"], 3), round(pick["b"], 3)]
    # Loop only when nothing but a breath is around the last line: cutting there must not throw footage away
    # (a reaction after the line, or a silent moment before it, is often the point of a vlog).
    if (pick["i1"] == len(words) - 1 and pick["a"] >= 8.0 and dur - pick["b"] <= 1.0
            and pick["a"] - words[pick["i0"] - 1]["e"] <= 1.0):
        body = min(pick["a"], words[pick["i0"] - 1]["e"] + 0.15)
        return {"parts": [head, [0.0, round(body, 3)]], "loop": True}
    return {"parts": [head, [0.0, round(dur, 3)]], "loop": False}
