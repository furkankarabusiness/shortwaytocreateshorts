"""Clip selection: Gemini picks the best moments; a simple heuristic is the fallback."""
import json
import re
import wave

import numpy as np

from .common import mmss
from .gemini import GeminiError, ai_ready, ask_json, explain  # noqa: F401

SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "clips": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "start": {"type": "NUMBER"},
                    "end": {"type": "NUMBER"},
                    "title": {"type": "STRING"},
                    "reason": {"type": "STRING"},
                    "score": {"type": "INTEGER"},
                    "hook": {"type": "STRING"},
                    "description": {"type": "STRING"},
                    "cover_at": {"type": "NUMBER"},
                },
                "required": ["start", "end", "title", "score"],
            },
        }
    },
    "required": ["clips"],
}


def flat_words(transcript):
    return [w for seg in transcript["segments"] for w in seg["words"]]


def build_prompt(transcript, duration, n, min_len, max_len, notes=""):
    lines = []
    for seg in transcript["segments"]:
        lines.append(f"[{seg['start']:.1f}-{seg['end']:.1f}] {seg['text']}")
    return (
        "Sen deneyimli bir YouTube Shorts / TikTok editörüsün. Aşağıda bir vlog videosunun "
        "zaman damgalı transkripti var.\n"
        f"Görev: Bu videodan tek başına izlenebilen ve izleyiciyi tutacak EN İYİ {n} klibi seç.\n\n"
        "Kurallar:\n"
        f"- Her klip {min_len}-{max_len} saniye uzunluğunda olsun; kısa ve tek fikirli olanı tercih et.\n"
        "- SHORTS MANTIĞI: YouTube Shorts'ta her şey 'izlendi mi, kaydırıldı mı' oranına ve klibin sonuna kadar izlenmesine "
        "bağlı. Bu yüzden ilk 1-3 saniye kaydırmayı durdurmalı, asıl vurucu an (espri, itiraf, şaşırtıcı fikir, net bir görüş) "
        "ilk ~10 saniyede gelmeli, konu bitince klip biter (uzatma, tek fikir). En iyi aralık yaklaşık 20-40 saniyedir. "
        "Sonu başa dönünce doğal duran (kapanışı açılışa gönderme yapan) klipleri tercih et. "
        "Konuşmadan çok görüntüye bağlı, sessiz ya da bağlamsız anları seçme.\n"
        "- HIGHLIGHT OLSUN: Her klipte bir OLAY, bir TEPKİ ya da net bir FİKİR olsun ve bir sonuca varsın (başı, gelişmesi, vuruşu). "
        "Sıradan geçiş konuşması, 'şimdi şunu yapacağım' gibi anlatım, kopuk cümleler ve ne anlatıldığı belirsiz yerler seçilmez. "
        "Yeterince iyi an yoksa DAHA AZ klip ver; sayıyı doldurmak için zayıf an ekleme.\n"
        "- İLK 2 SANİYE HOOK: Klibin ilk cümlesi tek başına merak uyandırsın (çelişki, soru, itiraf, komik ya da "
        "şaşırtıcı bir cümle). En güçlü cümle klibin ortasındaysa klibi ORADA başlat; selamlama, 'şey', 'yani', "
        "'neyse' gibi ısınma konuşmalarıyla başlama.\n"
        "- TEK BAŞINA ANLAŞILIR: Klibi hiçbir şey bilmeden izleyen biri neden bahsedildiğini ilk 3 saniyede anlamalı. "
        "'Bunu', 'şunu', 'o' gibi neyin kastedildiği klibin dışında kalan cümlelerle başlama. Bağlam gerekiyorsa "
        "hook alanına 2-5 kelimelik kısa bir giriş yaz.\n"
        "- PAYOFF: Klip bir sonuca/espriye/duygusal ana varsın ve orada bitsin; açıkta kalan cümleyle bitirme.\n"
        "- ÇOK ÖNEMLİ: Klip bir cümlenin BAŞINDA başlasın ve anlamlı bir cümlenin SONUNDA bitsin. "
        "Konuşmacının cümlesi bitmeden klibi asla bitirme; cümleyi yarıda kesme.\n"
        "- Samimi, içten, komik ve en iyi anları öncelikle seç. Konular birbirinden çok uzaklaşmasın; "
        "videodaki ana konuya yakın olanları öne al.\n"
        "- Selamlama/tanıtım girişlerini, reklam-sponsor bölümlerini ve boş sohbeti seçme.\n"
        "- Klipler birbiriyle çakışmasın.\n"
        "- start ve end değerleri, transkriptteki saniyelere göre olsun (örn. 83.4).\n"
        "- title: Türkçe, KISA, NET ve MERAK UYANDIRAN başlık: izleyen 'bu ne olabilir, ne oluyor?' desin "
        "(cevap klipte olsun). 2-7 kelime, en fazla 45 karakter, ünlem ve emoji yok, 'Merhaba/Bugün/Arkadaşlar' ile başlamasın. "
        "Bazen klipte geçen çarpıcı bir cümle olduğu gibi başlık olabilir. Konuyu anlatan bir anahtar kelime geçsin. "
        "Konuşma dilinde yaz; iki vuruşlu olabilir (soru + tepki, durum + sonuç). "
        "Başlıkta konuyu söyleyen SOMUT bir kelime olsun; 'Çok güzel', 'Ne oldu?', 'Değil mi?' gibi boş başlık YASAK. "
        "Örnekler (kanal sahibinin tarzı): 'Nasıl işsiz kaldım?', 'Diyet yapmak çok zor', '3 plaka neden kalkmadı', "
        "'15 dk ATV için bu para mı?'.\n"
        "- description: 1-2 cümlelik rahat, doğal Türkçe açıklama (satış dili yok) + en fazla 3 ilgili hashtag.\n"
        "- hook: klibin ilk cümlesi bağlamsızsa ekranda 2-5 saniye görünecek kısa giriş yazısı; gerek yoksa boş bırak.\n"
        "- cover_at: kapak için en iyi kareyi gösteren, videodaki saniye (yüz net, ifade güçlü, göz açık).\n"
        "- reason: Bu bölümün neden iyi olduğunu anlatan tek Türkçe cümle.\n"
        "- score: 1-10 arası viral potansiyel puanı.\n\n"
        + (f"Videoyu çekenin notları (klip seçerken bunlara uy):\n{notes.strip()[:1500]}\n\n" if (notes or "").strip() else "")
        + f"Video süresi: {duration:.0f} saniye.\n\nTranskript:\n" + "\n".join(lines)
    )


def ask_gemini(settings, prompt):
    """Clip-selection call: returns (list of items, model)."""
    obj, m = ask_json(settings, prompt, SCHEMA, timeout=180)
    items = obj.get("clips") if isinstance(obj, dict) else obj
    if not isinstance(items, list):
        raise GeminiError(0, "Beklenmeyen yanıt biçimi.", "other")
    return items, m


_END_RE = re.compile(r"[.?!…]+[\"'”’)\]]*$")


def _sentence_edges(words):
    """(starts, ends): word indices where a sentence begins / ends (punctuation or a long pause)."""
    ends = set()
    for i, w in enumerate(words):
        gap = (words[i + 1]["s"] - w["e"]) if i + 1 < len(words) else 99.0
        if _END_RE.search(w["w"].strip()) or gap >= 0.9:
            ends.add(i)
    ends.add(len(words) - 1)
    starts = {0} | {i + 1 for i in ends if i + 1 < len(words)}
    return sorted(starts), sorted(ends)


def snap(words, start, end, duration, min_len, max_len):
    """Start at the beginning of a sentence and finish only when a sentence is complete (never mid-sentence)."""
    if not words:
        return None
    starts, ends = _sentence_edges(words)
    ws = np.array([words[i]["s"] for i in starts])
    i0 = starts[int(np.argmin(np.abs(ws - start)))]
    cs = max(0.0, words[i0]["s"] - 0.15)
    if i0 > 0:
        cs = max(cs, min(words[i0 - 1]["e"] + 0.02, words[i0]["s"]))
    cap = cs + max_len + 10.0                          # a whole sentence beats a strict length limit
    cand = [i for i in ends if i >= i0 and words[i]["e"] >= cs + min_len * 0.7 and words[i]["e"] <= cap]
    if not cand:
        cand = [i for i in ends if i >= i0 and words[i]["e"] <= cap]
        if not cand:
            return None
    i1 = min(cand, key=lambda i: abs(words[i]["e"] - end))
    ce = words[i1]["e"] + 0.35
    if i1 + 1 < len(words):
        ce = min(ce, max(words[i1]["e"] + 0.05, words[i1 + 1]["s"] - 0.02))
    ce = min(ce, duration)
    if ce - cs < max(3.0, min_len - 6):
        return None
    return round(cs, 2), round(ce, 2)


def _overlap(a, b):
    inter = max(0.0, min(a[1], b[1]) - max(a[0], b[0]))
    return inter / max(0.1, min(a[1] - a[0], b[1] - b[0]))


def _energy_env(wav, step=0.5):
    try:
        with wave.open(str(wav), "rb") as w:
            sr = w.getframerate()
            chunk = int(sr * step)
            out = []
            while True:
                raw = w.readframes(chunk)
                if not raw:
                    break
                a = np.frombuffer(raw, np.int16).astype(np.float32)
                out.append(float(np.sqrt(np.mean(a * a))) if len(a) else 0.0)
        return np.array(out)
    except Exception:
        return None


HOOKS = ["inanilmaz", "sok", " sir ", "asla", "ilk kez", "kimse", "bilmiyor", "dikkat", "muhtesem", "korkunc", "komik",
         "vay ", "yok artik", "gercek", "itiraf", "hata", "en iyi", "en kotu", "nasil", "neden", "sonunda", "birden",
         "imkansiz", "delirdim", "sasirdim", "mucize", "tehlike", "unutma", "dinle", "pisman", "ders", "tavsiye",
         "gizli", "yalan", "dogru", "paha", "ucuz", "bedava", "sakin", "ciddi", "gulmek", "agla",
         # komik / samimi anlar
         "haha", "ahaha", "saka", "gulduk", "komik", "valla", "yemin", "kanka", "abi ", "ayy", "of ya", "ya da",
         "utandim", "mahcup", "inan ", "itiraf", "cok guzel", "bayildim", "sevdim", "ozledim", "aglad"]
WEAK_OPEN = {"bu", "bunu", "bunun", "su", "sunu", "o", "onu", "yani", "ama", "cunku", "ve", "iste", "sey", "peki",
             "neyse", "tamam", "evet", "sonra", "ondan", "boyle", "ki", "da", "de"}
INTRO = ["merhaba", "selam", "hos geldin", "abone", "begen", "yorum", "kanal", "videomuza", "gorusuruz", "goruselim",
         "izledigin icin", "tesekkur", "sagolun", "bildirim", "iyi seyirler"]


def _count(folded, terms):
    pad = " " + folded + " "
    return sum(1 for t in terms if t in pad)


def _title_from(chunk):
    from .localai import fold
    best, bs = chunk[0]["text"], -1.0
    for x in chunk:
        f = fold(x["text"])
        sc = _count(f, HOOKS) * 2 + (2 if "?" in x["text"] else 0) + (1 if "!" in x["text"] else 0) \
            - 3 * _count(f, INTRO) + min(len(x["text"].split()), 12) / 12.0
        if sc > bs:
            best, bs = x["text"], sc
    t = re.sub(r"\s+", " ", best).strip().rstrip(",;:-– ")
    if len(t) > 60:
        t = t[:60].rsplit(" ", 1)[0].rstrip(",;:-– ") + "…"
    return (("İ" if t[:1] == "i" else t[:1].upper()) + t[1:]) if t else "Klip"


def heuristic(transcript, duration, n, min_len, max_len, wav):
    """Free local clip picker: speech tempo, questions/exclamations, strong words, voice energy; skips greetings."""
    from .localai import fold
    segs = transcript["segments"]
    if not segs:
        return []
    env = _energy_env(wav)
    target = (min_len + max_len) / 2.0
    rows = []
    for i, s in enumerate(segs):
        j = i
        while j < len(segs) - 1 and segs[j]["end"] - s["start"] < target:
            j += 1
        while j > i and segs[j]["end"] - s["start"] > max_len:
            j -= 1
        d = segs[j]["end"] - s["start"]
        if d < min_len * 0.8:
            continue
        chunk = segs[i:j + 1]
        text = " ".join(x["text"] for x in chunk)
        f = fold(text)
        nw = sum(len(x["words"]) for x in chunk)
        q = min(4, text.count("?") + text.count("!")) / 4.0
        hook = min(4, _count(f, HOOKS)) / 4.0
        en = 0.0
        if env is not None:
            e0, e1 = int(s["start"] * 2), int(segs[j]["end"] * 2) + 1
            if e1 > e0 and e0 < len(env):
                seg_env = env[e0:e1]
                en = float(np.mean(seg_env))
        edge = _count(fold(chunk[0]["text"]), INTRO) + _count(fold(chunk[-1]["text"]), INTRO) \
            + (_count(fold(chunk[1]["text"]), INTRO) if len(chunk) > 1 else 0)
        lead = 0.5 if ("?" in chunk[0]["text"] or _count(fold(chunk[0]["text"]), HOOKS)) else 0.0
        early = 0.5 if s["start"] < 8 else 0.0
        first = (fold(chunk[0]["text"]).split() or [""])[0].strip(".,!?…\"'")
        if first in WEAK_OPEN:                      # starts mid-thought: viewer lacks context in the first seconds
            early += 1.5
        rows.append({"s": s["start"], "e": segs[j]["end"], "dens": nw / d, "q": q, "hook": hook, "en": en,
                     "pen": min(1.5, 0.6 * edge) + early, "lead": lead, "chunk": chunk})
    if not rows:
        return []
    md = max(r["dens"] for r in rows) or 1.0
    me = max(r["en"] for r in rows) or 1.0
    for r in rows:
        r["sc"] = r["dens"] / md * 3 + r["q"] * 1.5 + r["hook"] * 3 + r["en"] / me * 2 + r["lead"] - r["pen"]
    lo, hi = min(r["sc"] for r in rows), max(r["sc"] for r in rows)
    picked = []
    for r in sorted(rows, key=lambda r: -r["sc"]):
        if all(_overlap((r["s"], r["e"]), (p["s"], p["e"])) < 0.2 for p in picked):
            picked.append(r)
        if len(picked) >= n:
            break
    out = []
    for r in picked:
        why = []
        if r["q"] > 0:
            why.append("soru/ünlem içeriyor")
        if r["hook"] > 0:
            why.append("dikkat çeken ifadeler var")
        if r["dens"] / md > 0.8:
            why.append("tempolu konuşma")
        if r["en"] / me > 0.8:
            why.append("ses enerjisi yüksek")
        score = 4 + 5 * (r["sc"] - lo) / ((hi - lo) or 1.0)
        out.append({"start": r["s"], "end": r["e"], "title": _title_from(r["chunk"]),
                    "reason": "Ücretsiz yerel seçim: " + (", ".join(why) if why else "konuşma yoğunluğuna göre") + ".",
                    "score": max(1, min(10, int(round(score))))})
    return out


_FILLER = ("şey", "yani", "neyse", "evet", "tamam", "selam", "merhaba", "arkadaşlar", "ee", "eee", "hmm", "işte", "ya", "hani",
           "günaydın", "iyi", "hoş", "bu", "arada")
_HOOKY = ("aslında", "ama", "inanamayacaksın", "itiraf", "sır", "hiç", "asla", "yanlış", "gerçek", "neden", "nasıl", "ilk",
          "bugüne", "kimse", "herkes", "şok", "pişman", "bırak", "başla")


def shorts_adjust(words, start, end):
    """Small, explainable score change from what is known about Shorts: a 20-40 s clip and a strong first sentence do better,
    a clip that opens with filler (greeting, 'şey', 'yani') or runs long does worse. Returns a value between -2 and +1.5."""
    seg = [w for w in words if start - 0.01 <= w["s"] < end]
    if not seg:
        return 0.0
    d, adj = end - start, 0.0
    adj += 0.5 if 20 <= d <= 40 else (-0.5 if d > 50 else 0.0) + (-1.0 if d < 12 else 0.0) - (0.5 if d > 55 else 0.0)
    first = [re.sub(r"[^\wçğıöşü]", "", w["w"].lower()) for w in seg[:3]]
    if first and first[0] in _FILLER:
        adj -= 1.0
    head = " ".join(w["w"] for w in seg[:12]).lower()
    if "?" in head or any(h in head for h in _HOOKY):
        adj += 0.5
    # the payoff should not sit only at the very end: a clip whose first 10 s hold under 15% of its words is slow to start
    early = sum(1 for w in seg if w["s"] < start + 10)
    if d > 25 and early < 0.15 * len(seg):
        adj -= 0.5
    return max(-2.0, min(1.5, adj))


def build_clips(items, words, duration, min_len, max_len, n):
    """Turn raw {start,end,title,...} items into snapped, de-duplicated clips, best Shorts candidates first."""
    clips = []
    for it in sorted(items, key=lambda x: -float(x.get("score", 0) or 0)):
        try:
            a, b = float(it["start"]), float(it["end"])
        except (KeyError, TypeError, ValueError):
            continue
        sn = snap(words, a, b, duration, min_len, max_len)
        if not sn:
            continue
        if any(_overlap(sn, (c["start"], c["end"])) > 0.3 for c in clips):
            continue
        try:
            score = int(float(it.get("score", 5) or 5))
        except (TypeError, ValueError):
            score = 5
        cover = None
        try:
            cv = float(it.get("cover_at"))
            if sn[0] <= cv <= sn[1]:
                cover = round(cv, 2)
        except (TypeError, ValueError):
            pass
        clips.append({
            "start": sn[0], "end": sn[1],
            "title": str(it.get("title") or "Klip")[:80],
            "description": str(it.get("description") or "").strip()[:500],
            "hook": str(it.get("hook") or "").strip()[:80],
            "cover_at": cover,
            "reason": str(it.get("reason") or ""),
            "score": max(1, min(10, score)),
            "_adj": score + shorts_adjust(words, sn[0], sn[1]),
            "include": True, "text_override": None,
        })
        if len(clips) >= n * 2:
            break
    clips.sort(key=lambda c: -c["_adj"])                    # Shorts rules reorder the picks (stable for equal values)
    clips = clips[:n]
    for c in clips:
        c["score"] = max(1, min(10, int(round(c.pop("_adj")))))
    return clips


def choose(transcript, duration, settings, wav, progress):
    """Returns (clips, notice). Works fully offline; Gemini (optional) only improves the pick."""
    n = int(settings.get("clip_count", 6))
    min_len = float(settings.get("min_len", 20))
    max_len = float(settings.get("max_len", 60))
    if min_len >= max_len:
        min_len = max(3.0, max_len * 0.5)
    words = flat_words(transcript)
    notice = ""
    items = None
    if ai_ready(settings):
        try:
            progress("Gemini en iyi anları seçiyor...", 0.9)
            items, _ = ask_gemini(settings, build_prompt(transcript, duration, n, min_len, max_len,
                                                         settings.get("notes", "")))
        except GeminiError as e:
            notice = f"{explain(e)}; klipler ücretsiz yerel yöntemle seçildi."
        except Exception as e:
            notice = f"Gemini kullanılamadı ({str(e)[:80]}); klipler ücretsiz yerel yöntemle seçildi."
    elif (settings.get("gemini_key") or "").strip() and settings.get("use_ai", True):
        notice = "Gemini şu an duraklatıldı (hakkı dolmuş olabilir); klipler ücretsiz yerel yöntemle seçildi."
    else:
        notice = ("Klipler ücretsiz yerel yöntemle seçildi (Gemini gerekmez). Daha akıllı seçim için "
                  "“Claude ile seç” bölümünü kullanabilirsin.")
    if items is None:
        items = heuristic(transcript, duration, n, min_len, max_len, wav)
    clips = build_clips(items, words, duration, min_len, max_len, n)
    if not clips:
        notice = (notice + " " if notice else "") + "Uygun klip bulunamadı. Süre aralığını genişletmeyi deneyin."
    return clips, notice



# =============================================================================== text repair
FIX_SCHEMA = {
    "type": "OBJECT",
    "properties": {"items": {"type": "ARRAY", "items": {"type": "OBJECT", "properties": {
        "id": {"type": "INTEGER"}, "text": {"type": "STRING"}}, "required": ["id", "text"]}}},
    "required": ["items"],
}


def fix_texts(settings, items):
    """items: [{id, text}] -> {id: corrected text}. Only words that were clearly mis-heard are changed."""
    if not items:
        return {}
    hints = (settings.get("hints") or "").strip()
    notes = (settings.get("notes") or "").strip()
    lines = "\n".join(f"[{i['id']}] {i['text']}" for i in items)
    prompt = (
        "Aşağıdaki metinler, bir Türkçe vlog videosunun konuşma tanıma programıyla yazıya dökülmüş "
        "altyazılarıdır. Program bazı kelimeleri yanlış duymuş olabilir (özellikle özel isimler, marka "
        "adları, yabancı kelimeler).\n"
        "Görev: Sadece açıkça yanlış duyulmuş kelimeleri bağlama göre düzelt.\n"
        "KESİN KURALLAR:\n"
        "- Kelime sayısı ve sırası AYNI kalsın; kelime ekleme, silme, birleştirme yapma.\n"
        "- Doğru yazılmış kelimelere dokunma; cümleyi yeniden yazma, süsleme yapma.\n"
        "- Noktalama ve büyük/küçük harfi olduğu gibi koru, sadece düzelttiğin kelimeyi değiştir.\n"
        "- Emin değilsen kelimeyi olduğu gibi bırak.\n"
        + (f"Videoda geçen isimler/kelimeler (doğru yazımları): {hints}\n" if hints else "")
        + (f"Çekenin notları: {notes[:600]}\n" if notes else "")
        + "\nMetinler:\n" + lines
    )
    obj, _ = ask_json(settings, prompt, FIX_SCHEMA)
    out = {}
    for it in (obj.get("items") if isinstance(obj, dict) else []) or []:
        try:
            i, t = int(it["id"]), str(it["text"]).strip()
        except (KeyError, TypeError, ValueError):
            continue
        src = next((x["text"] for x in items if x["id"] == i), None)
        if not src or not t or t == src:
            continue
        a, b = len(src.split()), len(t.split())
        if a == b:                                    # strict: same number of words
            out[i] = t
    return out


# =============================================================================== revise commands
STYLE_NAMES = ["kalin", "kalin_sari", "minimal", "altin", "vurgulu", "kutulu", "sade", "kapali"]
INTERP_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "understood": {"type": "BOOLEAN"},
        "summary": {"type": "STRING"},
        "closeness": {"type": "STRING"},
        "layout": {"type": "STRING"},
        "allow_pad": {"type": "BOOLEAN"},
        "move_x": {"type": "NUMBER"},
        "move_y": {"type": "NUMBER"},
        "start_delta": {"type": "NUMBER"},
        "end_delta": {"type": "NUMBER"},
        "caption_style": {"type": "STRING"},
        "caption_size": {"type": "INTEGER"},
        "caption_y": {"type": "INTEGER"},
        "caption_words": {"type": "INTEGER"},
        "title": {"type": "STRING"},
        "text_fixes": {"type": "ARRAY", "items": {"type": "OBJECT", "properties": {
            "wrong": {"type": "STRING"}, "right": {"type": "STRING"}}, "required": ["wrong", "right"]}},
    },
    "required": ["understood", "summary"],
}

_RULES = (
    "Alanlar (sadece komutun gerektirdiklerini doldur, gerisini boş bırak):\n"
    "- closeness: yüzün kadrajda ne kadar büyük/yakın olacağı. Sadece 'uzak', 'orta' ya da 'yakin'. "
    "('yüz çok yakın' => bir kademe uzak; 'çok uzak, küçük kalmış' => bir kademe yakın.)\n"
    "- layout: 'crop' (yüzü takip eden dikey kadraj) ya da 'blur' (yatay görüntü tam kare + bulanık arka plan).\n"
    "- allow_pad: true ise kadrajın üstünde/altında/yanında boşluk açılıp bulanık dolgu ile doldurulabilir.\n"
    "- move_x: kişiyi kadrajda yatay kaydır. -0.3 ile 0.3 arası; negatif = kişi kadrajda SOLA, pozitif = SAĞA gider. "
    "(mevcut değeri dikkate alıp NİHAİ değeri ver.)\n"
    "- move_y: kişiyi kadrajda dikey kaydır. -0.3 ile 0.3 arası; negatif = YUKARI, pozitif = AŞAĞI gider.\n"
    "- start_delta / end_delta: klibin başlangıcını/bitişini saniye cinsinden kaydır (negatif = daha erken). "
    "Örn. 'iki saniye erken başlasın' => start_delta=-2; 'sonu 3 saniye uzasın' => end_delta=3.\n"
    f"- caption_style: {', '.join(STYLE_NAMES)} değerlerinden biri.\n"
    "- caption_size: altyazı boyutu (40-160, mevcut değere göre ayarla); caption_y: altyazının üstten yüzdesi "
    "(30-90, küçük = yukarı); caption_words: satırdaki kelime sayısı (1-6).\n"
    "- title: yeni klip başlığı (komut isterse).\n"
    "- text_fixes: altyazıdaki yanlış yazılmış kelimeleri düzelt: [{wrong: altyazıda GEÇEN yanlış hali, "
    "right: doğru hali}].\n"
    "- understood=false ise (komut bu araçla yapılamıyorsa ya da anlaşılmıyorsa) summary alanına nedenini Türkçe yaz.\n"
    "summary: yaptığın değişikliği tek kısa Türkçe cümleyle anlat.\n"
)


def interpret_command(settings, command, context, scope="clip"):
    """Turn a free-text Turkish command into structured changes (dict with only the fields to change)."""
    notes = (settings.get("notes") or "").strip()
    head = ("Sen bir video düzenleme aracının komut çözücüsüsün. Kullanıcı, dikey kısa video (Shorts) "
            "klibini nasıl değiştirmek istediğini Türkçe yazdı. Komutu aşağıdaki alanlara çevir.\n\n"
            if scope == "clip" else
            "Sen bir video düzenleme aracının ayar çözücüsüsün. Kullanıcı, tüm videolar için kalıcı notlar yazdı. "
            "Notlardan ŞU ALANLARI çıkar: closeness, layout, allow_pad, caption_style, caption_size, caption_y, "
            "caption_words. Diğer alanları boş bırak.\n\n")
    prompt = (head + _RULES
              + (f"\nKullanıcının genel notları: {notes[:1000]}\n" if notes and scope == "clip" else "")
              + f"\nMevcut durum:\n{context}\n\nKullanıcının komutu:\n{command.strip()[:1500]}")
    obj, _ = ask_json(settings, prompt, INTERP_SCHEMA)
    if not isinstance(obj, dict):
        raise GeminiError(0, "Komut anlaşılamadı.")
    return obj
