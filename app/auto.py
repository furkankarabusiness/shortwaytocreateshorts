"""Automatic mode: every Sunday make a set of shorts from the user's own channel (each from a DIFFERENT video), render them,
add title/description/tags and upload them to YouTube as PRIVATE drafts. Only if the user switches planning on, the weekly
set is planned on the free publishing slots (07:00 and 17:00), so YouTube publishes it at those times.

Started by the Windows task the app sets up itself (it wakes daily; only the unfinished weekly set is worked on), or by the
buttons in the app.

  python -m app.auto            scheduled run (does nothing before the first scheduled Sunday)
  python -m app.auto --deneme   only shows what it WOULD pick (no download, no upload)
  python -m app.auto --durum    shows this week's uploads
"""
import datetime as dt
import os
import random
import re
import subprocess
import sys
import threading
import time
import traceback
import uuid
import wave
from collections import Counter

from . import brain, clips as clips_mod, config, fast, gemini, listen, media, project, sound, stats, tags as tags_mod, transcribe, winsys, youtube_api
from .common import Cancelled, read_json, tr_upper, write_json


class Skip(Exception):
    """This video gives no usable short: it is marked done and another one is tried."""


def _dir():
    d = config.DATA / "auto"
    d.mkdir(parents=True, exist_ok=True)
    return d


def log(msg):
    line = f"{dt.datetime.now():%Y-%m-%d %H:%M:%S} {msg}"
    try:
        print(line, flush=True)
    except Exception:
        pass
    try:
        p = _dir() / "log.txt"
        if p.exists() and p.stat().st_size > 1_000_000:
            p.write_text("", encoding="utf-8")
        with open(p, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


# ------------------------------------------------------------------ state
def load_state():
    st = read_json(_dir() / "state.json", None)
    if not isinstance(st, dict):
        st = {}
    st.setdefault("done", {})        # source video id -> {"title", "date"}
    st.setdefault("used", {})        # source video id -> [[start, end], ...] ranges already turned into shorts
    st.setdefault("uploads", [])     # [{date, yt_id, title, source_id, source_title, file, kind, period}]
    st.setdefault("pending", [])     # rendered but not uploaded yet (YouTube limit, sign-in, internet)
    st.setdefault("review", [])      # rendered, waiting for the user's yes or no (not on YouTube yet)
    st.setdefault("rejected", [])    # [{title, file, kind, period}] said no to (files stay on the computer)
    st.setdefault("ctx", {})         # the channel's usual description and tags, for when YouTube cannot be asked
    st.setdefault("learn", {})       # titles and tags the user corrected on YouTube (brain.learn)
    st.setdefault("start", "")       # first Sunday of the schedule
    return _apply_decisions(st)


# The yes/no and title edits from the approval screen live in their own file: a job that is running for an hour
# saves its own copy of the state many times and must never wipe what the user clicked in the meantime.
_DECIDE = threading.Lock()


def _decisions():
    d = read_json(_dir() / "decisions.json", None)
    return d if isinstance(d, dict) else {}


def _apply_decisions(st):
    d = _decisions()
    for item in list(st["review"]):
        x = d.get(item.get("rid")) or {}
        if x.get("title"):
            item["title"] = x["title"]
        if x.get("status") == "elendi":
            st["review"].remove(item)
            st["rejected"] = (st["rejected"] + [{k: item.get(k, "") for k in ("title", "file", "kind", "period")}])[-200:]
        elif x.get("status"):
            item["status"] = x["status"]
    return st


def save_state(st):
    write_json(_dir() / "state.json", st)


def period_start(d):
    """The Sunday that opens d's week: the set made on Sunday is for the week after it."""
    return d - dt.timedelta(days=(d.weekday() + 1) % 7)


def next_sunday(d):
    return d + dt.timedelta(days=(6 - d.weekday()) % 7)


def made_in_period(st, today):
    """Shorts of this week's SCHEDULED set (uploaded or rendered and waiting); manual runs do not count."""
    key = period_start(today).isoformat()
    every = st["uploads"] + st["pending"] + st.get("review", []) + st.get("rejected", [])
    return sum(1 for u in every if u.get("kind") == "haftalik" and u.get("period") == key)


def quota(st, settings, today):
    """How many the scheduled run still has to make."""
    start = st.get("start")
    if start and today.isoformat() < start:
        return 0
    return max(0, int(settings.get("auto_batch", 14)) - made_in_period(st, today))


# ------------------------------------------------------------------ channel
def _plain(t):
    return " ".join(_fold(t).replace("\u2019", "'").replace("\u2018", "'").split())


def excluded(video, text):
    """One entry per line (or ;): a video id, a youtube link, or a part of the title. Case/diacritic tolerant."""
    title = _plain(video.get("title") or "")
    for raw in re.split(r"[\n;]", text or ""):
        e = raw.strip()
        if not e:
            continue
        m = re.search(r"(?:v=|youtu\.be/|shorts/|video/)([\w-]{11})", e)
        if m and m.group(1) == video["id"]:
            return True
        if e == video["id"]:
            return True
        if not m and len(e) >= 3 and _plain(e) in title:
            return True
    return False


def list_videos(channel, min_sec, limit=300):
    """[{id,title,duration,url}] of the channel's long videos (the /videos tab), without downloading anything."""
    try:
        import yt_dlp
    except ImportError:
        raise RuntimeError("YouTube bileşeni kurulu değil. kur.bat dosyasına yeniden çift tıkla.")
    from . import ytdl
    url = (channel or "").strip()
    if not url:
        raise RuntimeError("Kanal bağlantısı boş. Araçta Ayarlar > Otomatik mod bölümüne kanal linkini yaz.")
    if not re.search(r"/(videos|streams|shorts)/?$", url):
        url = url.rstrip("/") + "/videos"
    # Turkish metadata: without this YouTube hands out machine-translated English titles, and exclusions by title miss them
    opts = {"quiet": True, "extract_flat": True, "playlistend": limit, "skip_download": True, "socket_timeout": 30,
            "extractor_args": {"youtube": {"lang": ["tr"]}}}
    js = ytdl._js_runtimes()
    if js:
        opts["js_runtimes"] = js
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
    out, seen = [], set()

    def walk(x):
        for e in (x or {}).get("entries") or []:
            if not e:
                continue
            if e.get("entries"):
                walk(e)
                continue
            vid = e.get("id")
            if not vid or vid in seen or len(vid) != 11:
                continue
            seen.add(vid)
            if e.get("live_status") in ("is_live", "is_upcoming"):
                continue
            d = e.get("duration")
            if d is not None and d < min_sec:
                continue
            out.append({"id": vid, "title": e.get("title") or "", "duration": d,
                        "url": e.get("url") if str(e.get("url", "")).startswith("http") else f"https://www.youtube.com/watch?v={vid}"})
    walk(info)
    return out


def fetch(url, settings, progress=None, cancel=None):
    from . import ytdl
    return ytdl.download(url, progress or (lambda m, f: None), cancel or (lambda: False), settings)


def pick_videos(videos, st, settings, need, rng=None, log_fn=log):
    """The newest vlogs first (the channel lists them newest first). The three newest may give two shorts each while they still
    have fresh moments; after them come the least used ones, newer before older. A video used in the last `auto_gap_days`
    days waits at the very end."""
    ok = [v for v in videos if not excluded(v, settings.get("auto_exclude", ""))]
    gap = int(settings.get("auto_gap_days", 14))
    today = dt.date.today()

    def rested(v):
        d = (st["done"].get(v["id"]) or {}).get("date")
        return not d or (today - dt.date.fromisoformat(d)).days >= gap

    def times(v):
        return len(st["used"].get(v["id"]) or [])

    new = [v for v in ok[:3] if times(v) < 4 and (times(v) == 0 or rested(v))]
    rest = [v for v in ok if v not in new]
    calm = sorted((v for v in rest if rested(v)), key=times)          # stable: newer stays before older
    tired = sorted((v for v in rest if not rested(v)), key=times)
    if len(new) * 2 + len(calm) < need and ok:
        log_fn(f"Son {gap} günde kullanılmamış az video var; gerisi en az kullanılanlardan tamamlanıyor.")
    return new + new + calm + tired, len(videos) - len(ok)


# ------------------------------------------------------------------ one short
def _overlaps(c, ranges):
    for a, b in ranges:
        inter = max(0.0, min(c["end"], b) - max(c["start"], a))
        if inter / max(0.1, min(c["end"] - c["start"], b - a)) > 0.3:
            return True
    return False


_BAD_START = ("merhaba", "selam", "günaydın", "arkadaşlar", "bugün", "evet", "tamam", "yani", "şey", "neyse", "işte", "hoş")
_BAD_END = ("ve", "ama", "çünkü", "ki", "da", "de", "bir", "şu", "bu", "yani", "gibi", "için", "ile")
_CURIOUS = ("kimse", "neden", "nasıl", "ne oldu", "hiç", "asla", "sır", "pişman", "itiraf", "inan", "yanlış", "gerçek", "ilk kez",
            "bilmiyor", "söylemedim", "değiştir", "bırak", "başla")


def _fold(s):
    return (s or "").replace("İ", "i").replace("I", "i").lower().replace("ı", "i").replace("ş", "s").replace("ğ", "g").replace("ü", "u").replace("ö", "o").replace("ç", "c")


def _clean_title(t):
    t = " ".join((t or "").replace("\n", " ").split()).strip(" -–—:;,.\"'«»")
    return (t[:1].upper() + t[1:]) if t else ""


def title_score(t):
    """Short, clear, makes you wonder. Higher is better (the user's own title style)."""
    t = _clean_title(t)
    if not t:
        return -99
    w = t.split()
    sc = 0.0
    n = len(w)
    sc += 2 if 2 <= n <= 6 else (1 if n == 7 else (-1 if n == 1 else -0.4 * (n - 7)))
    sc += 1 if len(t) <= 45 else -(len(t) - 45) / 10
    f = _fold(t)
    if _fold(w[0]) in [_fold(x) for x in _BAD_START]:
        sc -= 3
    if _fold(w[-1]) in [_fold(x) for x in _BAD_END]:
        sc -= 2
    if "?" in t:
        sc += 1.5
    if any(_fold(k) in f for k in _CURIOUS):
        sc += 1
    if t.endswith(("!", "!!")) or any(ch in t for ch in "😀😂🔥"):
        sc -= 1
    return sc


def pick_title(c, sentences=()):
    """Choose the title that wakes curiosity: the clip's own title, the copy suggestions, the hook, or a punchy line said in the clip."""
    cp = c.get("copy") or {}
    cands = []
    for x in [c.get("title"), cp.get("title"), *(cp.get("titles") or []), c.get("hook"), *list(sentences)[:4]]:
        x = _clean_title(x)
        if x and _fold(x) not in [_fold(y) for y in cands]:
            cands.append(x)
    if not cands:
        return "Klip"
    best = max(cands, key=lambda t: (title_score(t), -len(t)))
    return best[:100]


_TOPICS = (                       # matched on folded text (no Turkish accents), at the start of a word
    ("#spor", r"spor|antrenman|fitness|gym\b|kosu|agirlik|protein|salonda"),
    ("#araba", r"araba|arac\b|aracim|surus|vites|ehliyet|benzin|lastik"),
    ("#yemek", r"yemek|kahve|kahvalti|mutfak|tarif|pisir|restoran"),
    ("#işhayatı", r"mesai|ofis|issiz|isten\b|patron|maas"),
    ("#gezi", r"tatil|gezi|yolculuk|ucak|sehir|yayla|kamp\b|deniz|dag(a|da|i)?\b"),
)


def topic_hashtags(title, sentences=()):
    """At most two topic hashtags: the title says it, or it comes up at least twice in what is said."""
    head, said = _fold(title), _fold(" ".join(sentences))
    scored = []
    for tag, pat in _TOPICS:
        rx = r"\b(?:" + pat + ")"
        n = 2 * len(re.findall(rx, head)) + len(re.findall(rx, said))
        if n >= 2:
            scored.append((n, tag))
    return [t for _, t in sorted(scored, key=lambda x: -x[0])[:2]]


FROM_VLOG = "Vlogun tamamı:"


def usual_text(desc):
    """The channel's own standing text, without what changes from Short to Short (vlog name, hashtags)."""
    lines = [l for l in (desc or "").splitlines() if not l.strip().startswith(FROM_VLOG)]
    return re.sub(r"(?:\s*#\w+)+\s*$", "", "\n".join(lines)).strip()


def build_meta(c, source, sentences=(), upper=True, desc="", hashtags="", base_tags=(), title="", mark=""):
    """Title from the clip; description = the channel's usual text plus a few hashtags (nothing machine-written);
    tags = the channel's usual tags first, then the clip's own, within YouTube's 500 characters."""
    title = _clean_title(title) or pick_title(c, sentences)
    if upper:
        title = tr_upper(title)
    marks = []
    for h in re.split(r"[\s,]+", hashtags or ""):
        h = h.strip().lstrip("#")
        if h and "#" + h not in marks:
            marks.append("#" + h)
    # only three hashtags show above the title: the first of the user's, then what this clip is about, then the rest
    found = ["#" + mark] if len(mark) > 2 else topic_hashtags(title, sentences)
    marks = (marks[:1] + [t for t in found if t not in marks] + marks[1:])[:3]
    whole = f"{FROM_VLOG} {source['title']}" if source.get("title") else ""      # links are not clickable under Shorts, the name is searchable
    text = "\n\n".join(x for x in (whole, usual_text(desc), " ".join(marks)) if x)
    tags = list(base_tags)
    seen = {_fold(t) for t in tags}
    for t in c.get("tags") or []:
        if _fold(t) not in seen and tags_mod.tags_len(tags + [t]) <= 500:
            tags.append(t)
            seen.add(_fold(t))
    return title[:100], text[:5000], tags


# ------------------------------------------------------------------ what the channel already does
def channel_profile(items, now=None):
    """From the newest uploads: the description and tags the channel puts on every video (YouTube Studio's upload defaults are
    NOT applied to uploads made by a program), and the most watched shorts."""
    public = [v for v in items if (v.get("status") or {}).get("privacyStatus") == "public"]
    recent = public[:30]
    desc, base = "", []
    if len(recent) >= 3:
        texts = Counter(t for t in (usual_text((v.get("snippet") or {}).get("description", "")) for v in recent) if t)
        if texts:
            top, n = texts.most_common(1)[0]
            desc = top if n >= max(3, 0.3 * len(recent)) else ""
        have, spelling = Counter(), {}
        for v in recent:
            for t in (v.get("snippet") or {}).get("tags") or []:
                have[_fold(t)] += 1
                spelling.setdefault(_fold(t), t)
        base = [spelling[k] for k in spelling if have[k] >= 0.6 * len(recent)]
    now = now or dt.datetime.now(dt.timezone.utc)
    rows = []
    for v in public:
        sn, m = v.get("snippet") or {}, re.fullmatch(r"PT(?:(\d+)M)?(?:(\d+)S)?", (v.get("contentDetails") or {}).get("duration", ""))
        if not m or int(m.group(1) or 0) * 60 + int(m.group(2) or 0) > 180:
            continue
        when = _when(sn.get("publishedAt"))
        views = int((v.get("statistics") or {}).get("viewCount") or 0)
        if when and (now - when).total_seconds() >= 48 * 3600 and views:
            rows.append((views, sn.get("title", "")))
    return {"desc": desc, "tags": base, "top": [{"title": t, "views": n} for n, t in sorted(rows, key=lambda r: -r[0])[:3]]}


def _when(text):
    try:
        return dt.datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None


# ------------------------------------------------------------------ publishing slots
def parse_slots(text):
    return sorted({(int(h), int(m)) for h, m in re.findall(r"\b([01]?\d|2[0-3])[:.]([0-5]\d)\b", text or "")})


def next_slot(now, slots, taken, lead_hours=12):
    """The first free publishing time at least `lead_hours` away (time to look at it first). `now` is timezone-aware."""
    for d in range(120):
        day = (now + dt.timedelta(days=d)).date()
        for h, m in slots:
            t = dt.datetime(day.year, day.month, day.day, h, m).astimezone()
            if t < now + dt.timedelta(hours=lead_hours) or any(abs((t - x).total_seconds()) < 1800 for x in taken):
                continue
            return t
    return None


def planned_times(items, st, now):
    """Times already taken: videos waiting on YouTube (also the ones planned by hand) and our own earlier plans."""
    texts = [(v.get("status") or {}).get("publishAt") for v in items] + [u.get("publish_utc") for u in st["uploads"]]
    return [t for t in (_when(x) for x in texts if x) if t and t > now]


def _clip_sentences(proj, c, s):
    import re
    words = [w["w"] for w in project.clip_words(proj, c, project.effective(s, c))]
    text = " ".join(words)
    return [x.strip() for x in re.split(r"(?<=[.!?…])\s+", text) if 2 <= len(x.split()) <= 9]


class _Sub:
    """The job object the analyze/render functions expect, mapped onto one slice of the whole run."""

    def __init__(self, outer, i, n, label):
        self.outer, self.i, self.n, self.label = outer, i, max(1, n), label
        self.result = None

    def update(self, stage, pct=None):
        if self.outer:
            frac = max(0.0, min(1.0, float(pct))) if pct is not None else 0.0
            self.outer.update(f"{self.i + 1}/{self.n} · {self.label} · {stage}", (self.i + frac * 0.95) / self.n)

    def cancelled(self):
        return bool(self.outer and self.outer.cancelled())


_SOFT = {"ee", "eee", "ıı", "ııı", "hmm", "şey", "yani", "evet", "tamam", "neyse", "işte", "hani", "selam", "merhaba",
         "arkadaşlar", "ya", "peki", "aa", "ah", "eh"}


def strong_start(words, start, end, min_len):
    """Open on speech that matters: no silence, no 'eee, yani, merhaba' and, if a question or a surprising line starts in the
    first seconds, on that line. Never cuts inside a word and never makes the clip shorter than min_len.
    -> (new start, how many words were skipped)"""
    seg = [w for w in words if start - 0.01 <= w["s"] < end]
    if not seg:
        return start, 0

    def fits(i):
        return end - seg[i]["s"] >= min_len

    def plain(i):
        return re.sub(r"[^\wçğıöşüâîû]", "", seg[i]["w"].replace("İ", "i").replace("I", "ı").lower())

    def sentence(i):
        out = []
        for w in seg[i:]:
            out.append(w["w"])
            if re.search(r"[.?!…]$", w["w"]):
                break
        return " ".join(out)

    def hooky(i):
        t = sentence(i)
        return "?" in t or any(_fold(k) in _fold(t) for k in _CURIOUS)

    first = 0
    while first + 1 < len(seg) and plain(first) in _SOFT and fits(first + 1):
        first += 1
    if not hooky(first):
        for k in range(first + 1, len(seg)):
            if seg[k]["s"] - seg[first]["s"] > 8 or not fits(k):
                break
            new_sentence = re.search(r"[.?!…]$", seg[k - 1]["w"]) or seg[k]["s"] - seg[k - 1]["e"] >= 0.9
            if new_sentence and hooky(k) and _fold(plain(k)) not in clips_mod.WEAK_OPEN:
                first = k
                break
    new = max(start, seg[first]["s"] - 0.12)
    if first:
        new = max(new, min(seg[first - 1]["e"] + 0.01, seg[first]["s"]))
    return round(new, 2), first


def _apply_strong_start(proj, c, s):
    words = clips_mod.flat_words(project.load_transcript(proj))
    new, skipped = strong_start(words, c["start"], c["end"], float(s.get("min_len", 20)) * 0.85)
    c["start"] = new
    if skipped and c.get("text_override"):
        c["text_override"] = " ".join(c["text_override"].split()[skipped:])
    project.save(proj)


def _best(cands, segments, s, video_title):
    """The candidate a stranger would stop for. Skip when the AI finds none of them worth a short."""
    words = clips_mod.flat_words({"segments": segments})
    texts = [" ".join(w["w"] for w in words if c["start"] <= (w["s"] + w["e"]) / 2 < c["end"]) for c in cands]
    try:
        marks = brain.judge(s, texts, video_title, [c.get("reason", "") if c.get("seen") else "" for c in cands])
    except Exception as e:
        log(f"  ikinci bakış yapılamadı ({e.__class__.__name__}: {str(e)[:100]})")
        marks = None
    if marks is None:
        return cands[0]
    if not marks or max(marks.values()) < 7:
        raise Skip("öne çıkan, tek başına anlaşılır bir an yok")
    return cands[max(marks, key=lambda i: (marks[i], -i))]


def _from_captions(source, s, st, job):
    """Pick the moment from YouTube's captions and download just that part -> (path, offset, (start, end) inside it)."""
    job.update("YouTube altyazısı okunuyor", 0.03)
    meta = fast.captions(source["url"], s)
    if meta["duration"] < float(s.get("auto_min_sec", 180)):
        raise Skip("video çok kısa")
    rough = {"language": "tr", "model": "youtube", "segments": meta["segments"]}
    used, found = st["used"].get(source["id"], []), []
    try:
        job.update("Gemini vlogu izliyor, en iyi anları arıyor", 0.05)
        lo, hi = float(s["min_len"]), float(s["max_len"])
        items = brain.watch(s, meta["id"], source["title"], meta["duration"], 6, lo, hi, s.get("lesson", ""), used)
        if items:
            found = clips_mod.build_clips(items, clips_mod.flat_words(rough), meta["duration"], lo, hi, 6)
            for c in found:
                c["seen"] = True
        log(f"  vlog izlendi: {len(items or [])} an, {len(found)} uygun")
    except Exception as e:
        log(f"  vlog izlenemedi ({e.__class__.__name__}: {str(e)[:140]}), altyazıdan seçiliyor")
    if not found:
        found, _ = clips_mod.choose(rough, meta["duration"], s, None, lambda m, f: None)
    cands = [c for c in sorted(found, key=lambda c: -c.get("score", 0)) if not _overlaps(c, used)]
    if not cands:
        raise fast.NoCaptions("altyazıdan uygun an çıkmadı")
    c = _best(cands, meta["segments"], s, source["title"])
    a = max(0.0, c["start"] - fast.PAD_BEFORE)
    b = min(meta["duration"], c["end"] + fast.PAD_AFTER)
    if job.cancelled():
        raise Cancelled()
    job.update("yalnızca seçilen bölüm indiriliyor", 0.08)
    try:
        path = fast.section(meta, a, b, job.cancelled)
    except Cancelled:
        raise
    except Exception as e:                                   # the moment is found: do not start all over, take the whole video
        log(f"  bölüm indirilemedi ({e.__class__.__name__}: {str(e)[:200]}), bütün video indiriliyor")
        job.update("bütün video indiriliyor", 0.1)
        path, a = fetch(source["url"], s, lambda m, f: job.update(m, 0.1 + 0.1 * f), job.cancelled), 0.0
    return path, a, (c["start"] - a, c["end"] - a, c)


def what_works(settings, st, ctx, now=None):
    """The most watched Shorts now, and what they have in common (watched again when the best three change, or after 10 days)."""
    best, weak = stats.lesson_input(stats.refresh())
    if not best:
        return {}
    old, key = st.get("lesson") or {}, ",".join(r["id"] for r in best[:3])
    now = now or time.time()
    if old.get("key") != key or now - old.get("at", 0) > 10 * 86400:
        try:
            text = brain.study(settings, best, weak)
            if text:
                old = {"key": key, "at": now, "text": text}
                st["lesson"], _ = old, log("  en çok izlenen Shorts'lar izlendi, notlar yenilendi")
        except Exception as e:
            log(f"  en çok izlenenler incelenemedi ({e.__class__.__name__}: {str(e)[:120]})")
    return {"top": [{"title": r["title"], "views": r["views"]} for r in best], "lesson": old.get("text", "")}


def make_one(source, settings, st, rng, job=None, ctx=None):
    from . import server
    job = job or _Sub(None, 0, 1, "")
    ctx = ctx or {}
    t0 = time.time()
    # the user's profile looks best with FULL-frame vertical crops, so never blurred padding
    s = dict(settings, min_len=settings.get("auto_min_len", 20), max_len=settings.get("auto_max_len", 45),
             clip_count=6, tag_auto=True, layout="crop", allow_pad=False)
    if ctx.get("tags"):
        s["tag_reserved"] = ", ".join(ctx["tags"])
    if ctx.get("top"):                                      # learn from what was watched (used by the AI picker)
        s["notes"] = (str(s.get("notes", "")) + "\nKanalda en çok izlenen Shorts başlıkları: "
                      + "; ".join(x["title"] for x in ctx["top"]) + ". Bu tarz konu ve açılışları öncele.").strip()
        s["lesson"] = "\n".join([ctx.get("lesson") or ""] + [f"- {x['title']}: {x['views']} izlenme" for x in ctx["top"]]).strip()
        if ctx.get("lesson"):
            s["notes"] += "\nBu kanalda ne tuttu:\n" + ctx["lesson"]
    path, offset, rough, way, info = None, 0.0, None, "", {}
    if settings.get("auto_fast", True):
        try:
            path, offset, rough = _from_captions(source, s, st, job)
            way = "hızlı yol"
        except (Cancelled, Skip):
            raise
        except fast.NoCaptions as e:
            way = f"eski yol ({e})"
        except Exception as e:
            log(f"  hızlı yol çalışmadı: {e.__class__.__name__}: {str(e)[:160]}")
            way = "eski yol (hızlı yol çalışmadı)"
        if path is None:
            log(f"  {way}")
    if path is None:
        job.update("video indiriliyor", 0.02)
        path = fetch(source["url"], settings, lambda m, f: job.update(m, 0.02 + 0.1 * f), job.cancelled)
    proj = project.open_project(str(path))
    if rough is None and proj["duration"] < float(settings.get("auto_min_sec", 180)):
        raise Skip("video çok kısa")
    t1 = time.time()
    full = s.get("whisper_model")
    have_full = proj.get("transcript_sig") == project.transcript_sig(s)
    quick = settings.get("auto_whisper", "small")
    if rough:                                               # the moment is known: hear it properly, nothing to choose any more
        proj["clips"] = []
        project.save_transcript(proj, {"language": "tr", "model": "bölüm", "segments": []}, project.transcript_sig(s))
        info = hear(proj, max(0.0, rough[0] - 6.0), min(float(proj["duration"]), rough[1] + 9.0), s, source["title"], job)
    if rough is None and quick and quick != full and not have_full:   # the whole vlog with the small model (much faster) ...
        s = dict(s, whisper_model=quick)
    if rough is None:
        server.do_analyze(job, proj, s)
    t2 = time.time()
    used = [[a - offset, b - offset] for a, b in st["used"].get(source["id"], [])]
    cands = [c for c in sorted(proj["clips"], key=lambda c: -c.get("score", 0)) if not _overlaps(c, used)]
    if not cands and rough:
        sn = clips_mod.snap(clips_mod.flat_words(project.load_transcript(proj)), rough[0], rough[1], proj["duration"],
                            float(s["min_len"]) * 0.7, float(s["max_len"]))
        if sn and not _overlaps({"start": sn[0], "end": sn[1]}, used):
            c = {"id": proj["next_id"], "start": sn[0], "end": sn[1], "title": rough[2].get("title") or "", "description": "", "hook": "",
                 "cover_at": None, "reason": rough[2].get("reason") or "altyazıdan seçildi", "score": 5, "include": True, "text_override": None}
            proj["next_id"] += 1
            proj["clips"].append(c)
            cands = [c]
    if not cands:
        raise Skip("uygun klip çıkmadı")
    c = cands[0] if rough else _best(cands, project.load_transcript(proj)["segments"], s, source["title"])
    for k in ("layout", "allow_pad"):                       # an AI/clip-level override must not bring the blur back
        (c.get("ov") or {}).pop(k, None)
    ids = {c["id"]}
    if rough is None:                                  # ... and the chosen seconds with everything we have
        try:
            info = refine(proj, c, s, source["title"], job)
        except Cancelled:
            raise
        except Exception as e:                        # better rough captions than no clip
            log(f"  altyazı yeniden yazılamadı ({e.__class__.__name__}: {str(e)[:120]}), ilk yazım kullanıldı")
    try:
        _apply_strong_start(proj, c, s)
    except Exception as e:
        log(f"  açılış ayarlanamadı ({e.__class__.__name__}: {str(e)[:120]})")
    _skip_quiet_head(proj, c)
    c.pop("hook_title", None)                               # no writing, no trailer, no cover: just the moment itself
    project.save(proj)
    t3 = time.time()
    server.do_render(job, proj, s, ids)
    out = server._out_dir(proj, s) / c["versions"][-1]["file"]
    try:
        sents = _clip_sentences(proj, c, s)
    except Exception:
        sents = []
    learned = st.get("learn") or {}
    pack = None
    try:
        pack = brain.package(s, " ".join(w["w"] for w in project.clip_words(proj, c, project.effective(s, c))),
                             source["title"], learned, ctx.get("top") or (),
                             " ".join(x for x in (info.get("about"), c.get("reason") if rough and rough[2].get("seen") else "") if x))
    except Exception as e:
        log(f"  başlık/etiket yapay zekaya sorulamadı ({e.__class__.__name__}: {str(e)[:100]}), konu listesinden yazılıyor")
    said = " ".join(sents)
    own = (pack or {}).get("tags") or brain.topic_tags(project.clip_text(proj, c, s) or said, c.get("title") or "")
    if not c.get("title") and sents:
        c["title"] = sents[0]
    title, desc, _ = build_meta(c, source, sents, upper=s.get("title_upper", True),
                                desc=str(s.get("auto_desc") or "").strip() or ctx.get("desc", ""),
                                hashtags=s.get("auto_hashtags", ""), title=(pack or {}).get("title") or (c.get("title") if gemini.ai_ready(s) else ""),
                                mark=(pack or {}).get("hashtag") or "")
    tags = brain.tag_list(own, ctx.get("tags") or (), s.get("tag_general", ""), s.get("tag_fill", ""), learned.get("bad") or ())
    c["tags"], c["title"] = tags, title
    project.save(proj)
    took = " · ".join(f"{name} {_dur(sec)}" for name, sec in
                      (("indirme", t1 - t0), ("seçme", t2 - t1), ("altyazı", t3 - t2), ("video", time.time() - t3)))
    if way:
        took = f"{way} · {took}"
    log(f"  süre: {took}")
    return {"took": took, "hook_title": False, "edit": "", "topic": (pack or {}).get("topic", ""), "heard": info, "file": str(out), "title": title, "desc": desc, "tags": tags,
            "range": [round(c["start"] + offset, 2), round(c["end"] + offset, 2)],
            "source_id": source["id"], "source_title": source["title"]}


def _skip_quiet_head(proj, c):
    """Start when the talking starts: speech recognition often dates the first word up to a second too early."""
    try:
        wav = project.proj_dir(proj) / "audio.wav"
        if not wav.exists():
            media.extract_audio(proj["path"], wav)
        late = sound.quiet_head(wav, float(c["start"]), float(c["end"])) - 0.12
        words = [w for w in clips_mod.flat_words(project.load_transcript(proj)) if w["s"] >= c["start"] - 0.01]
        if late > 0.1 and words:                             # the first word itself must stay in the captions
            c["start"] = round(min(float(c["start"]) + late, max(float(c["start"]), words[0]["s"], (words[0]["s"] + words[0]["e"]) / 2 - 0.02)), 2)
    except Exception as e:
        log(f"  baştaki sessizlik ölçülemedi ({e.__class__.__name__}: {str(e)[:100]})")


def _dur(sec):
    return f"{sec / 60:.1f} dk" if sec >= 90 else f"{int(round(sec))} sn"


def refine(proj, c, s, video_title="", job=None):
    """Hear just the chosen seconds again, properly; then never start or stop in the middle of a word."""
    info = hear(proj, max(0.0, c["start"] - 2.0), min(float(proj["duration"]), c["end"] + 2.0), s, video_title, job)
    for w in clips_mod.flat_words(project.load_transcript(proj)):
        if w["s"] < c["start"] < w["e"]:
            c["start"] = round(max(0.0, w["s"] - 0.05), 3)
        if w["s"] < c["end"] < w["e"]:
            c["end"] = round(min(float(proj["duration"]), w["e"] + 0.1), 3)
    c.pop("text_override", None)                     # it was built from the rough words
    return info


def hear(proj, a, b, s, video_title="", job=None):
    """Write the words of seconds a..b into the transcript: Whisper for the times, the Turkish model and Gemini for the words.
    -> {"about", "who", "drafts"}"""
    d = project.proj_dir(proj)
    tr = project.load_transcript(proj) or {"language": "tr", "segments": []}
    part = d / "clip.wav"
    if not (d / "audio.wav").exists():
        media.extract_audio(proj["path"], d / "audio.wav")
    with wave.open(str(d / "audio.wav"), "rb") as w:
        rate = w.getframerate()
        w.setpos(min(w.getnframes(), int(a * rate)))
        data = w.readframes(int((b - a) * rate))
        with wave.open(str(part), "wb") as out:
            out.setparams(w.getparams())
            out.writeframes(data)
    if job:
        job.update("konuşma dinleniyor (1/2)", 0.4)
    model = s.get("clip_whisper") or s.get("whisper_model")
    cancel = job.cancelled if job else (lambda: False)
    try:
        new = transcribe.transcribe(part, b - a, dict(s, whisper_model=model), lambda m, f: None, cancel)
    except Cancelled:
        raise
    except Exception as e:
        log(f"  {model} kullanılamadı ({str(e)[:120]}), {s.get('whisper_model')} ile yazılıyor")
        new = transcribe.transcribe(part, b - a, s, lambda m, f: None, cancel)
    words = [w for seg in new["segments"] for w in seg["words"]]
    if not words:
        raise Skip("bu bölümde konuşma duyulmadı")
    if job:
        job.update("Türkçe model ve Gemini dinliyor (2/2)", 0.55)
    timed = " ".join(w["w"] for w in words)
    text, about, who, drafts = listen.best_text(s, transcribe.load_wav(part), timed, video_title, log)
    if who != "whisper":
        words = listen.align(words, text.split()) or words
    log(f"  yazan: {who}; " + ", ".join(f"{k} benzerlik %{100 * listen.similar(text, v):.0f}" for k, v in drafts.items()))
    words = [{"w": w["w"], "s": round(w["s"] + a, 3), "e": round(w["e"] + a, 3)} for w in words]
    mid = lambda w: (w["s"] + w["e"]) / 2
    segs = []
    for seg in tr["segments"]:                       # drop the rough words of this window, keep the rest
        keep = [w for w in seg["words"] if not a <= mid(w) <= b]
        if keep:
            segs.append(dict(seg, words=keep, start=keep[0]["s"], end=keep[-1]["e"], text=" ".join(w["w"] for w in keep)))
    segs.append({"start": words[0]["s"], "end": words[-1]["e"], "text": " ".join(w["w"] for w in words), "words": words})
    segs.sort(key=lambda x: x["start"])
    project.save_transcript(proj, dict(tr, segments=segs), proj["transcript_sig"])
    return {"about": about, "who": who, "drafts": {k: v[:900] for k, v in drafts.items()}}


def send(item, st, today, plan=None, fill=""):
    """Upload one rendered short (private), on the next free publishing time if it is to be planned, and book it."""
    when = None
    if plan and item.get("schedule"):
        when = next_slot(plan["now"], plan["slots"], plan["taken"])
    utc = when.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if when else ""
    tags = tags_mod.fill(item["tags"], fill)             # about 500 characters on every upload
    yt_id = youtube_api.upload(item["file"], item["title"], item["desc"], tags, publish_at=utc or None)
    if when:
        plan["taken"].append(when)
    st["uploads"].append({"date": today.isoformat(), "yt_id": yt_id, "title": item["title"], "source_id": item["source_id"],
                          "source_title": item["source_title"], "file": item["file"], "kind": item.get("kind", "elle"),
                          "period": item.get("period", ""), "took": item.get("took", ""), "publish_utc": utc,
                          "publish_at": when.strftime("%d.%m %H:%M") if when else "",
                          "hook_title": bool(item.get("hook_title")), "edit": item.get("edit", ""),
                          "desc": item.get("desc", ""), "tags": tags, "topic": item.get("topic", ""), "heard": item.get("heard") or {}, "approved": bool(item.get("approved"))})
    log(f"  yüklendi ({'planlandı ' + when.strftime('%d.%m %H:%M') if when else 'özel taslak'}): {item['title']} "
        f"-> https://studio.youtube.com/video/{yt_id}/edit")
    return yt_id


# ------------------------------------------------------------------ notification + report
def toast(title, msg):
    """A Windows balloon notification (nothing elsewhere)."""
    log(f"[bildirim] {title}: {msg}")
    if os.name != "nt":
        return
    ps = ("Add-Type -AssemblyName System.Windows.Forms; $n=New-Object System.Windows.Forms.NotifyIcon; "
          "$n.Icon=[System.Drawing.SystemIcons]::Information; $n.Visible=$true; "
          "$n.ShowBalloonTip(15000,$env:KLIP_T,$env:KLIP_M,[System.Windows.Forms.ToolTipIcon]::Info); Start-Sleep 16; $n.Dispose()")
    try:
        subprocess.Popen(["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
                         env=dict(os.environ, KLIP_T=title, KLIP_M=msg), creationflags=0x08000000)
    except OSError:
        pass


def write_report(st):
    lines = ["Otomatik yüklenen kısa videolar (Studio > İçerik > Shorts)", ""]
    for u in list(reversed(st["uploads"]))[:60]:
        when = f"  [planlandı: {u['publish_at']}]" if u.get("publish_at") else "  [taslak]"
        mark = "  [ekranda başlık var]" if u.get("hook_title") else ""
        lines.append(f"{u['date']}  {u['title']}{when}{mark}\n    kaynak: {u['source_title']}\n    https://studio.youtube.com/video/{u['yt_id']}/edit")
    for u in st["pending"]:
        lines.append(f"BEKLİYOR (yüklenecek)  {u['title']}\n    dosya: {u['file']}")
    try:
        (_dir() / "rapor.txt").write_text("\n".join(lines), encoding="utf-8")
    except OSError:
        pass


# ------------------------------------------------------------------ run
class _Lock:
    """One automatic run at a time, also between the app and the scheduled task (two processes)."""

    def __enter__(self):
        self.p = _dir() / "run.lock"
        try:
            if self.p.exists() and time.time() - self.p.stat().st_mtime > 4 * 3600:
                self.p.unlink()
            self.fd = os.open(str(self.p), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            raise RuntimeError("Otomatik yükleme zaten çalışıyor (belki arka planda). Bitince tekrar dene.")
        return self

    def touch(self):
        try:
            os.utime(self.p)
        except OSError:
            pass

    def __exit__(self, *a):
        try:
            os.close(self.fd)
            self.p.unlink()
        except OSError:
            pass


def run(settings=None, today=None, dry=False, rng=None, count=None, job=None):
    """count=None: the scheduled weekly set. count=N: N shorts right now (button in the app)."""
    settings = settings or config.load_settings()
    today = today or dt.date.today()
    rng = rng or random.Random()
    kind = "haftalik" if count is None else "elle"
    period = period_start(today).isoformat()
    st = load_state()
    need = quota(st, settings, today) if count is None else max(0, int(count))
    waiting = len(st["pending"])
    if not dry and need <= 0 and not waiting:
        log("Yapılacak iş yok.")
        return {"uploaded": 0, "need": 0}
    review = bool(settings.get("auto_review", True))
    offline = ""
    if not dry and (waiting or not review):              # with approval first, sign-in is only needed when publishing
        try:
            youtube_api.access_token()                   # signed in? find out before hours of work
            youtube_api.check_channel(settings.get("auto_channel", ""))
        except youtube_api.AuthError as e:
            if count is not None or need <= 0:           # a button was pressed, or there is nothing else to do: say it now
                if count is None:
                    toast("Klip Atölyesi: YouTube girişi gerekli", str(e)[:200])
                raise
            offline = str(e)                             # nobody is here: make the weekly set anyway, upload it after the sign-in
            log(f"YouTube girişi yok, klipler hazırlanıp bekletilecek: {e}")
    with _Lock() as lock:
        st = load_state()
        done, failures, stopped = [], [], None
        winsys.keep_awake(True)
        planned = not review and bool(settings.get("auto_publish", False)) and (count is None or need > 1)    # a trial clip stays a draft
        ctx, plan = {}, None
        try:
            if not dry:                                      # what the channel already does, and which times are taken
                try:
                    items = youtube_api.recent_uploads()
                    ctx = channel_profile(items)
                    st["top"], st["ctx"] = ctx["top"], ctx
                    brain.learn(st["learn"], st["uploads"][-80:], items)
                    if gemini.ai_ready(settings):
                        ctx.update(what_works(settings, st, ctx))
                    now = dt.datetime.now().astimezone()
                    slots = parse_slots(settings.get("auto_slots", ""))
                    if slots:
                        plan = {"now": now, "slots": slots, "taken": planned_times(items, st, now)}
                except Exception as e:                       # without the list nothing is planned, to never double-book
                    if isinstance(e, youtube_api.AuthError) and not review and not offline:
                        raise
                    ctx = st.get("ctx") or {}
                    log(f"Kanal bilgisi okunamadı ({e.__class__.__name__}: {str(e)[:120]}); klipler taslak olarak yüklenecek.")
            # 1) shorts that are already rendered and only need uploading
            for item in list(st["pending"]):
                if dry or offline:
                    break
                if not os.path.isfile(item["file"]):
                    st["pending"].remove(item)
                    continue
                try:
                    send(item, st, today, plan, settings.get("tag_fill", ""))
                except youtube_api.UploadLimit as e:
                    stopped = str(e)
                    break
                except youtube_api.AuthError:
                    raise
                except Exception as e:
                    failures.append(str(e)[:120])
                    continue
                st["pending"].remove(item)
                done.append(item)
                save_state(st)
                if count is not None:
                    need -= 1
            if count is None:
                need = quota(st, settings, today)
            if need <= 0 or stopped:
                write_report(st)
                save_state(st)
                return _finish(st, done, failures, stopped, need, kind)

            # 2) new ones, each from a different video
            if job:
                job.update("Kanaldaki videolar listeleniyor...", 0.01)
            videos = list_videos(settings.get("auto_channel", ""), float(settings.get("auto_min_sec", 180)))
            order, n_excl = pick_videos(videos, st, settings, need, rng)
            log(f"Kanalda {len(videos)} uzun video, {n_excl} tanesi hariç tutuldu.")
            if not order:
                raise RuntimeError("Kullanılabilir video yok (hepsi hariç tutulmuş ya da kanal boş).")
            if dry:
                return {"uploaded": 0, "need": need, "videos": len(videos), "excluded": n_excl,
                        "would": [v["title"] for v in order[:need]],
                        "left_out": [v["title"] for v in videos if excluded(v, settings.get("auto_exclude", ""))]}
            queue = list(order)
            if len(queue) < need:                        # fewer videos than shorts: a second, different moment from some
                log(f"Yalnızca {len(order)} uygun video var; kalan klipler bazı videoların başka anlarından çıkacak.")
                queue += order + order
            made = 0
            for tries, v in enumerate(queue):
                if made >= need or tries >= need * 2 + 6:
                    break
                if job and job.cancelled():
                    raise Cancelled()
                lock.touch()
                log(f"Video: {v['title']} ({v['id']})")
                sub = _Sub(job, made, need, v["title"][:40])
                try:
                    item = make_one(v, settings, st, rng, sub, ctx)
                except Cancelled:
                    raise
                except Skip as e:
                    log(f"  atlandı: {e}")
                    st["done"][v["id"]] = {"title": v["title"], "date": today.isoformat()}
                    save_state(st)
                    continue
                except Exception as e:
                    log(f"  hata: {e.__class__.__name__}: {e}")
                    log(traceback.format_exc(limit=3))
                    failures.append(str(e)[:160])
                    if len(failures) >= 4 and not done:
                        break                            # something is broken, do not grind through everything
                    continue
                item.update(kind=kind, period=period, schedule=planned)
                st["done"][v["id"]] = {"title": v["title"], "date": today.isoformat()}
                st["used"].setdefault(v["id"], []).append(item["range"])
                made += 1
                if review:
                    item.update(rid=uuid.uuid4().hex[:10], status="bekliyor", made=today.isoformat())
                    st["review"].append(item)
                    done.append(item)
                    save_state(st)
                    continue
                if offline:
                    st["pending"].append(item)
                    save_state(st)
                    continue
                sub.update("YouTube'a yükleniyor", 0.97)
                try:
                    send(item, st, today, plan, settings.get("tag_fill", ""))
                    done.append(item)
                except youtube_api.UploadLimit as e:
                    st["pending"].append(item)
                    stopped = str(e)
                except youtube_api.AuthError:
                    st["pending"].append(item)
                    save_state(st)
                    raise
                except Exception as e:
                    log(f"  yüklenemedi, sonra tekrar denenecek: {e}")
                    st["pending"].append(item)
                    failures.append(str(e)[:160])
                save_state(st)
                if stopped:
                    break
        except youtube_api.AuthError as e:
            log(f"YouTube girişi: {e}")
            toast("Klip Atölyesi: YouTube girişi gerekli", str(e)[:200])
            raise
        finally:
            winsys.keep_awake(False)
            listen.release()
            write_report(st)
        if offline:
            toast("Klip Atölyesi: YouTube girişi gerekli", f"{len(st['pending'])} klip hazır, giriş yapınca kendiliğinden yüklenecek.")
            log(f"Bitti: {len(st['pending'])} klip giriş bekliyor.")
            return {"uploaded": 0, "scheduled": 0, "need": need, "failures": failures, "limit": None, "waiting": len(st["pending"])}
        return _finish(st, done, failures, stopped, need, kind)


def _finish(st, done, failures, stopped, need, kind):
    n = len(done)
    ours = {(i["source_id"], i["title"]) for i in done}
    timed = sum(1 for u in st["uploads"][-n:] if u.get("publish_at") and (u["source_id"], u["title"]) in ours) if n else 0
    waiting_ok = sum(1 for i in done if i.get("rid"))
    if waiting_ok:
        toast("Klip Atölyesi", f"{waiting_ok} klip hazır. Araçta 'Onay ekranı'ndan izleyip seç.")
        log(f"Bitti: {waiting_ok} klip onay bekliyor.")
        return {"uploaded": n - waiting_ok, "review": waiting_ok, "scheduled": timed, "need": need, "failures": failures,
                "limit": stopped, "waiting": len(st["pending"])}
    if stopped:
        toast("Klip Atölyesi", f"{n} klip yüklendi; YouTube günlük sınırı doldu, kalanlar sonraki çalışmada yüklenecek.")
    elif n:
        toast("Klip Atölyesi", f"{n} klip yüklendi ve paylaşım saatlerine planlandı. Studio'dan bir göz at." if timed else
              f"{n} klip YouTube'a özel olarak yüklendi. Studio'dan izleyip planlayabilirsin.")
    else:
        toast("Klip Atölyesi", "Klip yüklenemedi: " + (failures[0] if failures else "uygun video çıkmadı"))
    log(f"Bitti: {n} yüklendi, bekleyen {len(st['pending'])}.")
    return {"uploaded": n, "scheduled": timed, "need": need, "failures": failures, "limit": stopped, "waiting": len(st["pending"])}


def log_tail(n=80):
    try:
        return (_dir() / "log.txt").read_text(encoding="utf-8", errors="replace").splitlines()[-n:]
    except OSError:
        return []


def overview(settings, today=None):
    """Everything the app's "Otomatik" section shows."""
    today = today or dt.date.today()
    st = load_state()
    task = read_json(_dir() / "gorev.json", None) or {}
    next_run = ""
    if task.get("on"):
        start = max(st.get("start") or "", today.isoformat())
        next_run = next_sunday(dt.date.fromisoformat(start)).isoformat()
        if quota(st, settings, today) > 0 and st.get("start") and st["start"] <= today.isoformat():
            next_run = today.isoformat()
    yt = youtube_api.status()
    yt["wrong"] = yt["signed_in"] and youtube_api.wrong_channel(settings.get("auto_channel", ""), yt)
    review = [dict({k: i.get(k, "") for k in ("rid", "title", "status", "source_title", "edit", "made")},
                   replaces=bool(i.get("replaces"))) for i in st["review"]]
    return dict(yt, review=review, slots=settings.get("auto_slots", ""), on=bool(task.get("on")), time=task.get("time") or settings.get("auto_time"),
                next_run=next_run, pending=len(st["pending"]),
                top=st.get("top") or [],
                uploads=[{k: u.get(k) for k in ("date", "title", "yt_id", "source_title", "took", "publish_at", "hook_title", "edit")}
                         for u in list(reversed(st["uploads"]))[:100]],
                last=[{k: u.get(k) for k in ("yt_id", "title", "topic", "tags", "desc", "heard")} for u in st["uploads"][-2:]],
                lesson=(st.get("lesson") or {}).get("text", ""))


# ------------------------------------------------------------------ approval screen
def review_item(rid, st=None):
    return next((i for i in (st or load_state())["review"] if i.get("rid") == rid), None)


def set_review(rid, status=None, title=None):
    """status: "onay" (publish it), "bekliyor" (undecided) or "elendi" (no: off the list; the file is NOT deleted)."""
    with _DECIDE:
        if not review_item(rid):
            raise RuntimeError("Bu klip listede yok (sayfayı yenile).")
        d = _decisions()
        x = d.setdefault(rid, {})
        if title is not None and title.strip():
            x["title"] = title.strip().replace("<", "").replace(">", "")[:100]
        if status in ("onay", "bekliyor", "elendi"):
            x["status"] = status
        write_json(_dir() / "decisions.json", dict(list(d.items())[-600:]))


def publish_approved(job=None, settings=None, today=None):
    """Upload every approved short as a private draft (the user publishes it himself). Only if planning is switched on
    (auto_publish) each one is also put on the next free publishing time. Only ever started by the user's button."""
    settings = settings or config.load_settings()
    today = today or dt.date.today()
    youtube_api.access_token()
    youtube_api.check_channel(settings.get("auto_channel", ""))
    with _Lock() as lock:
        st = load_state()
        todo = [i for i in st["review"] if i.get("status") == "onay"]
        if not todo:
            raise RuntimeError("Onayladığın klip yok.")
        timed, plan = bool(settings.get("auto_publish")), None
        if timed:
            slots = parse_slots(settings.get("auto_slots", ""))
            if not slots:
                raise RuntimeError("Paylaşım saatleri boş (Otomatik > Ayrıntılar).")
            now = dt.datetime.now().astimezone()
            items = youtube_api.recent_uploads()       # without this list nothing is planned, to never double-book
            plan = {"now": now, "slots": slots, "taken": planned_times(items, st, now)}
        times, stopped, failures = [], None, []
        winsys.keep_awake(True)
        try:
            for k, item in enumerate(todo):
                if job and job.cancelled():
                    raise Cancelled()
                lock.touch()
                x = _decisions().get(item["rid"]) or {}       # changed their mind while the others were going up?
                if x.get("status", "onay") != "onay":
                    continue
                item["title"] = x.get("title") or item["title"]
                if job:
                    job.update(f"{k + 1}/{len(todo)} yükleniyor: {item['title'][:40]}", k / len(todo))
                if not os.path.isfile(item["file"]):
                    failures.append(f"dosya yok: {item['title']}")
                    continue
                try:
                    send(dict(item, schedule=timed, approved=True), st, today, plan, settings.get("tag_fill", ""))
                except youtube_api.UploadLimit as e:
                    stopped = str(e)
                    break
                except youtube_api.AuthError:
                    raise
                except Exception as e:
                    failures.append(str(e)[:160])
                    continue
                times.append(st["uploads"][-1]["publish_at"])
                st["review"].remove(item)
                save_state(st)
        finally:
            winsys.keep_awake(False)
            write_report(st)
        return {"uploaded": len(times), "times": [t for t in times if t], "failures": failures, "limit": stopped}


def find_clip(file):
    """(project, clip) that made this finished file, or (None, None)."""
    name = os.path.basename(file)
    for p in config.DATA.glob("*/project.json"):
        proj = read_json(p)
        for c in (proj or {}).get("clips") or []:
            if any(v.get("file") == name for v in c.get("versions") or []):
                return proj, c
    return None, None


def redo(yt_ids, job=None, settings=None, today=None):
    """Render already uploaded shorts again and put them on the approval screen.
    Nothing on YouTube is touched."""
    from . import server
    settings = settings or config.load_settings()
    today = today or dt.date.today()
    with _Lock() as lock:
        st = load_state()
        ctx = st.get("ctx") or {}
        try:
            ctx = channel_profile(youtube_api.recent_uploads())
            st["ctx"] = ctx
        except Exception as e:
            log(f"Kanal bilgisi okunamadı ({e.__class__.__name__}).")
        made, failures = 0, []
        todo = [u for u in st["uploads"] if u.get("yt_id") in set(yt_ids)]
        for k, u in enumerate(todo):
            lock.touch()
            if any(i.get("replaces") == u["yt_id"] for i in st["review"]):
                continue
            proj, c = find_clip(u.get("file", ""))
            if not proj or not os.path.isfile(proj.get("path", "")):
                failures.append(f"kaynak video bulunamadı: {u['title']}")
                continue
            sub = _Sub(job, k, len(todo), u["title"][:40])
            try:
                s = dict(settings, tag_auto=True, layout="crop", allow_pad=False)
                c.pop("hook_title", None)
                _skip_quiet_head(proj, c)
                project.save(proj)
                server.do_render(sub, proj, s, {c["id"]})
                sents = _clip_sentences(proj, c, s)
                _, desc, tags = build_meta(c, {"title": u.get("source_title", "")}, sents,
                                           desc=str(s.get("auto_desc") or "").strip() or ctx.get("desc", ""),
                                           hashtags=s.get("auto_hashtags", ""), base_tags=ctx.get("tags") or ())
            except Cancelled:
                raise
            except Exception as e:
                log(traceback.format_exc(limit=3))
                failures.append(f"{u['title']}: {str(e)[:120]}")
                continue
            st["review"].append({"rid": uuid.uuid4().hex[:10], "status": "bekliyor", "made": today.isoformat(),
                                 "title": u["title"], "desc": desc, "tags": tags, "edit": "", "hook_title": False,
                                 "file": str(server._out_dir(proj, s) / c["versions"][-1]["file"]),
                                 "source_id": u.get("source_id", ""), "source_title": u.get("source_title", ""),
                                 "kind": "elle", "period": "", "took": "", "replaces": u["yt_id"]})
            made += 1
            save_state(st)
        return {"review": made, "failures": failures}


def set_schedule(on, time_text, today=None):
    today = today or dt.date.today()
    st = load_state()
    if on:
        winsys.register_task(time_text)
        if not st.get("start") or st["start"] < today.isoformat():
            st["start"] = next_sunday(today).isoformat()
    else:
        winsys.unregister_task()
        st["start"] = ""
    save_state(st)
    write_json(_dir() / "gorev.json", {"on": bool(on), "time": time_text})


def refresh_downloader():
    """YouTube changes often; an old yt-dlp simply stops working. Nobody may open the app for weeks, so the scheduled run keeps
    it up to date by itself (at most every 5 days, never fatal)."""
    mark = _dir() / "ytdlp.txt"
    try:
        if os.name != "nt" or (mark.exists() and time.time() - mark.stat().st_mtime < 5 * 86400):
            return
        r = media.run([sys.executable, "-m", "pip", "install", "-q", "-U", "yt-dlp[default]"], stdin=subprocess.DEVNULL,
                      stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=600)
        if r.returncode == 0:
            mark.write_text(dt.date.today().isoformat(), encoding="utf-8")
        else:
            log("yt-dlp güncellenemedi: " + r.stderr.decode("utf-8", "replace")[-160:])
    except Exception as e:
        log(f"yt-dlp güncellenemedi: {e.__class__.__name__}")


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    winsys.quiet_console()
    try:
        if "--durum" in argv:
            st = load_state()
            print(f"Toplam {len(st['uploads'])} klip yüklendi, bekleyen {len(st['pending'])}. Rapor: {_dir() / 'rapor.txt'}")
            return 0
        if "--deneme" in argv:
            res = run(dry=True, count=int(config.load_settings().get("auto_batch", 14)))
            for t in res.get("would", []):
                log(f"[deneme] seçilecek: {t}")
            return 0
        from . import server
        if server.self_update("app.auto", argv):          # the scheduled run also works with the newest version
            return 0
        s, st = config.load_settings(), load_state()
        stats.refresh(force=True)                         # one look a day, also when there is nothing to make
        if quota(st, s, dt.date.today()) > 0:
            refresh_downloader()
        log(f"Bitti: {run()}")
        return 0
    except youtube_api.AuthError as e:
        log(str(e))
        return 2
    except Exception as e:
        log(f"HATA: {e.__class__.__name__}: {e}")
        toast("Klip Atölyesi: otomatik yükleme durdu", str(e)[:200])
        return 1


if __name__ == "__main__":
    sys.exit(main())
