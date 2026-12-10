"""Revisions: quick buttons and free-text commands change ONE clip's own overrides, then only that clip
is rendered again (face samples, transcript and caption cache are reused)."""
import re

from . import project
from .clips import STYLE_NAMES

CLOSE_ORDER = ["yakin", "orta", "uzak"]            # closest -> farthest
CLOSE_TR = {"uzak": "uzak", "orta": "orta", "yakin": "yakın"}

QUICK = {
    "uzaklastir": "Yüzü uzaklaştır", "yaklastir": "Yüzü yaklaştır",
    "sola": "Kişiyi sola al", "saga": "Kişiyi sağa al", "yukari": "Kişiyi yukarı al", "asagi": "Kişiyi aşağı al",
    "alt_kucult": "Altyazıyı küçült", "alt_buyut": "Altyazıyı büyüt",
    "alt_yukari": "Altyazıyı yukarı al", "alt_asagi": "Altyazıyı aşağı al",
}


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


def _num(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def describe_state(clip, eff, text):
    sx, sy = _num(eff.get("shift_x")), _num(eff.get("shift_y"))
    return (f"Yüz yakınlığı: {eff.get('closeness', 'orta')}; yerleşim: {eff.get('layout', 'crop')}; "
            f"boşluk doldurma: {'açık' if eff.get('allow_pad', False) else 'kapalı'}; "
            f"kişi konumu: yatay {-sx:+.2f}, dikey {-sy:+.2f}\n"
            f"Altyazı: stil {eff.get('caption_style')}, boyut {eff.get('caption_size')}, "
            f"yükseklik %{eff.get('caption_y')}, satırda {eff.get('caption_words')} kelime\n"
            f"Klip: {clip['start']}-{clip['end']} sn. Başlık: {clip.get('title', '')}\n"
            f"Altyazı metni: \"{text}\"")


def apply_quick(clip, eff, action):
    """Deterministic buttons. Returns a Turkish description of what changed, or '' if nothing."""
    ov = clip.setdefault("ov", {})
    cur = eff.get("closeness", "orta")
    if action == "reset":
        if not ov:
            return ""
        clip["ov"] = {}
        return "Bu klibe özel değişiklikler sıfırlandı"
    if action in ("uzaklastir", "yaklastir"):
        i = CLOSE_ORDER.index(cur) if cur in CLOSE_ORDER else 1
        j = _clamp(i + (1 if action == "uzaklastir" else -1), 0, 2)
        if j == i:
            return ""
        ov["closeness"] = CLOSE_ORDER[j]
        extra = ""
        if action == "uzaklastir" and not eff.get("allow_pad", False):
            ov["allow_pad"] = True
            extra = " (daha uzağı için bu klibe bulanık dolgu açıldı)"
        return f"Yüz yakınlığı: {CLOSE_TR[CLOSE_ORDER[j]]}{extra}"
    if action in ("sola", "saga"):
        v = _clamp(_num(eff.get("shift_x")) + (0.08 if action == "sola" else -0.08), -0.35, 0.35)
        ov["shift_x"] = round(v, 3)
        return "Kişi " + ("sola" if action == "sola" else "sağa") + " kaydırıldı"
    if action in ("yukari", "asagi"):
        v = _clamp(_num(eff.get("shift_y")) + (0.06 if action == "yukari" else -0.06), -0.35, 0.35)
        ov["shift_y"] = round(v, 3)
        return "Kişi " + ("yukarı" if action == "yukari" else "aşağı") + " kaydırıldı"
    if action in ("alt_kucult", "alt_buyut"):
        v = int(_clamp(int(_num(eff.get("caption_size"), 76)) + (-8 if action == "alt_kucult" else 8), 40, 160))
        ov["caption_size"] = v
        return f"Altyazı boyutu: {v}"
    if action in ("alt_yukari", "alt_asagi"):
        v = int(_clamp(int(_num(eff.get("caption_y"), 62)) + (-4 if action == "alt_yukari" else 4), 30, 90))
        ov["caption_y"] = v
        return f"Altyazı yüksekliği: %{v}"
    return ""


def _replace_words(text, wrong, right):
    """Case-insensitive whole-word replacement that keeps surrounding punctuation."""
    if not wrong or wrong.lower() == right.lower() and wrong == right:
        return text, 0
    pat = re.compile(r"(?<![\w])" + re.escape(wrong) + r"(?![\w])", re.IGNORECASE | re.UNICODE)
    return pat.subn(lambda m: right, text)


def apply_interp(clip, eff, res, duration, text_fn):
    """Apply Gemini's structured answer to the clip. Returns (list of Turkish change descriptions)."""
    done = []
    if res.get("reset"):
        clip["ov"] = {}
        done.append("Bu klibin değişiklikleri sıfırlandı")
    ov = clip.setdefault("ov", {})
    c = str(res.get("closeness") or "").strip().lower().replace("ı", "i")
    if c in ("uzak", "orta", "yakin") and c != eff.get("closeness"):
        ov["closeness"] = c
        done.append(f"Yüz yakınlığı: {CLOSE_TR[c]}")
        if c == "uzak":
            ov["allow_pad"] = True
    lay = str(res.get("layout") or "").strip().lower()
    if lay in ("crop", "blur") and lay != eff.get("layout"):
        ov["layout"] = lay
        done.append("Yerleşim: " + ("tam kare + bulanık arka plan" if lay == "blur" else "yüzü takip eden kadraj"))
    if isinstance(res.get("allow_pad"), bool) and res["allow_pad"] != eff.get("allow_pad", False):
        ov["allow_pad"] = res["allow_pad"]
        done.append("Boşluk doldurma: " + ("açık" if res["allow_pad"] else "kapalı"))
    if res.get("move_x") is not None:
        v = round(_clamp(-_num(res["move_x"]), -0.35, 0.35), 3)
        if abs(v - _num(eff.get("shift_x"))) > 0.005:
            ov["shift_x"] = v
            done.append("Kişi yatayda kaydırıldı")
    if res.get("move_y") is not None:
        v = round(_clamp(-_num(res["move_y"]), -0.35, 0.35), 3)
        if abs(v - _num(eff.get("shift_y"))) > 0.005:
            ov["shift_y"] = v
            done.append("Kişi dikeyde kaydırıldı")
    st = str(res.get("caption_style") or "").strip()
    if st in STYLE_NAMES and st != eff.get("caption_style"):
        ov["caption_style"] = st
        done.append(f"Altyazı stili: {st}")
    for key, lo, hi, label in (("caption_size", 40, 160, "Altyazı boyutu"), ("caption_y", 30, 90, "Altyazı yüksekliği"),
                               ("caption_words", 1, 6, "Satırdaki kelime sayısı")):
        if res.get(key) is not None:
            v = int(_clamp(int(round(_num(res[key]))), lo, hi))
            if v != int(_num(eff.get(key))):
                ov[key] = v
                done.append(f"{label}: {v}")
    # timing
    a, b = float(clip["start"]), float(clip["end"])
    sd, ed = res.get("start_delta"), res.get("end_delta")
    if sd is not None and abs(_num(sd)) > 0.04:
        a = _clamp(a + _clamp(_num(sd), -20, 20), 0.0, b - 3.0)
        done.append(f"Başlangıç {'erkene' if _num(sd) < 0 else 'geriye'} alındı ({abs(_num(sd)):.1f} sn)")
    if ed is not None and abs(_num(ed)) > 0.04:
        b = _clamp(b + _clamp(_num(ed), -20, 20), a + 3.0, min(duration, a + 180.0))
        done.append(f"Bitiş {'öne' if _num(ed) < 0 else 'sona'} alındı ({abs(_num(ed)):.1f} sn)")
    if (a, b) != (float(clip["start"]), float(clip["end"])):
        clip["start"], clip["end"] = round(a, 2), round(b, 2)
        clip["text_override"] = None                 # the words under a new time range are different
    ti = str(res.get("title") or "").strip()
    if ti and ti != clip.get("title"):
        clip["title"] = ti[:80]
        done.append("Başlık değişti")
    fixes = res.get("text_fixes") or []
    text = text_fn() if (isinstance(fixes, list) and fixes) else ""
    if text:
        new, total = text, 0
        for f in fixes[:12]:
            if not isinstance(f, dict):
                continue
            w, r = str(f.get("wrong") or "").strip()[:80], str(f.get("right") or "").strip()[:80]
            if w and r:
                new, n = _replace_words(new, w, r)
                total += n
        if total and new != text:
            clip["text_override"] = new
            done.append(f"Altyazıda {total} kelime düzeltildi")
    return done
