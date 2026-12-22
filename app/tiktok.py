"""The TikTok folder: approved shorts copied under numbered names, with their captions ready to paste.

TikTok's posting API is not open to a private upload tool, so the user drags the files into TikTok Studio and
picks the time there. Nothing here talks to TikTok. Files are only ever COPIED: nothing is moved or deleted."""
import datetime as dt
import os
import re
import shutil
import threading

from . import config
from .auto import _dir, load_state, log, parse_slots
from .common import read_json, write_json

_LOCK = threading.Lock()          # the button and a running "publish" job may both ask for an export
_BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
LIST_NAME = "00 - PAYLASIM LISTESI.txt"


def folder(settings):
    return config.out_dir_for("TikTok", settings)


def _load():
    items = read_json(_dir() / "tiktok.json", None)
    return items if isinstance(items, list) else []


def _key(path):
    return os.path.normcase(os.path.abspath(str(path)))


def approved(st):
    """The shorts the user said yes to: already sent to YouTube from the approval screen, or approved and waiting."""
    out = [u for u in st["uploads"] if u.get("approved")]
    return out + [i for i in st["review"] if i.get("status") == "onay"]


def _safe(title):
    text = " ".join(_BAD.sub(" ", title or "").split())[:60].strip(" .")
    return text or "klip"


def _start(settings, today):
    try:
        day = dt.date.fromisoformat(str(settings.get("tiktok_start", "")))
    except ValueError:
        day = today
    return max(day, today)


def next_time(settings, taken, now):
    """The first posting time after everything already in the folder, at least an hour from now."""
    slots = parse_slots(settings.get("tiktok_slots", ""))
    if not slots:
        raise RuntimeError("TikTok paylaşım saatleri boş (örnek: 19:00, 22:00).")
    last = max(taken) if taken else None
    day = _start(settings, now.date())
    if last:
        day = max(day, last.date())
    for d in range(3):
        for h, m in slots:
            t = dt.datetime.combine(day + dt.timedelta(days=d), dt.time(h, m))
            if t >= now + dt.timedelta(hours=1) and (not last or t > last):
                return t
    raise RuntimeError("Boş TikTok saati bulunamadı.")


def _write_list(dest, items):
    lines = ["TikTok paylaşım listesi (dosyayı TikTok Studio'ya sürükle, açıklamayı yapıştır, tarih ve saati seç)", ""]
    for i in items:
        when = dt.datetime.fromisoformat(i["when"])
        lines += [f"---------- {i['n']:03d}   {when:%d.%m.%Y}  saat {when:%H:%M}", f"Dosya: {i['name']}", "",
                  i["caption"], ""]
    with open(dest / LIST_NAME, "w", encoding="utf-8-sig", newline="\r\n") as f:     # for Notepad
        f.write("\n".join(lines))


def export(settings=None, now=None):
    """Copy every approved short that is not in the folder yet. A short is only ever copied once, also after the
    user has posted it and taken it out of the folder."""
    settings = settings or config.load_settings()
    now = now or dt.datetime.now()
    with _LOCK:
        items = _load()
        seen = {i["key"] for i in items}
        todo = [u for u in approved(load_state()) if u.get("file") and _key(u["file"]) not in seen]
        dest = folder(settings)
        added, missing = 0, []
        for u in todo:
            key = _key(u["file"])
            if key in seen:
                continue
            title = u.get("title") or "klip"
            if not os.path.isfile(u["file"]):
                missing.append(title)
                continue
            taken = [dt.datetime.fromisoformat(i["when"]) for i in items]
            when = next_time(settings, taken, now)
            n = max((i["n"] for i in items), default=0) + 1
            ext = os.path.splitext(u["file"])[1] or ".mp4"
            stem = f"{n:03d} - {when:%d.%m %H.%M} - {_safe(title)}"
            name, k = stem + ext, 2
            dest.mkdir(parents=True, exist_ok=True)
            while (dest / name).exists():                      # never write over something that is there
                name, k = f"{stem} ({k}){ext}", k + 1
            part = dest / (name + ".part")
            shutil.copyfile(u["file"], part)
            os.replace(part, dest / name)
            caption = "\n\n".join(x for x in (title, (u.get("desc") or "").strip()) if x)
            items.append({"key": key, "n": n, "when": when.isoformat(timespec="minutes"), "name": name,
                          "title": title, "caption": caption})
            seen.add(key)
            write_json(_dir() / "tiktok.json", items)
            added += 1
        if added:
            _write_list(dest, items)
            log(f"TikTok klasörüne {added} klip kopyalandı: {dest}")
        return {"added": added, "total": len(items), "missing": missing, "folder": str(dest)}


def overview(settings, st=None):
    """What the app shows: the copies that are still in the folder, and how many approved ones are not there yet."""
    items = _load()
    seen = {i["key"] for i in items}
    dest = folder(settings)
    waiting = {_key(u["file"]) for u in approved(st or load_state()) if u.get("file")} - seen
    here = [{"n": i["n"], "when": i["when"], "name": i["name"], "title": i["title"], "caption": i["caption"]}
            for i in items if (dest / i["name"]).is_file()]
    return {"folder": str(dest), "waiting": len(waiting), "total": len(items), "items": here[:40]}
