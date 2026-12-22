"""YouTube etiketleri.

Kural: rastgele etiket yok. Her etiket (1) senin yazdığın sabit etiket, (2) klibin gerçek konuşmasından/başlığından
çıkan ifade, (3) bu ifadelerle YouTube arama kutusunun kendi önerdiği ve klibin içeriğiyle bağlantılı bir arama,
ya da (4) bunların Türkçe karaktersiz yazımıdır (insanlar "nasil" diye de arar).
İnternet yoksa 2 ve 4 yine çalışır. Sınır: YouTube listenin TAMAMINA 500 karakter der; virgüller sayılır, boşluklu
etiket tırnak içine alınmış sayılır (+2).
"""
import json
import os
import re
import time
from collections import Counter
from urllib.parse import quote
from urllib.request import Request, urlopen

LIMIT = 500            # YouTube: whole list
MAX_TAGS = 15          # more is not better; near-duplicates are stuffing
MAX_VARIANTS = 3       # diacritic-free spellings of the first tags
MAX_TAG = 30           # generated tags stay short (Studio has long treated ~30 as the sane upper bound)
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"

_TR = str.maketrans("çğıöşüâîû", "cgiosuaiu")


def tr_lower(s):
    return (s or "").replace("İ", "i").replace("I", "ı").lower()


def fold(s):
    """Lower-case + no Turkish diacritics (for comparing)."""
    return tr_lower(s).translate(_TR)


def tags_len(tags):
    """How YouTube counts the list: every character + 1 per comma between tags + 2 for a tag with a space (implied quotes)."""
    return sum(len(t) + (2 if " " in t else 0) for t in tags) + max(0, len(tags) - 1)


def clean_tag(t):
    t = re.sub(r"[<>#,\"]", " ", str(t or ""))
    return re.sub(r"\s+", " ", t).strip()


def fill(tags, pool, reserved=""):
    """Top the list up from `pool` until YouTube's 500 characters are (almost) used. Spelling variants count as different."""
    res, out = parse_text(reserved), list(tags or [])
    have = {tr_lower(t) for t in out + res}
    for t in parse_text(pool):
        if tr_lower(t) not in have and tags_len(res + out + [t]) <= LIMIT:
            out.append(t)
            have.add(tr_lower(t))
    return out


def parse_text(text):
    """Text typed/pasted in the tag box (commas or new lines) -> clean, de-duplicated list."""
    out, seen = [], set()
    for part in re.split(r"[,\n;]", text or ""):
        t = clean_tag(part)
        k = tr_lower(t)                                          # "harçlık" and "harclik" are different spellings, both kept
        if t and k not in seen:
            seen.add(k)
            out.append(t)
    return out


# ------------------------------------------------------------------ words
STOP = set("""
bir bu su o ve ile de da ki mi mu ama fakat ancak yani ise ya hem veya yada
ben sen biz siz onlar beni seni bizi sizi onu bunu sunu bana sana ona buna suna bize size onlara bunlar sunlar
benim senin bizim sizin onun bunun sunun bende sende bizde sizde onda bunda
ne neden nasil nicin niye hangi kim kime kimin nerede nereye nereden kac
var yok degil evet hayir tamam hani iste sey seyler falan filan sanki gibi kadar icin
cok daha en az biraz hep hic her herkes hicbir bazi butun tum bile sadece yalnizca zaten artik hala simdi sonra once
bence belki mesela aslinda gercekten tabii tabi ayrica yine gene iken dolayi
olan olarak oldu olur olsun olacak olabilir oluyor oldugu oldugunu vardi yoktu
yaa yaaa ee eee aa aaa hmm hm ayy ay oy of off haha ahaha valla vallahi abi abla kanka lan hocam canim askim
burada surada orada buraya oraya diye dedi dedim diyor diyorum dedik
""".split())

# last word that looks like a conjugated verb makes a poor tag ("... yapiyordum")
_VERB_END = re.compile(r"(yor|yorum|yoruz|yorsun|yorlar|dim|dum|tim|tum|dik|duk|tik|tuk|mis|mus|acak|ecek|acagim|"
                       r"ecegim|mali|meli|abilir|ebilir|arak|erek|inca|ince|unca|unce|masin|mesin|yim|yum)$")
_PUNCT_AFTER = ".,!?;:…)\"”"


def tokens(words):
    """words: list[str] or one string. -> list[(fold, shown, boundary_after)]"""
    raw = words.split() if isinstance(words, str) else [str(w) for w in words]
    out = []
    for r in raw:
        core = re.sub(r"[^0-9A-Za-zÇĞİıÖŞÜçğöşüÂÎÛâîû'’]", "", r)
        core = re.split(r"['’]", core)[0]
        if not core:
            if out:
                out[-1] = (out[-1][0], out[-1][1], True)
            continue
        out.append((fold(core), tr_lower(core), bool(r) and r[-1] in _PUNCT_AFTER))
    return out


def _segments(toks):
    seg = []
    for t in toks:
        seg.append(t)
        if t[2]:
            yield seg
            seg = []
    if seg:
        yield seg


def _ok_token(f):
    return len(f) >= 3 and not f.isdigit() and f not in STOP


def _grams(toks, weight, counts, shown):
    for seg in _segments(toks):
        for n in (1, 2, 3):
            for i in range(len(seg) - n + 1):
                g = seg[i:i + n]
                if not all(_ok_token(t[0]) for t in g):
                    continue
                if _VERB_END.search(g[-1][0]) and len(g[-1][0]) >= 5:
                    continue
                key = " ".join(t[0] for t in g)
                counts[key] += weight
                shown.setdefault(key, " ".join(t[1] for t in g))


def extract(words, title="", hashtags=()):
    """Candidate phrases from what is really said (+ title/hashtags). -> [{tag, key, n, score, in_title}] best first."""
    counts, shown, tcount = Counter(), {}, Counter()
    toks = tokens(words)
    _grams(toks, 1, counts, shown)
    ttoks = tokens(title or "")
    tc, ts = Counter(), {}
    _grams(ttoks, 3, tc, ts)
    for h in hashtags:
        for t in tokens(h):
            if _ok_token(t[0]):
                tc[t[0]] += 3
                ts.setdefault(t[0], t[1])
    for k, v in tc.items():
        counts[k] += v
        tcount[k] = v
        shown[k] = ts.get(k, shown.get(k, k))
    out = []
    for key, c in counts.items():
        n = key.count(" ") + 1
        in_title = key in tcount
        if not in_title and c < 2:
            continue                                            # said once, not in the title: probably not the topic
        if n == 1 and len(key) < 4:
            continue
        score = c * (1.0, 1.7, 2.1)[n - 1]
        first = shown[key].split()[0]
        if len(first) >= 6 and re.search(r"(nin|nın|nun|nün|ın|in|un|ün)$", first):
            score *= 0.6                                        # "annemin ..." is rarely what anyone types
        out.append({"tag": shown[key], "key": key, "n": n, "score": score, "in_title": in_title})
    out.sort(key=lambda d: (-d["score"], -d["n"], d["key"]))
    return out


def stems(text):
    """Short stems of the meaningful words of a tag/phrase (used to tell 'new' from 'the same thing again')."""
    return {f[:5] for f, _, _ in tokens(text or "") if _ok_token(f)}


def content_keys(words, title="", description=""):
    """Short stems of the content words; a suggested search must share one with the clip to be used."""
    keys = set()
    for src in (words, title, description):
        for f, _, _ in tokens(src or ""):
            if _ok_token(f) and len(f) >= 4:
                keys.add(f[:5])
    return keys


# ------------------------------------------------------------------ YouTube search suggestions (free, no key)
def _base_url():
    return os.environ.get("KLIP_SUGGEST_URL") or "https://suggestqueries.google.com/complete/search"


def _http_get(url, timeout=5.0):
    req = Request(url, headers={"User-Agent": UA, "Accept-Language": "tr-TR,tr;q=0.9,en;q=0.5"})
    with urlopen(req, timeout=timeout) as r:
        return r.read()


def _decode(raw):
    if isinstance(raw, str):
        return raw
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1254", "replace")


def parse_suggest(raw):
    """Both shapes the endpoint uses: ["q",["s1","s2"],...] and JSONP window.google.ac.h(["q",[["s1",0],...]])."""
    txt = _decode(raw).strip()
    try:
        data = json.loads(txt)
    except ValueError:
        m = re.search(r"\((\[.*\])\)\s*;?\s*$", txt, re.S)
        if not m:
            raise ValueError("beklenmeyen öneri biçimi")
        data = json.loads(m.group(1))
    items = data[1] if isinstance(data, list) and len(data) > 1 else []
    res = []
    for it in items:
        s = it[0] if isinstance(it, list) and it else it
        if isinstance(s, str) and s.strip():
            res.append(s.strip())
    return res


class Suggester:
    """Asks YouTube's search box what people type. Fails soft: after 2 failures in a row it stops asking."""

    def __init__(self, fetch=None, delay=0.1, max_fail=2, deadline=None):
        self.fetch = fetch or _http_get
        self.delay, self.max_fail, self.deadline = delay, max_fail, deadline
        self.cache, self.fail, self.ok, self.asked = {}, 0, 0, 0

    def online(self):
        return self.fail < self.max_fail and not (self.deadline and time.time() > self.deadline)

    def get(self, q):
        key = fold(q)
        if key in self.cache:
            self.ok += 1                                         # answered earlier: YouTube was reachable
            return self.cache[key]
        if not self.online():
            return []
        self.asked += 1
        url = _base_url() + "?client=firefox&ds=yt&hl=tr&gl=TR&q=" + quote(q)
        try:
            res = parse_suggest(self.fetch(url))
            self.fail, self.ok = 0, self.ok + 1
        except Exception:
            self.fail += 1
            return []
        self.cache[key] = res
        if self.delay:
            time.sleep(self.delay)
        return res


# ------------------------------------------------------------------ build the list
def _near_dup(a, b):
    fa, fb = fold(a), fold(b)
    if fa == fb:
        return True
    return " " not in fa and " " not in fb and min(len(fa), len(fb)) >= 5 and fa[:6] == fb[:6]


def make(words, title="", description="", seeds="", suggester=None, limit=LIMIT, max_tags=MAX_TAGS, general="", reserved=""):
    """general: broad Shorts-discovery tags added to every clip (src "genel"); reserved: the tags YouTube Studio already adds by
    default - they count toward the 500 characters, so room is kept for them, and they are never repeated.
    -> {"tags": [...], "src": {tag: "sabit|klip|arama|yazım"}, "chars": int, "mode": "online|offline|yok", "asked": n, "ok": n}"""
    picked, src = [], {}
    res = parse_text(reserved)

    def add(tag, why, cap=None, short=True, twin=None):
        t = clean_tag(tag)
        if not t or (short and len(t) > MAX_TAG):
            return False
        if len(picked) >= (cap or max_tags) or any(_near_dup(t, p) for p in picked + res if p != twin):
            return False
        if tags_len(res + picked + [t]) > limit:
            return False
        picked.append(t)
        src[t] = why
        return True

    for s in parse_text(seeds):
        add(s, "sabit", cap=max_tags + MAX_VARIANTS, short=False)

    ng = 0
    for g in parse_text(general)[:8]:                         # broad tags for Shorts reach, before the clip's own phrases
        if add(g, "genel", cap=max_tags + 8, short=False):
            ng += 1
    max_tags += ng                                           # general tags do not use up the clip-specific budget

    hashtags = re.findall(r"#(\w+)", description or "")
    cands = extract(words, title, hashtags)
    keys = content_keys(words, title, description)
    for c in cands:
        c["stems"] = stems(c["tag"])

    # 1) which phrases are real searches? ask YouTube about a few DIFFERENT ones (2-word phrases + 1-2 broad words)
    asked_for, queried = {}, []
    if suggester is not None:
        uni = 0
        for c in cands:
            if len(queried) >= 5 or not suggester.online():
                break
            if c["n"] == 3:
                continue
            if c["n"] == 1:
                if uni >= 2 or len(c["key"]) < 5:
                    continue
                uni += 1
            elif any(c["stems"] <= q["stems"] for q in queried if q["n"] == 2):
                continue
            queried.append(c)
            asked_for[c["key"]] = suggester.get(c["tag"])
    for c in cands:
        c["valid"] = any(fold(r).startswith(c["key"]) for r in asked_for.get(c["key"], []))
        c["rank"] = c["score"] + (2.0 if c["valid"] else 0.0)
    ranked = sorted(cands, key=lambda d: (-d["rank"], -d["n"], d["key"]))

    def adds_something(tag, allow_subset=False):
        """A new tag must bring at least one word the list does not have yet (no 'X tarifi', 'Y tarifi', 'Z tarifi')."""
        if allow_subset:
            return True
        have = set()
        for p in picked:
            if src.get(p) not in ("yazım", "genel"):
                have |= stems(p)
        return bool(stems(tag) - have)

    # 2) the clip's own main phrases first (one broad word is allowed even if a longer phrase covers it)
    broad = False
    for c in ranked:
        if len([1 for t in picked if src[t] == "klip"]) >= 3:
            break
        ok_broad = c["n"] == 1 and not broad
        if adds_something(c["tag"], allow_subset=ok_broad) and add(c["tag"], "klip"):
            broad = broad or c["n"] == 1

    # 3) real searches that fit the clip (share a word with it and add a new one), round-robin over the asked phrases
    lists = []
    for c in queried:
        good = []
        for r in asked_for.get(c["key"], []):
            r = tr_lower(re.sub(r"\s+", " ", r)).strip()
            if not (4 <= len(r) <= MAX_TAG) or re.search(r"[^0-9a-zçğıöşüâîû\- ]", r):
                continue
            if not ({fold(t)[:5] for t in r.split() if len(t) >= 4 and fold(t) not in STOP} & keys):
                continue                                         # not about this clip -> not used
            good.append(r)
        if good:
            lists.append(good[:4])
    taken = 0
    for i in range(4):
        for lst in lists:
            if i < len(lst) and taken < 6 and adds_something(lst[i]) and add(lst[i], "arama"):
                taken += 1

    # 4) the rest of the clip's own phrases that still add a new word
    for c in ranked:
        if adds_something(c["tag"]):
            add(c["tag"], "klip")

    # people often type without Turkish characters: add that spelling for the first few tags
    v = 0
    for t in list(picked):
        if v >= MAX_VARIANTS:
            break
        if src.get(t) not in ("sabit", "genel") and len(t.split()) <= 2 and fold(t) != tr_lower(t) and add(fold(t), "yazım", cap=max_tags + MAX_VARIANTS, twin=t):
            v += 1
    sug = suggester
    mode = "yok" if sug is None else ("online" if sug.ok else "offline")
    return {"tags": picked, "src": src, "chars": tags_len(res + picked), "reserved_chars": tags_len(res) if res else 0, "mode": mode,
            "asked": sug.asked if sug else 0, "ok": sug.ok if sug else 0}
