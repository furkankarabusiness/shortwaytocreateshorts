"""Automatic mode: every day, pick videos from the user's own channel, cut ONE short from each (different videos, never the same
one twice in a row), render it, make tags/title/description, upload it to YouTube as PRIVATE, and report.

Runs headless (no browser): `python -m app.auto`. Meant to be started by the Windows Task Scheduler (otomatik-kur.bat).
Nothing is ever published: the user reviews the private videos in Studio and schedules them.

  python -m app.auto            normal run (as many shorts as today's/this week's quota allows)
  python -m app.auto --deneme   only shows what it WOULD do (lists the channel, applies exclusions, picks videos; no download/upload)
  python -m app.auto --giris    one-time YouTube sign-in
  python -m app.auto --durum    shows the uploads of this week
"""
import datetime as dt
import os
import random
import re
import subprocess
import sys
import time
import traceback

from . import config, jobs, project, youtube_api
from .common import read_json, tr_upper, write_json  # noqa: F401
from .tags import tr_lower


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
    st.setdefault("uploads", [])     # [{date, yt_id, title, source_id, source_title, file}]
    st.setdefault("notified_week", "")
    return st


def save_state(st):
    write_json(_dir() / "state.json", st)


def _week_key(d):
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


def counts(st, today):
    t = today.isoformat()
    wk = _week_key(today)
    day = sum(1 for u in st["uploads"] if u["date"] == t)
    week = sum(1 for u in st["uploads"] if _week_key(dt.date.fromisoformat(u["date"])) == wk)
    return day, week


def quota(st, settings, today):
    day, week = counts(st, today)
    return max(0, min(int(settings.get("auto_per_day", 2)) - day, int(settings.get("auto_week_cap", 14)) - week)), day, week


# ------------------------------------------------------------------ channel
def excluded(video, text):
    """One entry per line (or comma): a video id, a youtube link, or a part of the title. Matching is case/diacritic tolerant."""
    title = tr_lower(video.get("title") or "")
    for raw in re.split(r"[\n;]", text or ""):
        e = raw.strip()
        if not e:
            continue
        m = re.search(r"(?:v=|youtu\.be/|shorts/)([\w-]{11})", e)
        if m and m.group(1) == video["id"]:
            return True
        if e == video["id"]:
            return True
        if not m and len(e) >= 3 and tr_lower(e) in title:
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
    opts = {"quiet": True, "extract_flat": True, "playlistend": limit, "skip_download": True, "socket_timeout": 30}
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


def fetch(url, settings):
    from . import ytdl
    return ytdl.download(url, lambda m, f: None, lambda: False, settings)


def pick_videos(videos, st, settings, need, rng, log_fn=log):
    """Different videos each time: not excluded, not used in the last `auto_gap_days` days; if every video was used lately, the
    least recently used ones come first (so the cycle simply starts again)."""
    ok = [v for v in videos if not excluded(v, settings.get("auto_exclude", ""))]
    gap = int(settings.get("auto_gap_days", 14))
    today = dt.date.today()

    def age(v):
        d = (st["done"].get(v["id"]) or {}).get("date")
        return (today - dt.date.fromisoformat(d)).days if d else 10 ** 6

    fresh = [v for v in ok if age(v) >= gap]
    rng.shuffle(fresh)
    rest = sorted((v for v in ok if age(v) < gap), key=lambda v: -age(v))
    if len(fresh) < need and ok:
        log_fn(f"Son {gap} günde kullanılmamış {len(fresh)} video var; gerisi en eski kullanılandan başlanarak tamamlanıyor.")
    return fresh + rest, len(videos) - len(ok)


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
    return (s or "").lower().replace("İ", "i").replace("ı", "i").replace("ş", "s").replace("ğ", "g").replace("ü", "u").replace("ö", "o").replace("ç", "c")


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


def build_meta(c, source, sentences=()):
    cp = c.get("copy") or {}
    title = pick_title(c, sentences)
    desc = (cp.get("desc") or c.get("description") or "").strip()
    src = f"Tam video: {source['title']}".strip() if source.get("title") else ""
    if src:
        lines = desc.split("\n")
        if lines and lines[-1].lstrip().startswith("#"):
            desc = "\n".join(lines[:-1]).rstrip() + "\n\n" + src + "\n\n" + lines[-1]
        else:
            desc = (desc + "\n\n" + src).strip()
    return title[:100], desc[:5000], list(c.get("tags") or [])


def _clip_sentences(proj, c, s):
    import re
    words = [w["w"] for w in project.clip_words(proj, c, project.effective(s, c))]
    text = " ".join(words)
    return [x.strip() for x in re.split(r"(?<=[.!?…])\s+", text) if 2 <= len(x.split()) <= 9]


def make_one(source, settings, st, rng):
    from . import server
    path = fetch(source["url"], settings)
    proj = project.open_project(str(path))
    if proj["duration"] < float(settings.get("auto_min_sec", 180)):
        raise Skip("video çok kısa")
    # the user's profile looks best with FULL-frame vertical crops, so never blurred padding
    s = dict(settings, min_len=settings.get("auto_min_len", 20), max_len=settings.get("auto_max_len", 45),
             clip_count=6, tag_auto=True, layout="crop", allow_pad=False)
    job = jobs.Job("auto")
    server.do_analyze(job, proj, s)
    used = st["used"].get(source["id"], [])
    cands = [c for c in sorted(proj["clips"], key=lambda c: -c.get("score", 0)) if not _overlaps(c, used)]
    if not cands:
        raise Skip("uygun klip çıkmadı")
    c = cands[0]
    for k in ("layout", "allow_pad"):                       # an AI/clip-level override must not bring the blur back
        (c.get("ov") or {}).pop(k, None)
    ids = {c["id"]}
    server.do_render(jobs.Job("auto"), proj, s, ids)
    server.make_tags(proj, ids, s)
    out = server._out_dir(proj, s) / c["versions"][-1]["file"]
    try:
        sents = _clip_sentences(proj, c, s)
    except Exception:
        sents = []
    title, desc, tags = build_meta(c, source, sents)
    yt_id = youtube_api.upload(out, title, desc, tags)
    return {"yt_id": yt_id, "title": title, "range": [c["start"], c["end"]], "file": str(out)}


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
    lines = ["Otomatik yüklenen kısa videolar (hepsi ÖZEL; Studio > İçerik > Shorts'tan planla)", ""]
    for u in sorted(st["uploads"], key=lambda u: u["date"], reverse=True)[:60]:
        lines.append(f"{u['date']}  {u['title']}\n    kaynak: {u['source_title']}\n    https://studio.youtube.com/video/{u['yt_id']}/edit")
    try:
        (_dir() / "rapor.txt").write_text("\n".join(lines), encoding="utf-8")
    except OSError:
        pass


# ------------------------------------------------------------------ run
class _Lock:
    def __enter__(self):
        self.p = _dir() / "run.lock"
        try:
            if self.p.exists() and time.time() - self.p.stat().st_mtime > 6 * 3600:
                self.p.unlink()
            self.fd = os.open(str(self.p), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            raise RuntimeError("Otomatik mod zaten çalışıyor.")
        return self

    def __exit__(self, *a):
        try:
            os.close(self.fd)
            self.p.unlink()
        except OSError:
            pass


def run(settings=None, today=None, dry=False, rng=None):
    settings = settings or config.load_settings()
    today = today or dt.date.today()
    rng = rng or random.Random()
    st = load_state()
    need, day, week = quota(st, settings, today)
    log(f"Bugün {day}, bu hafta {week} klip yüklenmiş. Hedef: günde {settings.get('auto_per_day')}, haftada {settings.get('auto_week_cap')}. Şimdi yüklenecek: {need}.")
    if need <= 0:
        return {"uploaded": 0, "need": 0}
    videos = list_videos(settings.get("auto_channel", ""), float(settings.get("auto_min_sec", 180)))
    order, n_excl = pick_videos(videos, st, settings, need, rng)
    log(f"Kanalda {len(videos)} uzun video, {n_excl} tanesi hariç tutuldu.")
    if not order:
        raise RuntimeError("Kullanılabilir video yok (hepsi hariç tutulmuş ya da kanal boş).")
    if dry:
        for v in order[:need]:
            log(f"[deneme] seçilecek: {v['title']} ({v['id']})")
        return {"uploaded": 0, "need": need, "would": [v["id"] for v in order[:need]]}
    done, tries, failures = [], 0, []
    with _Lock():
        for v in order:
            if len(done) >= need or tries >= need + 4:
                break
            tries += 1
            log(f"Video: {v['title']} ({v['id']})")
            try:
                r = make_one(v, settings, st, rng)
            except Skip as e:
                log(f"  atlandı: {e}")
                st["done"][v["id"]] = {"title": v["title"], "date": today.isoformat()}
                save_state(st)
                continue
            except youtube_api.AuthError as e:
                log(f"  YouTUBE GİRİŞİ: {e}")
                toast("Klip Atölyesi: YouTube girişi gerekli", str(e)[:200])
                raise
            except Exception as e:
                log(f"  hata: {e.__class__.__name__}: {e}")
                log(traceback.format_exc(limit=3))
                failures.append(str(e)[:120])
                continue
            st["done"][v["id"]] = {"title": v["title"], "date": today.isoformat()}
            st["used"].setdefault(v["id"], []).append(r["range"])
            st["uploads"].append({"date": today.isoformat(), "yt_id": r["yt_id"], "title": r["title"], "source_id": v["id"],
                                  "source_title": v["title"], "file": r["file"]})
            done.append(r)
            save_state(st)
            log(f"  yüklendi (özel): {r['title']} -> https://studio.youtube.com/video/{r['yt_id']}/edit")
        write_report(st)
    day, week = counts(st, today)
    cap = int(settings.get("auto_week_cap", 14))
    wk = _week_key(today)
    if (today.weekday() == 6 or week >= cap) and st.get("notified_week") != wk and week:
        toast("Klip Atölyesi", f"Bu hafta {week} klip YouTube'a özel olarak yüklendi. Studio'dan izleyip planlayabilirsin.")
        st["notified_week"] = wk
        save_state(st)
    elif not done:
        toast("Klip Atölyesi", "Bugün klip yüklenemedi: " + (failures[0] if failures else "uygun video çıkmadı") + ". Ayrıntı: veri\\auto\\log.txt")
    return {"uploaded": len(done), "need": need, "failures": failures}


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    os.environ.setdefault("PYTHONUTF8", "1")
    try:
        if "--giris" in argv:
            name = youtube_api.login()
            print(f"Giriş tamam. Bağlanan YouTube kanalı: {name or '(adı okunamadı)'}")
            print("Bu doğru kanal değilse veri\\youtube\\token.json dosyasını sil ve tekrar dene.")
            return 0
        if "--durum" in argv:
            st = load_state()
            day, week = counts(st, dt.date.today())
            print(f"Bugün {day}, bu hafta {week} klip yüklendi. Toplam {len(st['uploads'])}. Rapor: {_dir() / 'rapor.txt'}")
            return 0
        res = run(dry="--deneme" in argv)
        log(f"Bitti: {res}")
        return 0
    except youtube_api.AuthError as e:
        print(str(e))
        return 2
    except Exception as e:
        log(f"HATA: {e.__class__.__name__}: {e}")
        if "--deneme" not in argv:
            toast("Klip Atölyesi: otomatik mod durdu", str(e)[:200])
        return 1


if __name__ == "__main__":
    sys.exit(main())
