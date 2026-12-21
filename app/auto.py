"""Automatic mode: every Sunday make a set of shorts from the user's own channel (each from a DIFFERENT video), render them,
add title/description/tags and upload them to YouTube as PRIVATE, so the user only has to watch and schedule them.

Started by the Windows task the app sets up itself (it wakes daily; only the unfinished weekly set is worked on), or by the
buttons in the app. Nothing is ever published.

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
import time
import traceback
import wave

from . import clips as clips_mod, config, gemini, media, project, transcribe, winsys, youtube_api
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
    st.setdefault("start", "")       # first Sunday of the schedule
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
    return sum(1 for u in st["uploads"] + st["pending"] if u.get("kind") == "haftalik" and u.get("period") == key)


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


def fetch(url, settings, progress=None, cancel=None):
    from . import ytdl
    return ytdl.download(url, progress or (lambda m, f: None), cancel or (lambda: False), settings)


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


def build_meta(c, source, sentences=(), upper=True):
    cp = c.get("copy") or {}
    title = pick_title(c, sentences)
    if upper:
        title = tr_upper(title)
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


def make_one(source, settings, st, rng, job=None):
    from . import server
    job = job or _Sub(None, 0, 1, "")
    t0 = time.time()
    job.update("video indiriliyor", 0.02)
    path = fetch(source["url"], settings, lambda m, f: job.update(m, 0.02 + 0.1 * f), job.cancelled)
    proj = project.open_project(str(path))
    if proj["duration"] < float(settings.get("auto_min_sec", 180)):
        raise Skip("video çok kısa")
    # the user's profile looks best with FULL-frame vertical crops, so never blurred padding
    s = dict(settings, min_len=settings.get("auto_min_len", 20), max_len=settings.get("auto_max_len", 45),
             clip_count=6, tag_auto=True, layout="crop", allow_pad=False)
    t1 = time.time()
    full = s.get("whisper_model")
    have_full = proj.get("transcript_sig") == project.transcript_sig(s)
    quick = settings.get("auto_whisper", "small")
    if quick and quick != full and not have_full:      # the whole vlog with the small model (much faster) ...
        s = dict(s, whisper_model=quick)
    server.do_analyze(job, proj, s)
    t2 = time.time()
    used = st["used"].get(source["id"], [])
    cands = [c for c in sorted(proj["clips"], key=lambda c: -c.get("score", 0)) if not _overlaps(c, used)]
    if not cands:
        raise Skip("uygun klip çıkmadı")
    c = cands[0]
    for k in ("layout", "allow_pad"):                       # an AI/clip-level override must not bring the blur back
        (c.get("ov") or {}).pop(k, None)
    ids = {c["id"]}
    if s.get("whisper_model") != full:                 # ... and only the chosen seconds with the accurate one
        try:
            refine(proj, c, s, full, job)
        except Cancelled:
            raise
        except Exception as e:                        # better rough captions than no clip
            log(f"  altyazı yeniden yazılamadı ({e.__class__.__name__}: {str(e)[:120]}), ilk yazım kullanıldı")
    t3 = time.time()
    server.do_render(job, proj, s, ids)
    server.make_tags(proj, ids, s)
    out = server._out_dir(proj, s) / c["versions"][-1]["file"]
    try:
        sents = _clip_sentences(proj, c, s)
    except Exception:
        sents = []
    title, desc, tags = build_meta(c, source, sents, upper=s.get("title_upper", True))
    took = " · ".join(f"{name} {_dur(sec)}" for name, sec in
                      (("indirme", t1 - t0), ("seçme", t2 - t1), ("altyazı", t3 - t2), ("video", time.time() - t3)))
    log(f"  süre: {took}")
    return {"took": took, "file": str(out), "title": title, "desc": desc, "tags": tags, "range": [c["start"], c["end"]],
            "source_id": source["id"], "source_title": source["title"]}


def _dur(sec):
    return f"{sec / 60:.1f} dk" if sec >= 90 else f"{int(round(sec))} sn"


def refine(proj, c, s, model, job=None):
    """Transcribe just the chosen seconds again with the accurate model, so captions and title are right."""
    d = project.proj_dir(proj)
    tr = project.load_transcript(proj)
    a, b = max(0.0, c["start"] - 2.0), min(float(proj["duration"]), c["end"] + 2.0)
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
        job.update("altyazı düzgün modelle yazılıyor", 0.5)
    new = transcribe.transcribe(part, b - a, dict(s, whisper_model=model),
                                lambda m, f: None, job.cancelled if job else (lambda: False))
    words = [{"w": w["w"], "s": round(w["s"] + a, 3), "e": round(w["e"] + a, 3)}
             for seg in new["segments"] for w in seg["words"]]
    if not words:
        return
    mid = lambda w: (w["s"] + w["e"]) / 2
    segs = []
    for seg in tr["segments"]:                       # drop the rough words of this window, keep the rest
        keep = [w for w in seg["words"] if not a <= mid(w) <= b]
        if keep:
            segs.append(dict(seg, words=keep, start=keep[0]["s"], end=keep[-1]["e"],
                             text=" ".join(w["w"] for w in keep)))
    segs.append({"start": words[0]["s"], "end": words[-1]["e"], "text": " ".join(w["w"] for w in words), "words": words})
    segs.sort(key=lambda x: x["start"])
    project.save_transcript(proj, dict(tr, segments=segs), proj["transcript_sig"])
    for w in words:                                  # never start or stop in the middle of a word
        if w["s"] < c["start"] < w["e"]:
            c["start"] = round(max(0.0, w["s"] - 0.05), 3)
        if w["s"] < c["end"] < w["e"]:
            c["end"] = round(min(float(proj["duration"]), w["e"] + 0.1), 3)
    c.pop("text_override", None)                     # it was built from the rough words
    said = " ".join(w["w"] for w in words if c["start"] <= mid(w) <= c["end"])
    if gemini.ai_ready(s):
        if s.get("ai_fix_text", True):
            try:
                c["text_override"] = clips_mod.fix_texts(s, [{"id": 0, "text": project.clip_text(proj, c, s)}])[0]
            except Exception:
                c.pop("text_override", None)
    else:                                            # the free picker took title/hook from the rough words
        first = next((x for x in re.split(r"(?<=[.!?…])\s+", said) if len(x.split()) >= 2), said)
        c["title"] = " ".join(first.split()[:7]).strip(" .,;:")
        c["hook"], c["description"] = "", ""


def send(item, st, today):
    """Upload one rendered short (private) and book it."""
    yt_id = youtube_api.upload(item["file"], item["title"], item["desc"], item["tags"])
    st["uploads"].append({"date": today.isoformat(), "yt_id": yt_id, "title": item["title"], "source_id": item["source_id"],
                          "source_title": item["source_title"], "file": item["file"], "kind": item.get("kind", "elle"),
                          "period": item.get("period", ""), "took": item.get("took", "")})
    log(f"  yüklendi (özel): {item['title']} -> https://studio.youtube.com/video/{yt_id}/edit")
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
    lines = ["Otomatik yüklenen kısa videolar (hepsi ÖZEL; Studio > İçerik > Shorts'tan planla)", ""]
    for u in list(reversed(st["uploads"]))[:60]:
        lines.append(f"{u['date']}  {u['title']}\n    kaynak: {u['source_title']}\n    https://studio.youtube.com/video/{u['yt_id']}/edit")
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
    if not dry:
        youtube_api.access_token()                       # signed in? find out before hours of work
        youtube_api.check_channel(settings.get("auto_channel", ""))
    with _Lock() as lock:
        st = load_state()
        done, failures, stopped = [], [], None
        winsys.keep_awake(True)
        try:
            # 1) shorts that are already rendered and only need uploading
            for item in list(st["pending"]):
                if dry:
                    break
                if not os.path.isfile(item["file"]):
                    st["pending"].remove(item)
                    continue
                try:
                    send(item, st, today)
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
                    item = make_one(v, settings, st, rng, sub)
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
                item.update(kind=kind, period=period)
                st["done"][v["id"]] = {"title": v["title"], "date": today.isoformat()}
                st["used"].setdefault(v["id"], []).append(item["range"])
                made += 1
                sub.update("YouTube'a yükleniyor (özel)", 0.97)
                try:
                    send(item, st, today)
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
            write_report(st)
        return _finish(st, done, failures, stopped, need, kind)


def _finish(st, done, failures, stopped, need, kind):
    n = len(done)
    if stopped:
        toast("Klip Atölyesi", f"{n} klip yüklendi; YouTube günlük sınırı doldu, kalanlar sonraki çalışmada yüklenecek.")
    elif n:
        toast("Klip Atölyesi", f"{n} klip YouTube'a özel olarak yüklendi. Studio'dan izleyip planlayabilirsin.")
    else:
        toast("Klip Atölyesi", "Klip yüklenemedi: " + (failures[0] if failures else "uygun video çıkmadı"))
    log(f"Bitti: {n} yüklendi, bekleyen {len(st['pending'])}.")
    return {"uploaded": n, "need": need, "failures": failures, "limit": stopped, "waiting": len(st["pending"])}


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
    return dict(yt, on=bool(task.get("on")), time=task.get("time") or settings.get("auto_time"),
                next_run=next_run, pending=len(st["pending"]),
                uploads=[{k: u.get(k) for k in ("date", "title", "yt_id", "source_title", "took")} for u in list(reversed(st["uploads"]))[:30]])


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
