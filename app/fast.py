"""Fast path of the automatic mode: find the moment in YouTube's own captions, then download only that part of the video.
The part is transcribed again with the accurate model, so these rough captions are never shown."""
import json
import re

from . import config, media, ytdl
from .common import Cancelled, safe_name

PAD_BEFORE, PAD_AFTER = 12.0, 15.0
_END = re.compile(r"[.?!…]+[\"'”’)\]]*$")


class NoCaptions(Exception):
    """No usable fast path for this video: the old way (whole video) is used instead."""


def _base():
    base = {"quiet": True, "noplaylist": True, "noprogress": True, "retries": 5, "socket_timeout": 30,
            "windowsfilenames": True, "ffmpeg_location": media.ff(), "format": ytdl.FORMAT, "merge_output_format": "mp4"}
    js = ytdl._js_runtimes()
    if js:
        base["js_runtimes"] = js
    return base


def _track(info, lang):
    """Address of the json3 caption file: the creator's own subtitles first, then YouTube's automatic ones."""
    lang = "tr" if lang in ("", "auto", None) else lang
    for table, key in (("subtitles", lang), ("automatic_captions", lang + "-orig"), ("automatic_captions", lang)):
        for f in (info.get(table) or {}).get(key) or []:
            if f.get("ext") == "json3" and f.get("url"):
                return f["url"]
    return None


def parse_json3(data):
    """YouTube's caption JSON -> transcript segments with word times (the same shape as our own transcripts)."""
    lines = []
    for ev in data.get("events") or []:
        t0, dur = (ev.get("tStartMs") or 0) / 1000.0, (ev.get("dDurationMs") or 0) / 1000.0
        words = []
        for sg in ev.get("segs") or []:
            parts = (sg.get("utf8") or "").replace("\n", " ").split()
            if not parts or (parts[0].startswith("[") and parts[-1].endswith("]")):      # [Müzik], [Alkış]
                continue
            at = t0 + (sg.get("tOffsetMs") or 0) / 1000.0
            step = dur / len(parts) if len(parts) > 1 and dur else 0.0                  # hand-made subtitle line
            words += [[w, at + i * step] for i, w in enumerate(parts)]
        if words:
            lines.append(words)
    flat = [w for line in lines for w in line]
    out, k = [], 0
    for line in lines:
        seg = []
        for w, at in line:
            nxt = flat[k + 1][1] if k + 1 < len(flat) else at + 1.0
            end = max(at + 0.05, min(nxt, at + 0.25 + 0.07 * len(w)))              # so that pauses stay visible
            seg.append({"w": w, "s": round(at, 3), "e": round(end, 3)})
            k += 1
        if not _END.search(seg[-1]["w"]):                  # captions have no punctuation: a line end is a soft sentence end
            seg[-1]["w"] += "."
        out.append({"start": seg[0]["s"], "end": seg[-1]["e"], "text": " ".join(x["w"] for x in seg), "words": seg})
    return out


def captions(url, settings, progress=None):
    """-> {id, title, duration, url, segments, extra}. Nothing of the video itself is downloaded."""
    try:
        import yt_dlp
    except ImportError:
        raise NoCaptions("YouTube bileşeni yok")
    info, extra = ytdl._extract(yt_dlp, url, _base(), settings, progress or (lambda m, f: None))
    if not info:
        raise NoCaptions("video bilgisi alınamadı")
    track = _track(info, settings.get("language"))
    if not track:
        raise NoCaptions("YouTube altyazısı yok")
    try:
        with yt_dlp.YoutubeDL(dict(_base(), **extra)) as ydl:
            data = json.loads(ydl.urlopen(track).read().decode("utf-8"))
    except Exception as e:
        raise NoCaptions(f"altyazı indirilemedi: {e.__class__.__name__}")
    segments = parse_json3(data)
    if len(segments) < 5:
        raise NoCaptions("altyazı çok kısa")
    duration = float(info.get("duration") or segments[-1]["end"])
    return {"id": str(info.get("id") or "video"), "title": str(info.get("title") or ""), "duration": duration,
            "url": info.get("webpage_url") or url, "segments": segments, "extra": extra}


def section(meta, a, b, cancel=None):
    """Download only seconds a..b of the video (exact cut, high quality). -> path of the .mp4"""
    import yt_dlp
    from yt_dlp.utils import download_range_func
    vid = safe_name(meta["id"])[:40] or "video"
    name = (safe_name(meta["title"]).strip()[:70].strip(" .") or vid) + f" ({int(a)}sn)"
    folder = config.DATA / "indirilenler" / vid
    target = folder / f"{name}.mp4"
    if target.is_file() and target.stat().st_size > 0:
        return target
    opts = dict(_base(), **(meta.get("extra") or {}))
    opts.update(outtmpl=str(folder / (name.replace("%", "%%") + ".%(ext)s")),
                download_ranges=download_range_func(None, [(float(a), float(b))]), force_keyframes_at_cuts=True,
                external_downloader_args={"ffmpeg_o": ["-c:v", "libx264", "-crf", "16", "-preset", "veryfast",
                                                       "-c:a", "aac", "-b:a", "192k"]})
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.download([meta["url"]])
    if cancel and cancel():
        raise Cancelled()
    if not (target.is_file() and target.stat().st_size > 0):
        raise NoCaptions("video parçası indirilemedi")
    return target
