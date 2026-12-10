"""Download a YouTube link (or any link yt-dlp understands) into the data folder."""
import re
from pathlib import Path

from . import config, media
from .common import Cancelled, safe_name

_URL_RE = re.compile(r"^(https?://|www\.|m\.youtube\.com/|youtube\.com/|youtu\.be/)", re.I)

FORMAT = ("bv*[height<=?1080][ext=mp4]+ba[ext=m4a]/b[height<=?1080][ext=mp4]/"
          "bv*[height<=?1080]+ba/b[height<=?1080]/b")


def clean_url(s):
    return str(s or "").strip().strip('"').strip("'").strip()


def looks_like_url(s):
    return bool(_URL_RE.match(clean_url(s)))


def normalize_url(s):
    s = clean_url(s)
    return s if re.match(r"^https?://", s, re.I) else "https://" + s


def _js_runtimes():
    """Newer YouTube needs a JavaScript runtime; the pip package 'deno' ships one."""
    try:
        import deno
        return {"deno": {"path": str(deno.find_deno_bin())}}
    except Exception:
        return None


BROWSERS = ("chrome", "edge", "firefox", "brave")      # tried quickly one by one; newer Chrome/Edge often lock their cookies
_REMEMBER = {}                                          # the cookie source that worked last time
COOKIE_NAMES = ("cookies.txt", "www.youtube.com_cookies.txt", "youtube.com_cookies.txt")


def _is_bot(e):
    low = str(e).lower()
    return "not a bot" in low or "sign in to confirm" in low


def _found_cookie_files():
    """cookies.txt the user exported (browser extension): in the app's data folder, or in Downloads by exact name."""
    out = []
    for d in (config.DATA, Path.home() / "Downloads"):
        for n in COOKIE_NAMES:
            f = d / n
            try:
                if f.is_file() and f.stat().st_size > 20:
                    out.append(f)
            except OSError:
                pass
    out.sort(key=lambda f: f.stat().st_mtime, reverse=True)      # newest export first
    return out


def _cookie_candidates(settings):
    """Where to take YouTube sign-in cookies from after a bot check: [(label, yt-dlp options)]."""
    s = settings or {}
    mode = str(s.get("yt_cookies") or "auto")
    if mode == "off":
        return []
    out, seen = [], set()
    f = str(s.get("yt_cookie_file") or "").strip().strip('"')
    files = ([Path(f)] if f else []) + _found_cookie_files()
    for x in files:
        if str(x) not in seen:
            seen.add(str(x))
            out.append(("cookies.txt", {"cookiefile": str(x)}))
    if mode == "auto":
        out += [(b.capitalize(), {"cookiesfrombrowser": (b,)}) for b in BROWSERS]
    elif mode in BROWSERS:
        out.append((mode.capitalize(), {"cookiesfrombrowser": (mode,)}))
    return out


def _friendly_bot(tried, off):
    if off:
        return ("YouTube bot kontrolü istedi. Ayarlar > YouTube indirme bölümünden çerez seçeneğini "
                "“Otomatik” yapıp tekrar dene. Olmazsa videoyu YouTube Studio'dan indirip “Video seç” ile ver.")
    return ("YouTube bot kontrolü istedi; tarayıcı çerezleri okunamadı"
            + (f" (denenen: {', '.join(tried)})" if tried else "")
            + ". En kolayı: videoyu YouTube Studio'dan indirip “Video seç” ile ver. Ya da Ayarlar > YouTube "
              "indirme bölümündeki adımlarla bir cookies.txt dosyası ver.")


def _extract(yt_dlp, url, base, settings, progress):
    """-> (info, extra options). First without cookies; on a bot check, with the user's browser cookies."""
    plan = [_REMEMBER["c"]] if _REMEMBER.get("c") else [("", {})]
    added, tried, i = False, [], 0
    while i < len(plan):
        label, extra = plan[i]
        i += 1
        if label and i > 1:
            progress(f"YouTube bot kontrolü istedi; {label} çerezleriyle deniyorum...", 0.0)
        try:
            with yt_dlp.YoutubeDL(dict(base, **extra)) as ydl:
                info = ydl.extract_info(url, download=False)
            if extra:
                _REMEMBER["c"] = (label, extra)
            return info, extra
        except Exception as e:
            if extra:
                tried.append(label)
                if _REMEMBER.get("c") == (label, extra):
                    _REMEMBER.pop("c", None)
            elif not _is_bot(e):
                raise RuntimeError(_friendly(e))
            if not added:                                   # a bot check (or a stale cookie source): add the rest
                added = True
                plan += [c for c in _cookie_candidates(settings) if c not in plan]
                if len(plan) == 1 and not extra:
                    raise RuntimeError(_friendly_bot([], True))
    raise RuntimeError(_friendly_bot(tried, False))


def _friendly(e):
    t = re.sub(r"\x1b\[[0-9;]*m", "", str(e)).replace("ERROR: ", "").strip()
    low = t.lower()
    if "not a bot" in low or "sign in to confirm" in low:
        return _friendly_bot([], False)
    if "private video" in low:
        return "Bu video gizli (private); indirilemez. Videoyu bilgisayara indirip dosya olarak ver."
    if "age" in low and ("restrict" in low or "confirm your age" in low):
        return "Bu video yaş kısıtlamalı olduğu için indirilemedi. Dosya olarak verebilirsin."
    if "video unavailable" in low or "not available" in low or "has been removed" in low or "http error 404" in low:
        return "Video bulunamadı ya da bu ülkeden/hesaptan erişilemiyor. Bağlantıyı kontrol et."
    if "is not a valid url" in low or "unsupported url" in low:
        return "Bu bağlantı bir video bağlantısı gibi görünmüyor. YouTube video linkini yapıştır."
    if any(k in low for k in ("getaddrinfo", "timed out", "network is unreachable", "connection reset",
                              "name or service not known", "temporary failure", "failed to establish",
                              "connection refused", "ssl", "transporterror")):
        return "İnternete bağlanılamadı. Bağlantını kontrol edip tekrar dene."
    return ("Video indirilemedi: " + t[:220] + "  (YouTube sık değişir; 'guncelle.bat' dosyasına çift "
            "tıklayıp tekrar dene.)")


def download(url, progress, cancel, settings=None):
    """Returns the path of the downloaded .mp4. progress(msg, frac) -> None, cancel() -> bool."""
    try:
        import yt_dlp
        from yt_dlp.utils import DownloadCancelled
    except ImportError:
        raise RuntimeError("YouTube indirme bileşeni kurulu değil. kur.bat dosyasına yeniden çift tıkla.")

    root = config.DATA / "indirilenler"
    root.mkdir(parents=True, exist_ok=True)
    base = {"quiet": True, "noplaylist": True, "noprogress": True, "retries": 5, "socket_timeout": 30,
            "windowsfilenames": True, "ffmpeg_location": media.ff(), "format": FORMAT,
            "merge_output_format": "mp4"}
    js = _js_runtimes()
    if js:
        base["js_runtimes"] = js

    progress("Video bilgisi alınıyor...", 0.0)
    try:
        info, cookie_opts = _extract(yt_dlp, url, base, settings, progress)
    except RuntimeError:
        raise
    except Exception as e:
        raise RuntimeError(_friendly(e))
    if cancel():
        raise Cancelled()
    if not info:
        raise RuntimeError("Bağlantıdan video bilgisi alınamadı.")
    if info.get("_type") in ("playlist", "multi_video"):
        entries = [x for x in (info.get("entries") or []) if x]
        if len(entries) != 1:
            raise RuntimeError("Bu bir oynatma listesi ya da kanal bağlantısı. Tek bir videonun linkini ver.")
        info = entries[0]
    if info.get("is_live") or info.get("live_status") in ("is_live", "is_upcoming"):
        raise RuntimeError("Canlı yayın ya da henüz başlamamış video indirilemez.")

    vid = safe_name(str(info.get("id") or "video"))[:40] or "video"
    name = (safe_name(str(info.get("title") or "")).strip()[:80].strip(" .") or vid)
    folder = root / vid
    target = folder / f"{name}.mp4"
    if target.is_file() and target.stat().st_size > 0:
        progress("Bu video daha önce indirilmiş.", 1.0)
        return target

    seen = {}

    def hook(d):
        if cancel():
            raise DownloadCancelled()
        if d.get("status") != "downloading":
            return
        key = (d.get("info_dict") or {}).get("format_id") or d.get("filename")
        seen[key] = (d.get("downloaded_bytes") or 0,
                     d.get("total_bytes") or d.get("total_bytes_estimate") or 0)
        done = sum(a for a, _ in seen.values())
        total = sum(b for _, b in seen.values())
        frac = min(0.97, done / total) if total else 0.0
        sp = d.get("speed")
        extra = f" · {sp / 1e6:.1f} MB/sn" if sp else ""
        progress(f"YouTube'dan indiriliyor... %{int(frac * 100)}{extra}", frac)

    def pp_hook(d):
        if d.get("status") == "started":
            progress("Görüntü ve ses birleştiriliyor...", 0.98)

    opts = dict(base, **cookie_opts, outtmpl=str(folder / (name + ".%(ext)s")), progress_hooks=[hook],
                postprocessor_hooks=[pp_hook])
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.download([info.get("webpage_url") or url])
    except DownloadCancelled:
        raise Cancelled()
    except Exception as e:
        if cancel():
            raise Cancelled()
        raise RuntimeError(_friendly(e))

    if not (target.is_file() and target.stat().st_size > 0):
        files = sorted(folder.glob(f"{name}.*"), key=lambda p: p.stat().st_size, reverse=True)
        files = [p for p in files if p.suffix.lower() in (".mp4", ".mkv", ".webm", ".mov")]
        if not files:
            raise RuntimeError("İndirme bitti ama video dosyası bulunamadı.")
        target = files[0]
    return target
