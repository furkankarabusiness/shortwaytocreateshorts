"""How the channel's Shorts are doing. Read from YouTube (read only) when the app is open and by the daily task, kept in
veri/auto/izlenme.json, and turned into what the clip picker should look for."""
import datetime as dt
import re

from . import config, youtube_api
from .common import read_json, write_json

FRESH = 10 * 60                                    # seconds: the open page may ask as often as it likes


def _file():
    d = config.DATA / "auto"
    d.mkdir(parents=True, exist_ok=True)
    return d / "izlenme.json"


def load():
    d = read_json(_file(), None)
    d = d if isinstance(d, dict) else {}
    d.setdefault("at", 0)
    d.setdefault("shorts", [])                     # newest numbers, most watched first
    d.setdefault("days", {})                       # video id -> {date: views}, one number a day
    return d


def seconds(text):
    m = re.fullmatch(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", text or "")
    return sum(int(x or 0) * k for x, k in zip(m.groups(), (3600, 60, 1))) if m else 0


def refresh(now=None, force=False):
    """-> the stored numbers, asked again when they are older than FRESH. Never raises: old numbers are better than none."""
    now = now or dt.datetime.now(dt.timezone.utc)
    d = load()
    if not force and now.timestamp() - d["at"] < FRESH:
        return d
    try:
        items = youtube_api.recent_uploads(200)
    except Exception as e:
        d["error"] = str(e)[:160]
        return d
    rows = []
    for v in items:
        sn, st = v.get("snippet") or {}, v.get("statistics") or {}
        length = seconds((v.get("contentDetails") or {}).get("duration"))
        if (v.get("status") or {}).get("privacyStatus") != "public" or not 0 < length <= 180:
            continue
        try:
            age = (now - dt.datetime.fromisoformat(sn.get("publishedAt", "").replace("Z", "+00:00"))).total_seconds() / 86400
        except ValueError:
            continue
        rows.append({"id": v.get("id"), "title": sn.get("title", ""), "views": int(st.get("viewCount") or 0),
                     "likes": int(st.get("likeCount") or 0), "age": round(age, 1), "sec": length})
    rows.sort(key=lambda r: (-r["views"], r["age"]))
    today = now.astimezone().date().isoformat()
    for r in rows:
        days = d["days"].setdefault(r["id"], {})
        before = [v for k, v in sorted(days.items()) if k < today]
        r["new"] = max(0, r["views"] - before[-1]) if before else 0       # since the last day we looked
        days[today] = r["views"]
        d["days"][r["id"]] = dict(sorted(days.items())[-60:])
    d.update(at=now.timestamp(), shorts=rows)
    d.pop("error", None)
    write_json(_file(), d)
    return d


def ranked(d):
    """Best first, fair to new ones: a Short of two days is not weak because it has fewer views than one of a month."""
    old = [r for r in d.get("shorts") or [] if r["age"] >= 2]
    return sorted(old, key=lambda r: -(r["views"] + 2 * r["likes"]) / min(14.0, max(3.0, r["age"])) ** 0.5)


def lesson_input(d, n=5):
    """(best, weakest): what the picker learns from; nothing until there are enough Shorts to compare."""
    r = ranked(d)
    return (r[:n], r[-n:] if len(r) >= 3 * n else []) if len(r) >= 3 else (r, [])
