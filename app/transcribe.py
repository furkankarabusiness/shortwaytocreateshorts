"""Word-timed transcription with faster-whisper (CPU, int8)."""
import os
import wave

import numpy as np

from .common import Cancelled, mmss

MODEL_LABELS = {"small": "small", "medium": "medium", "large-v3-turbo": "large-v3-turbo", "large-v3": "large-v3"}


def load_wav(path):
    """16 kHz mono 16-bit wav (made by ffmpeg) -> float32 array.
    Passing an array to faster-whisper skips its own PyAV decoder, which breaks on some PyAV versions."""
    with wave.open(str(path), "rb") as w:
        n, ch, width = w.getnframes(), w.getnchannels(), w.getsampwidth()
        raw = w.readframes(n)
    if width != 2:
        raise RuntimeError("Ses dosyası beklenen biçimde değil.")
    a = np.frombuffer(raw, dtype="<i2")
    if ch > 1:
        a = a.reshape(-1, ch).mean(axis=1)
    return (a.astype(np.float32) / 32768.0)


def transcribe(wav, duration, settings, progress, cancel):
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    from faster_whisper import WhisperModel

    name = MODEL_LABELS.get(settings.get("whisper_model"), "small")
    progress("Konuşma modeli hazırlanıyor (ilk seferde indirilir, birkaç dakika sürebilir)...", 0.0)
    try:
        model = WhisperModel(name, device="cpu", compute_type="int8", cpu_threads=os.cpu_count() or 4)
    except Exception as e:
        raise RuntimeError("Konuşma modeli yüklenemedi/indirilemedi. İnternet bağlantınızı kontrol edin "
                           f"ve tekrar deneyin. Ayrıntı: {e.__class__.__name__}: {str(e)[:200]}")
    if cancel():
        raise Cancelled()

    lang = settings.get("language") or "tr"
    kw = dict(
        language=None if lang == "auto" else lang,
        beam_size=5,
        word_timestamps=True,
        vad_filter=True,
        vad_parameters=dict(min_silence_duration_ms=500),
        condition_on_previous_text=False,
        hallucination_silence_threshold=2.0,              # no invented sentences over music and silence
    )
    hints = (settings.get("hints") or "").strip().replace("\n", ", ")
    if hints:
        kw["initial_prompt"] = f"Türkçe vlog konuşması. Geçen isimler ve kelimeler: {hints}."
    progress("Yazıya dökülüyor...", 0.02)
    audio = load_wav(wav)
    segments, info = model.transcribe(audio, **kw)

    out = []
    for seg in segments:
        if cancel():
            raise Cancelled()
        words = []
        for w in (seg.words or []):
            txt = (w.word or "").strip()
            if txt:
                words.append({"w": txt, "s": round(float(w.start), 3), "e": round(float(w.end), 3)})
        if words:
            out.append({"start": round(float(seg.start), 3), "end": round(float(seg.end), 3),
                        "text": (seg.text or "").strip(), "words": words})
        frac = min(0.99, float(seg.end) / max(duration, 1.0))
        progress(f"Yazıya dökülüyor... {mmss(seg.end)} / {mmss(duration)}", frac)
    return {"language": getattr(info, "language", lang), "model": name, "segments": out}
