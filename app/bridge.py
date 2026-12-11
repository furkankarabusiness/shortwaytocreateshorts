"""Free, limitless "Claude bridge": the tool writes a ready-made request (transcript + rules), the user pastes it into
a Claude chat, then pastes Claude's JSON answer back here. No API key, no quota."""
import json
import re

from . import clips as clips_mod, config, project

MARK = "KLIP-ATOLYESI"


def make_prompt(proj, settings):
    tr = project.load_transcript(proj)
    if not tr:
        raise RuntimeError("Önce videoyu “Yazıya dök ve en iyi anları bul” ile bir kere analiz et; sonra buradan Claude'a sorabilirsin.")
    n = int(settings.get("clip_count", 6))
    mn = float(settings.get("min_len", 20))
    mx = float(settings.get("max_len", 60))
    if mn >= mx:
        mn = max(3.0, mx * 0.5)
    base = clips_mod.build_prompt(tr, proj["duration"], n, mn, mx, settings.get("notes", ""))
    hints = (settings.get("hints") or "").strip()
    extra = (
        f"\n\nÖNEMLİ — CEVAP BİÇİMİ ({MARK}):\n"
        "Cevabını SADECE aşağıdaki biçimde tek bir JSON olarak ver. JSON dışında açıklama yazma "
        "(JSON'u kod bloğu içinde verebilirsin):\n"
        '{"clips":[{"start":83.4,"end":131.0,"title":"...","description":"...","hook":"","cover_at":90.2,'
        '"reason":"...","score":8}],'
        '"text_fixes":[{"wrong":"kabar hale","right":"Hale Cabbar"}]}\n'
        "- clips: en fazla " + str(n) + " klip; start/end saniye cinsinden olsun.\n"
        "- Her klip bir cümlenin başında başlasın ve bir cümlenin sonunda bitsin (cümleyi yarıda kesme).\n"
        "- text_fixes: transkriptte yanlış duyulmuş kelimeler / özel isimler varsa doğrusunu yaz; yoksa boş liste bırak."
        + (f"\n- Videoda geçen özel isimler: {hints}." if hints else "")
    )
    return f"[{MARK}]\n" + base + extra


def _loads(t):
    t = t.replace("“", '"').replace("”", '"').replace("’", "'")
    t = re.sub(r",\s*([}\]])", r"\1", t)             # trailing commas
    return json.loads(t)


def extract_json(text):
    """Find the JSON inside whatever the user pasted (code fences, intro sentences, ...)."""
    raw = (text or "").strip()
    if not raw:
        raise ValueError("Yapıştırma kutusu boş. Claude'un cevabını buraya yapıştır.")
    cands = [m.strip() for m in re.findall(r"```(?:json|JSON)?\s*(.*?)```", raw, flags=re.S)]
    i, j = raw.find("{"), raw.rfind("}")
    if i != -1 and j > i:
        cands.append(raw[i:j + 1])
    i, j = raw.find("["), raw.rfind("]")
    if i != -1 and j > i:
        cands.append(raw[i:j + 1])
    for c in cands:
        try:
            return _loads(c)
        except ValueError:
            continue
    raise ValueError("Yapıştırdığın metinde geçerli bir JSON bulamadım. Bu kutuya komut yazılmaz, Claude'un cevabı yapıştırılır (süslü parantezler dahil). Videoları silmek ya da değiştirmek için “Hazır” bölümünü kullan.")


def merge_fixes(old, fixes):
    lines = [l.rstrip() for l in (old or "").splitlines() if l.strip()]
    have = {l.split("=", 1)[0].strip().lower() for l in lines if "=" in l}
    added = 0
    for f in fixes or []:
        if not isinstance(f, dict):
            continue
        a, b = str(f.get("wrong", "")).strip(), str(f.get("right", "")).strip()
        if a and b and "=" not in a + b and a.lower() not in have and a.lower() != b.lower():
            lines.append(f"{a}={b}")
            have.add(a.lower())
            added += 1
    return "\n".join(lines), added


def apply_answer(proj, settings, text):
    """Returns (clips, text_fixes) built from the pasted answer; caller stores them."""
    tr = project.load_transcript(proj)
    if not tr:
        raise RuntimeError("Önce videoyu analiz et.")
    obj = extract_json(text)
    items = obj.get("clips") if isinstance(obj, dict) else obj
    if not isinstance(items, list) or not items:
        raise ValueError("Cevapta “clips” listesi yok. Claude'a isteği tam olarak yapıştırdığından emin ol.")
    fixes = obj.get("text_fixes") if isinstance(obj, dict) else []
    n = int(settings.get("clip_count", 6))
    mn = float(settings.get("min_len", 20))
    mx = float(settings.get("max_len", 60))
    if mn >= mx:
        mn = max(3.0, mx * 0.5)
    found = clips_mod.build_clips(items, clips_mod.flat_words(tr), proj["duration"], mn, mx, max(n, len(items)))
    if not found:
        raise ValueError("Cevaptaki zamanlar bu videoyla uyuşmadı (klip çıkmadı). Aynı videonun isteğini kullandığından emin ol.")
    return found, (fixes if isinstance(fixes, list) else [])
