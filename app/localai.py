"""Free, offline helpers (no API, no limits): a Turkish command parser for revisions and notes, and a fuzzy
name corrector that uses the user's hint list. They take over whenever Gemini is absent or paused."""
import re
from difflib import SequenceMatcher

_TR = str.maketrans({"ı": "i", "ö": "o", "ü": "u", "ş": "s", "ç": "c", "ğ": "g", "â": "a", "î": "i", "û": "u"})
CLOSE = ["yakin", "orta", "uzak"][::-1]            # far -> near
NUMW = {"bir": 1, "iki": 2, "uc": 3, "dort": 4, "bes": 5, "alti": 6, "yedi": 7, "sekiz": 8, "dokuz": 9, "on": 10,
        "yarim": 0.5}
STYLE_WORDS = [(r"\bsari", "kalin_sari"), (r"\bminimal|\bince\b", "minimal"), (r"\baltin", "altin"),
               (r"\bvurgulu", "vurgulu"), (r"\bkutulu", "kutulu"), (r"\bsade\b", "sade"), (r"\bkalin", "kalin")]
EXAMPLES = ("Örnekler: “yüzüm çok yakın, uzaklaştır” · “kişiyi sola al” · “altyazıyı biraz küçült ve yukarı al” · "
            "“başlangıcı 2 saniye erken al” · “sonu 3 saniye uzasın” · “‘kabar hale’ yazısını ‘Hale Cabbar’ yap” · "
            "“altyazı sarı olsun” · “tam kare bulanık arka plan olsun”")


def fold(s):
    """Lower-case + strip Turkish diacritics, keeping the string length (so indices map back to the original)."""
    return (s or "").replace("İ", "i").replace("I", "i").lower().translate(_TR)


def _num(c, default=None):
    m = re.search(r"(\d+(?:[.,]\d+)?)", c)
    if m:
        return float(m.group(1).replace(",", "."))
    for w, v in NUMW.items():
        if re.search(r"\b" + w + r"\b\s*(?:saniye|sn)", c):
            return float(v)
    return default


def _mult(c):
    if re.search(r"\b(cok|iyice|epey|fazla|daha fazla)\b", c):
        return 2.0
    if re.search(r"\b(biraz|azicik|hafif|az)\b", c):
        return 0.6
    return 1.0


# ---------------------------------------------------------------------------------- command parser
_QUOTE = "[“\"'‘`«]"
_UNQ = "[”\"'’`»]"
_FIX_PATTERNS = [
    # “kabar hale” yazısını “Hale Cabbar” yap
    re.compile(_QUOTE + r"([^”\"'’`»]{2,60})" + _UNQ + r"\s*(?:yazısını|yazisini|yazısı|yazisi|kelimesini|ifadesini|ismini|diye geçeni|ni|yi|yı|i|ı)?\s*"
               + _QUOTE + r"([^”\"'’`»]{2,60})" + _UNQ + r"\s*(?:ile|olarak|diye)?\s*(?:yap|değiştir|degistir|düzelt|duzelt|olsun|çevir|cevir|yaz)?", re.I),
    # kabar hale yerine Hale Cabbar yaz
    re.compile(r"([^,.;!?\n]{2,60}?)\s+yerine\s+([^,.;!?\n]{2,60}?)\s*(?:yaz|koy|kullan|olsun|yap)\b", re.I),
]


def _extract_fixes(text):
    fixes, rest = [], text
    for pat in _FIX_PATTERNS:
        for m in list(pat.finditer(rest)):
            a, b = m.group(1).strip(" ,.“”\"'"), m.group(2).strip(" ,.“”\"'")
            if a and b and a.lower() != b.lower():
                # "X yerine Y yaz": X is wrong, Y is right
                fixes.append({"wrong": a, "right": b})
        rest = pat.sub(" ", rest)
    return fixes, rest


def _split_clauses(orig):
    f = re.sub(r"(\d),(\d)", r"\1.\2", fold(orig))            # 1,5 -> 1.5 (same length)
    cuts, last = [], 0
    for m in re.finditer(r"(?<!\d)\.|\.(?!\d)|[;!?\n]|,|\bve\b|\bsonra\b|\bayrica\b|\bbir de\b|\bama\b|\bhem de\b", f):
        cuts.append((last, m.start()))
        last = m.end()
    cuts.append((last, len(f)))
    return [(f[a:b].strip(), orig[a:b].strip()) for a, b in cuts if f[a:b].strip()]


def _timing(c, out):
    """start/end changes. Returns True when something was understood."""
    ok = False
    pieces = re.split(r"(?=\b(?:baslangic|basi|basini|basindan|baslat|sonu|sonunu|sonundan|bitis|bitir)\w*)", c)
    for p in pieces:
        p = p.strip()
        if not p:
            continue
        is_start = bool(re.search(r"\b(baslangic|basi|basini|basindan|baslat|basla)\w*", p))
        is_end = bool(re.search(r"\b(sonu|sonunu|sonundan|bitis|bitir|biti)\w*", p))
        n = _num(p)
        if not (is_start or is_end):
            if n is not None and re.search(r"\b(uzat|kisalt|uzasin|kisalsin)\w*", p):
                is_end = True
            else:
                continue
        if n is None:
            n = 2.0 if re.search(r"\b(erken|once|geri|gec|kes|kirp|uzat|kisalt|uzasin|kisalsin|al|at)\b", p) else None
        if n is None:
            continue
        if is_start:
            later = re.search(r"\b(gec|sonra|ileri|kes|kirp|kisalt|at|sil|kisa|kisalsin)\w*", p)
            earlier = re.search(r"\b(erken|once|geri|geriye|one|uzat|uzasin)\w*", p)
            if later and not earlier:
                out["start_delta"] = out.get("start_delta", 0.0) + n
                ok = True
            elif earlier:
                out["start_delta"] = out.get("start_delta", 0.0) - n
                ok = True
        if is_end and not (is_start and not re.search(r"\b(sonu|sonunu|bitis)\w*", p)):
            longer = re.search(r"\b(uzat|uzasin|uzun|sonra|gec|ileri|devam|fazla|ekle)\w*", p)
            shorter = re.search(r"\b(kisalt|kisalsin|kes|kirp|erken|once|az|kisa|at|sil)\w*", p)
            if shorter and not longer:
                out["end_delta"] = out.get("end_delta", 0.0) - n
                ok = True
            elif longer:
                out["end_delta"] = out.get("end_delta", 0.0) + n
                ok = True
    return ok


def _caption(c, eff, out, scope):
    ok = False
    m = _mult(c)
    if re.search(r"\b(kapat|kaldir|gizle|sil)\w*", c) or re.search(r"alt\s?yazi\w*\s+(yok|olmasin|istemiyorum)", c):
        out["caption_style"] = "kapali"
        return True
    for pat, name in STYLE_WORDS:
        if re.search(pat, c):
            out["caption_style"] = name
            ok = True
            break
    cur_s = int(eff.get("caption_size", 76) or 76)
    if re.search(r"\b(buyut|buyuk|iri|artir|kalinlastir)\w*", c):
        out["caption_size"] = cur_s + int(8 * m)
        ok = True
    elif re.search(r"\b(kucult|kucuk|azalt|ufak|ufalt|kisalt)\w*", c):
        out["caption_size"] = cur_s - int(8 * m)
        ok = True
    cur_y = int(eff.get("caption_y", 62) or 62)
    if re.search(r"\b(yukari|ust)\w*", c):
        out["caption_y"] = cur_y - int(4 * m)
        ok = True
    elif re.search(r"\b(asagi|alta|alt kisim)\w*", c):
        out["caption_y"] = cur_y + int(4 * m)
        ok = True
    mw = re.search(r"\b(\d|bir|iki|uc|dort|bes|tek)\s*kelime", c)
    if mw:
        w = mw.group(1)
        out["caption_words"] = 1 if w == "tek" else (int(w) if w.isdigit() else NUMW.get(w, 3))
        ok = True
    return ok


def _face(c, eff, out, scope):
    ok = False
    m = _mult(c)
    neg = bool(re.search(r"\b(olmasin|olmamali|istemiyorum|degil)\b|olmasini", c))
    exc = bool(re.search(r"\b(cok|fazla|asiri|iyice)\b", c))
    subj = bool(re.search(r"\b(yuz|yuzum|yuzumu|yuzu|kafa|kisi|kisiyi|beni|ben|kamera|kadraj|goruntu|video|kendim)\w*", c))
    verb_far = re.search(r"uzaklas|geri\w* cek|geri git", c) or (subj and re.search(r"\b(kucult|ufalt)\w*", c))
    verb_near = re.search(r"yaklas|yakinlas", c) or (subj and re.search(r"\b(buyut|buyult)\w*", c))
    adj_near = re.search(r"\byakin(dan)?\b", c)
    adj_far = re.search(r"\buzak(tan)?\b", c)
    direction, steps, soft = None, 1, False
    if verb_far and not verb_near:
        direction, steps = "far", (2 if exc else 1)
    elif verb_near and not verb_far:
        direction, steps = "near", (2 if exc else 1)
    elif adj_near and not adj_far:
        direction = "far" if (neg or exc) else "near"
        soft = neg                                   # "çok yakın olmasın" = just not too close
    elif adj_far and not adj_near:
        direction = "near" if (neg or exc) else "far"
        soft = neg                                   # "çok uzak olmasın" = just not too far
    if direction:
        cur = eff.get("closeness", "orta")
        order = ["uzak", "orta", "yakin"]
        i = order.index(cur) if cur in order else 1
        if scope == "settings":
            new = "orta" if soft else ("uzak" if direction == "far" else "yakin")
            out.setdefault("_votes", []).append(new)
        else:
            new = order[max(0, min(2, i + (steps if direction == "near" else -steps)))]
        out["closeness"] = new
        if direction == "far" and scope != "settings":      # notes like "çok yakın olmasın" must NOT switch the blur on
            out["allow_pad"] = True
        ok = True
    # where the person sits in the frame
    if scope != "settings":
        move = {"x": 0.0, "y": 0.0}
        found = False
        if re.search(r"\bortala\w*|\bortada\s+(tut|kal|dur)\w*|\bortaya\s+al\w*|\bsurekli\s+ortada", c):
            out["move_x"], out["move_y"] = 0.0, 0.0
            return True
        if re.search(r"\bsola\b|\bsol\b", c):
            move["x"] -= 0.08 * m; found = True
        if re.search(r"\bsaga\b|\bsag\b", c):
            move["x"] += 0.08 * m; found = True
        if re.search(r"\byukari\w*|\bust\w*\b", c):
            move["y"] -= 0.06 * m; found = True
        if re.search(r"\basagi\w*|\balta\b", c):
            move["y"] += 0.06 * m; found = True
        if found:
            cx = -float(eff.get("shift_x", 0.0) or 0.0)
            cy = -float(eff.get("shift_y", 0.0) or 0.0)
            if move["x"]:
                out["move_x"] = max(-0.35, min(0.35, cx + move["x"]))
            if move["y"]:
                out["move_y"] = max(-0.35, min(0.35, cy + move["y"]))
            ok = True
    # layout / padding
    if re.search(r"\b(tam kare|bulanik arka|bulanik zemin|bulanik)\b", c) and not re.search(r"\b(olmasin|istemiyorum)\b", c):
        out["layout"] = "blur"
        ok = True
    elif re.search(r"\byuzu takip|\btakip et|\bkirp|\bdikey kadraj", c):
        out["layout"] = "crop"
        ok = True
    if re.search(r"\b(bosluk|dolgu|bulaniklik|bulanik)\w*", c) and re.search(r"\b(olmasin|istemiyorum|kapat|kaldir)\w*", c):
        out["allow_pad"] = False
        ok = True
    return ok


_FILLER = {"lutfen", "tamam", "simdi", "bunu", "bunlari", "ayrica", "bir", "de", "da", "ki", "yap", "yapar", "misin", "mi", "olur", "olsun",
           "tesekkurler", "sagol", "ya", "ama", "hem", "sonra", "su", "bu", "o", "da", "ve", "cok", "biraz", "daha", "klibi", "klip", "videoyu", "video", "genel", "olarak"}


def parse_command(text, eff, scope="clip"):
    """Understand a Turkish revision command without any API.
    Returns a dict shaped like Gemini's answer plus: understood (bool), unmatched (list of parts not understood)."""
    out = {}
    text = (text or "").strip()
    fixes, rest = _extract_fixes(text)
    if fixes and scope == "clip":
        out["text_fixes"] = fixes
    mt = re.search(r"ba[sş]l[ıi][gğ][ıi]?\w*\s*" + _QUOTE + r"(.+?)" + _UNQ, rest, re.I)
    if mt and scope == "clip":
        out["title"] = mt.group(1).strip()
        rest = rest.replace(mt.group(0), " ")
    matched, unmatched = bool(fixes or out.get("title")), []
    if re.search(r"\bsifirla\w*|\b(ilk|eski|ham)\s+hal\w*", fold(rest)) and scope == "clip":
        out["reset"] = True
        matched = True
        rest = ""
    last_cap = False
    for f, orig in _split_clauses(rest):
        got = False
        cap = bool(re.search(r"alt\s?yazi|\byazi\w*|\bkelime\b", f))
        face_subj = bool(re.search(r"\b(yuz|kafa|kisi|beni|ben|kamera|kadraj|goruntu|video|kendim)\w*", f))
        if not cap and last_cap and not face_subj and re.search(r"\b(yukari|asagi|ust|buyut|kucult|sari|kalin|minimal|altin)\w*", f):
            cap = True                                   # "altyazıyı küçült ve yukarı al": second part is still the caption
        last_cap = cap
        if cap:
            got = _caption(f, eff, out, scope) or got
        else:
            got = _face(f, eff, out, scope) or got
        if scope == "clip":
            got = _timing(f, out) or got
        if got:
            matched = True
        elif len([w for w in f.split() if w not in _FILLER]) >= 2:
            unmatched.append(orig)
    if "caption_size" in out:
        out["caption_size"] = max(40, min(160, out["caption_size"]))
    if "caption_y" in out:
        out["caption_y"] = max(30, min(90, out["caption_y"]))
    votes = out.pop("_votes", [])
    if len(set(votes)) > 1:                              # "uzak olsun ama çok da uzak olmasın" -> in between
        out["closeness"] = "orta"
    out["understood"] = matched
    out["unmatched"] = [] if scope == "settings" else unmatched   # notes are free text: not every line is a setting
    names = {"closeness": "yüz yakınlığı", "layout": "yerleşim", "allow_pad": "boşluk doldurma",
             "caption_style": "altyazı stili", "caption_size": "altyazı boyutu", "caption_y": "altyazı yüksekliği",
             "caption_words": "satırdaki kelime sayısı"}
    out["summary"] = ", ".join(n for k, n in names.items() if k in out) if scope == "settings" else ""
    return out


# ---------------------------------------------------------------------------------- hint-based name fixing
def _phon(s):
    s = re.sub(r"[^a-z0-9]", "", fold(s).replace("k", "c").replace("q", "c").replace("w", "v").replace("x", "ks"))
    return re.sub(r"(.)\1+", r"\1", s)


def _core(w):
    return re.sub(r"^[\W_]+|[\W_]+$", "", w, flags=re.U)


def fuzzy_names(words, hints, retime):
    """Replace words that sound like one of the user's name hints (e.g. 'kabar hale' -> 'Hale Cabbar')."""
    hs = [h.strip() for h in re.split(r"[,\n;]", hints or "") if len(h.strip()) >= 4]
    if not hs or not words:
        return words
    cores = [_core(w["w"]).split("'")[0] for w in words]
    ph = [_phon(c) for c in cores]
    used = [False] * len(words)
    repl = {}                                   # start index -> (length, new tokens)
    for h in hs:
        toks = h.split()
        k = len(toks)
        hp = [_phon(t) for t in toks]
        if min(len(x) for x in hp) < 3 or len("".join(hp)) < 5:
            continue
        hj = "".join(hp)
        for m in sorted({k, max(1, k - 1), k + 1}):
            for i in range(0, len(words) - m + 1):
                if any(used[i:i + m]):
                    continue
                cand = ph[i:i + m]
                if not all(cand):
                    continue
                if m == k:
                    if [c.lower() for c in cores[i:i + m]] == [t.lower() for t in toks]:
                        continue                # already right
                    sims, left = [], list(range(k))
                    for c in cand:
                        best = max(left, key=lambda j: SequenceMatcher(None, c, hp[j]).ratio())
                        sims.append(SequenceMatcher(None, c, hp[best]).ratio())
                        left.remove(best)
                    thr = 0.84 if min(len(x) for x in hp) < 7 else 0.76
                    good = min(sims) >= thr and sum(sims) / k >= (0.9 if k > 1 else thr)
                else:
                    good = SequenceMatcher(None, "".join(cand), hj).ratio() >= 0.88 and m != k
                if not good:
                    continue
                new = list(toks)
                tail = words[i + m - 1]["w"]
                suf = re.search(r"'[\w]+", tail)
                end_punct = re.search(r"[\W_]+$", tail)
                if suf:
                    new[-1] += suf.group(0)
                if end_punct:
                    new[-1] += end_punct.group(0)
                repl[i] = (m, new)
                for j in range(i, i + m):
                    used[j] = True
    if not repl:
        return words
    out, i = [], 0
    while i < len(words):
        if i in repl:
            m, new = repl[i]
            out.extend(retime(words[i:i + m], new))
            i += m
        else:
            out.append(words[i])
            i += 1
    return out
