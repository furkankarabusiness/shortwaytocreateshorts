"""Başlık ve açıklama önerisi (YouTube Shorts). Yapay zekâ gerekmez: klibin kendi başlığı/açıklaması/konuşması + etiketlerden kurulur.

Kurallar (YouTube yardım + Shorts SEO kaynakları): anahtar kelime başlığın başında ve açıklamanın ilk satırında (ilk ~125 karakter),
2-5 hashtag ve #Shorts. Başlık kısa tutulur (en çok 70). Hiçbir şey uydurulmaz: yalnız klipte söylenenler kullanılır.
"""
import re

from .tags import fold, tr_lower

TITLE_MAX = 70
LINE1_MAX = 125
HASH_MAX = 4          # besides #Shorts


def _clean(s):
    s = re.sub(r"#\w+", " ", str(s or ""))
    s = re.sub(r"\s+", " ", s).strip().strip("\"'“”‘’")
    return s


def _cap(s):
    return (s[:1].replace("i", "İ").replace("ı", "I").upper() + s[1:]) if s else s


def _cut(s, n):
    s = s.strip()
    if len(s) <= n:
        return s
    cut = s[:n].rsplit(" ", 1)[0].rstrip(" ,;:-–—")
    return cut or s[:n]


def _title(s):
    s = _cut(_clean(s), TITLE_MAX).rstrip(".,;:-–— ")
    return _cap(s)


def _sentences(text):
    parts = re.split(r"(?<=[.!?…])\s+", _clean(text))
    return [p.strip() for p in parts if len(p.strip()) > 2]


def _keyword(tags, src=None):
    """First real phrase (not a spelling variant): the thing the clip is about."""
    for t in tags or []:
        if (src or {}).get(t) in ("yazım", "sabit", "genel") or fold(t) in ("klip", "shorts", "short"):
            continue
        if len(t) >= 4:
            return t
    return ""


def _covers(text, kw):
    """True when the text already talks about the keyword (compares word stems, so 'demleme' covers 'demlemek')."""
    f = fold(text)
    return all(w[:5] in f for w in fold(kw).split() if len(w) > 2)


def _hashtag(t):
    h = re.sub(r"[^\w]", "", tr_lower(t).replace(" ", ""))
    return "#" + h if 3 <= len(h) <= 24 else ""


def make(clip_title="", description="", hook="", text="", tags=None, src=None):
    """-> {"titles": [...], "title": str, "desc": str}"""
    kw = _keyword(tags, src)
    base = _title(clip_title) or _title(hook)
    titles, seen = [], set()

    def add(t):
        t = _title(t)
        if t and fold(t) not in seen:
            seen.add(fold(t)); titles.append(t)

    add(base)
    add(hook)
    if kw and base and fold(kw) not in fold(base):
        add(f"{_cap(kw)}: {base}")
    if not titles:
        first = _sentences(text)[:1]
        if first:
            add(first[0])
    # description: keyword inside the first line, 2-5 hashtags at the end
    sents = _sentences(description) or _sentences(text)
    line1 = _cut(sents[0], LINE1_MAX) if sents else ""
    if line1 and kw and not _covers(line1, kw):
        line1 = _cut(f"{_cap(kw)}: {line1[:1].lower() + line1[1:] if not line1[:2].isupper() else line1}", LINE1_MAX)
    rest = " ".join(sents[1:3])
    body = "\n\n".join(x for x in (line1, _cut(rest, 300)) if x)
    tagsl, seenh = ["#Shorts"], ["#shorts"]
    for t in (tags or []):
        if len(tagsl) > HASH_MAX - 1:
            break
        if (src or {}).get(t) not in (None, "klip") or fold(t) in ("klip", "shorts", "short") or len(t.split()) > 2:
            continue                                   # hashtags: only phrases from the clip itself, short ones
        h = _hashtag(t)
        if h and not any(fold(h) in fold(x) or fold(x) in fold(h) for x in seenh):
            seenh.append(h); tagsl.append(h)
    desc = (body + "\n\n" if body else "") + " ".join(tagsl) if (body or titles) else ""
    return {"titles": titles[:3], "title": titles[0] if titles else "", "desc": desc}
