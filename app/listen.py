"""Hearing a short properly. Three listeners, because one of them is often wrong about Turkish everyday speech:

1. Whisper large-v3 says WHEN each word is spoken (it is the only one with word times),
2. Bitig, a free large-v3 trained only on Turkish (github.com/Coflazo/turkish-sa-asr, Apache-2.0), says WHAT is spoken,
3. Gemini (free, optional) listens to the same seconds with both drafts in hand and settles what they disagree on.

The words of the best text are then laid on Whisper's times. Every step may fail; the one before it is used then."""
import base64
import difflib
import re

import numpy as np

from . import gemini
from .tags import fold

SR = 16000
TURKISH = "turkish-sa-asr/bitig-large-v1.0"
_LOADED = {}


def core(w):
    return re.sub(r"[^0-9a-z]", "", fold(w))


def similar(a, b):
    """0..1: how alike two texts are, ignoring case, accents and punctuation."""
    x, y = [core(w) for w in (a or "").split()], [core(w) for w in (b or "").split()]
    return difflib.SequenceMatcher(None, "".join(x), "".join(y), autojunk=False).ratio() if x and y else 0.0


def align(words, tokens):
    """Give `tokens` the times of `words`: a word both have keeps its own time, the others share the time in between."""
    if not words or not tokens:
        return []
    a, b = [core(w["w"]) for w in words], [core(t) for t in tokens]
    out = []

    def share(new, start, end):
        size = [len(t) + 1 for t in new]
        at, step = start, max(0.0, end - start) / sum(size)
        for t, n in zip(new, size):
            out.append({"w": t, "s": round(at, 3), "e": round(at + n * step, 3)})
            at += n * step

    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == "equal":
            out += [{"w": t, "s": w["s"], "e": w["e"]} for t, w in zip(tokens[j1:j2], words[i1:i2])]
        elif op == "replace":
            if i2 - i1 == j2 - j1:
                out += [{"w": t, "s": w["s"], "e": w["e"]} for t, w in zip(tokens[j1:j2], words[i1:i2])]
            else:
                share(tokens[j1:j2], words[i1]["s"], words[i2 - 1]["e"])
        elif op == "insert":                              # words Whisper missed: in the gap, or squeezed out of the word before
            left = words[i1 - 1]["e"] if i1 else max(0.0, words[0]["s"] - 0.25 * (j2 - j1))
            right = words[i1]["s"] if i1 < len(words) else words[-1]["e"] + 0.25 * (j2 - j1)
            need = 0.12 * (j2 - j1)
            if right - left < need and out:
                last = out[-1]
                cut = min(need - max(0.0, right - left), (last["e"] - last["s"]) / 2)
                last["e"] = round(last["e"] - cut, 3)
                left = last["e"]
            share(tokens[j1:j2], left, max(left, right))
    return out


# ------------------------------------------------------------------ the Turkish model
def _turkish_model():
    if "tr" not in _LOADED:
        import os
        from faster_whisper import WhisperModel
        from faster_whisper.feature_extractor import FeatureExtractor
        from huggingface_hub import snapshot_download
        folder = snapshot_download(TURKISH, allow_patterns=["ct2/*"])
        m = WhisperModel(os.path.join(folder, "ct2"), device="cpu", compute_type="int8", cpu_threads=os.cpu_count() or 4)
        mels = getattr(m.model, "n_mels", 128)
        if m.feature_extractor.mel_filters.shape[0] != mels:      # the folder may come without its audio settings
            m.feature_extractor = FeatureExtractor(feature_size=mels)
        _LOADED["tr"] = m
    return _LOADED["tr"]


def release():
    """The models are several GB: let them go when a set is finished."""
    _LOADED.clear()


def pieces(audio):
    """Speech only, in pieces under 28 s cut in pauses (the Turkish model hears at most 30 s and invents text in silence)."""
    from faster_whisper.vad import VadOptions, get_speech_timestamps
    spans = get_speech_timestamps(audio, VadOptions(min_silence_duration_ms=400, speech_pad_ms=200, max_speech_duration_s=27))
    out = []
    for s in spans:
        if out and s["end"] - out[-1][0] <= 27 * SR and s["start"] - out[-1][1] < 1.0 * SR:
            out[-1][1] = s["end"]
        else:
            out.append([s["start"], s["end"]])
    return [audio[a:b] for a, b in out]


def turkish(audio):
    """What the Turkish model hears, as one text."""
    m = _turkish_model()
    said = []
    for part in pieces(audio):
        segs, _ = m.transcribe(part, language="tr", beam_size=5, without_timestamps=True, condition_on_previous_text=False,
                               vad_filter=False)
        said.append(" ".join((s.text or "").strip() for s in segs))
    return " ".join(" ".join(said).split())


# ------------------------------------------------------------------ Gemini listens
_HEAR = {"type": "OBJECT", "required": ["text"], "properties": {
    "text": {"type": "STRING"}, "about": {"type": "STRING"}}}


def wav_part(audio):
    import io
    import wave
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())
    return {"inline_data": {"mime_type": "audio/wav", "data": base64.b64encode(buf.getvalue()).decode("ascii")}}


def ask_gemini(settings, audio, drafts, video_title=""):
    """-> (text, what it is about) or ("", "")."""
    if not gemini.ai_ready(settings):
        return "", ""
    hints = (settings.get("hints") or "").strip()
    prompt = (
        "Ekteki ses, Türkçe bir günlük vlogdan kısa bir bölüm" + (f" (vlogun adı: {video_title})" if video_title else "") + ".\n"
        "Sesi baştan sona dinle ve SÖYLENENİ kelimesi kelimesine yaz (text). Bu yazı videoda altyazı olacak.\n"
        "- Söylenmeyen kelime ekleme, söyleneni atlama, cümleyi güzelleştirme. Günlük söyleyiş kalsın (ya, yani, abi, bi). "
        "Tekrar edilen kelimeyi bir kez yazabilirsin; 'ıı, eee' gibi sesleri yazma.\n"
        "- Özel isimleri, marka, film, araç, yer ve spor terimlerini doğru yaz. Noktalama ve büyük harf düzgün olsun.\n"
        "- Müzik, efekt ya da konuşmacı adı yazma; yalnızca konuşma. Anlaşılmayan kelimeyi uydurma, atla.\n"
        "- about: bu bölümde ne olduğunu ve ne anlatıldığını 1 düz cümleyle yaz (ses tonu da ipucu: şaka mı, dert mi, heyecan mı).\n"
        + (f"Geçebilecek isimler: {hints}\n" if hints else "")
        + "".join(f"\nTaslak {i + 1} (program yazdı, hatalı olabilir): {d}" for i, d in enumerate(x for x in drafts if x)))
    obj, _ = gemini.ask_json(settings, prompt, _HEAR, timeout=90, parts=[wav_part(audio)])
    clean = lambda t: " ".join(re.sub(r"\[[^\]]*\]|\([^)]*\)", " ", str(t or "")).split())
    return clean((obj or {}).get("text")), clean((obj or {}).get("about"))[:300]


def believable(text, drafts):
    """A listener that made something up looks like none of the others."""
    good = [d for d in drafts if d]
    n = len(text.split())
    if not n:
        return False
    if not good:
        return True
    size = max(len(d.split()) for d in good)
    return max(similar(text, d) for d in good) >= 0.6 and 0.55 * size <= n <= 1.7 * size + 3


def best_text(settings, audio, timed, video_title="", log=lambda m: None):
    """timed: what Whisper heard. -> (text, about, who heard it, all drafts)."""
    drafts = {"whisper": timed}
    who, text, about = "whisper", timed, ""
    if (settings.get("language") or "tr") == "tr" and settings.get("listen_turkish", True):
        try:
            t = turkish(audio)
            drafts["türkçe model"] = t
            if believable(t, [timed]):
                who, text = "türkçe model", t
        except Exception as e:
            log(f"  Türkçe model kullanılamadı ({e.__class__.__name__}: {str(e)[:140]})")
    try:
        t, about = ask_gemini(settings, audio, list(drafts.values()), video_title)
        if t:
            drafts["gemini"] = t
            if believable(t, [drafts["whisper"], drafts.get("türkçe model", "")]):
                who, text = "gemini", t
    except Exception as e:
        log(f"  Gemini sesi dinleyemedi ({e.__class__.__name__}: {str(e)[:120]})")
    return text, about, who, drafts
