"""Upload plan: mixes ready clips from DIFFERENT source videos and spreads them over days (no bulk dumping)."""
import datetime as dt
from pathlib import Path

from . import config
from .common import read_json, safe_name
from .tags import tags_len

SLOTS = {1: ["19:30"], 2: ["13:00", "20:00"], 3: ["12:00", "17:00", "21:00"]}


def _ready_clips(settings):
    """[{src, order, file, title, description, hook, cover_at, score}] for every project that has finished files."""
    groups = []
    root = Path(config.DATA)
    if not root.is_dir():
        return groups
    for pj in sorted(root.glob("*/project.json")):
        proj = read_json(pj)
        if not proj:
            continue
        out = config.out_dir_for(safe_name(proj.get("name", "")), settings)
        items = []
        for c in proj.get("clips", []):
            vers = [v for v in (c.get("versions") or []) if (out / v["file"]).is_file()]
            if not vers:
                continue
            v = max(vers, key=lambda x: x.get("ver", 1))
            items.append({"src": proj.get("name", ""), "file": str(out / v["file"]), "title": c.get("title", ""),
                          "description": c.get("description", ""), "hook": c.get("hook", ""),
                          "cover_at": c.get("cover_at"), "score": c.get("score", 5), "tags": list(c.get("tags") or [])})
        if items:
            items.sort(key=lambda x: -(x["score"] or 0))
            groups.append(items)
    return groups


def build(settings, per_day=1, start=None):
    """Round-robin across source videos (best clip of each video first), then assign date/time slots."""
    per_day = max(1, min(3, int(per_day or 1)))
    groups = _ready_clips(settings)
    queue = []
    while groups:
        for g in groups:
            queue.append(g.pop(0))
        groups = [g for g in groups if g]
    day = start or (dt.date.today() + dt.timedelta(days=1))
    slots = SLOTS[per_day]
    rows = []
    for k, q in enumerate(queue):
        d = day + dt.timedelta(days=k // per_day)
        rows.append({**q, "date": d.isoformat(), "time": slots[k % per_day]})
    return rows


def as_text(rows, per_day):
    if not rows:
        return "Hazır klip yok. Önce klipleri oluştur."
    lines = [f"YÜKLEME PLANI — günde {per_day} Short, farklı videolardan karışık sırayla", ""]
    for n, r in enumerate(rows, 1):
        lines.append(f"{n}. {r['date']} {r['time']}  |  {Path(r['file']).name}")
        lines.append(f"   Başlık: {r['title']}")
        if r["description"]:
            lines.append(f"   Açıklama: {r['description']}")
        if r.get("tags"):
            lines.append(f"   Etiketler ({tags_len(r['tags'])}/500): " + ", ".join(r["tags"]))
        if r["hook"]:
            lines.append(f"   Ekranda giriş yazısı önerisi: {r['hook']}")
        if r["cover_at"] is not None:
            lines.append(f"   Kapak karesi önerisi: videodaki {r['cover_at']} sn")
        lines.append(f"   Kaynak video: {r['src']}")
        lines.append("")
    lines.append("Saatler sadece aralık verir; Studio > Analytics > Audience'ta izleyicilerinin aktif olduğu saatlere göre değiştir.")
    return "\n".join(lines)
