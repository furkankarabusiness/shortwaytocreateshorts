import os
import shutil
import threading
from pathlib import Path

from .common import read_json, write_json

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "app"
FONT_DIR = APP / "fonts"
MODEL_DIR = APP / "models"
WEB_DIR = APP / "web"


def _user_dir():
    """Settings, API key and caches live here, NOT in the program folder, so a new zip never loses them."""
    env = os.environ.get("KLIP_HOME")
    if env:
        return Path(env)
    if os.name == "nt":
        return Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming")) / "KlipAtolyesi"
    return Path.home() / ".klip-atolyesi"


def _default_out():
    videos = Path.home() / "Videos"
    return (videos if videos.is_dir() else Path.home()) / "Klipler"


USER = _user_dir()
DATA = USER / "veri"
SETTINGS_FILE = USER / "ayarlar.json"
OUT_DEFAULT = _default_out()


def _migrate():
    """First run of a new folder: carry over settings (and the Gemini key) from an older copy."""
    try:
        USER.mkdir(parents=True, exist_ok=True)
        if SETTINGS_FILE.exists():
            return
        cands = [ROOT / "ayarlar.json"]
        try:
            cands += list(ROOT.parent.glob("KlipAtolyesi*/ayarlar.json"))
            cands += list(ROOT.parent.glob("*/KlipAtolyesi*/ayarlar.json"))
        except OSError:
            pass
        cands = [c for c in cands if c.is_file()]
        if cands:
            newest = max(cands, key=lambda c: c.stat().st_mtime)
            shutil.copyfile(newest, SETTINGS_FILE)
    except OSError:
        pass


# videos the user asked never to cut shorts from
DEFAULT_EXCLUDE = "DRIFT YARIŞMASINA GİTTİK\nbabişkolarla snapchat\nFİNAL HER ŞEYDEN ÖNEMLİDİR\nGECELER KARA TREN\nılgaz anadolu'nun, sen yüce bir dağısın\nKERIFORNICATION"


DEFAULT_TAG_FILL = ("vlog, günlük vlog, gunluk vlog, türk vlog, turk vlog, türkçe vlog, turkce vlog, shorts, youtube shorts, "
                    "shorts vlog, vlog shorts, kısa video, kisa video, türkçe shorts, turkce shorts, daily vlog, turkish vlog, "
                    "vlogger, günlük hayat, gunluk hayat, samimi vlog, komik anlar, doğal vlog, vlog türkçe, türk youtuber, "
                    "turk youtuber, keşfet, kesfet, chill vlog, hayattan kesitler, anı vlog, memories, türkçe kısa video, "
                    "komik video, kamera arkası, bir günüm, yeni vlog")


def _upgrade_settings():
    """One-time bumps so older saved choices do not keep the weaker speech model or the far-away framing."""
    try:
        data = read_json(SETTINGS_FILE, None)
        if isinstance(data, dict) and 4 <= data.get("_v", 0) < 5:       # v0.7.3: plain crop (no blur) is the default now
            data["_v"] = 5
            data["allow_pad"] = False
            write_json(SETTINGS_FILE, data)
        elif isinstance(data, dict) and data.get("_v", 0) < 4:
            v = data.get("_v", 0)
            if v < 2:
                data["whisper_model"] = "large-v3-turbo"
            data["_v"] = 5
            data.update(fps=60, crf=16, closeness="orta", allow_pad=False, use_ai=True)
            notes = str(data.get("notes", "")).strip()
            if v < 3 and "cümlem bitmeden" not in notes:       # keep the user's own notes, add the standing wishes
                notes = (notes + "\n" + DEFAULT_NOTES).strip()
            elif v >= 3:
                if OLD_FACE_NOTE in notes:                       # the old "stay a bit far" wish is replaced
                    notes = notes.replace(OLD_FACE_NOTE, FACE_NOTE)
                elif "sürekli ortada" not in notes:
                    notes = (notes + "\n" + FACE_NOTE).strip()
            data["notes"] = notes
            write_json(SETTINGS_FILE, data)
        data = read_json(SETTINGS_FILE, None)
        if isinstance(data, dict) and not data.get("_tg2"):               # v0.9.2: fixed tags live in YouTube's upload defaults
            data["_tg2"] = True
            if str(data.get("tag_seeds", "")).strip().lower() in ("", "shorts"):
                data["tag_seeds"] = ""
            write_json(SETTINGS_FILE, data)
        data = read_json(SETTINGS_FILE, None)
        if isinstance(data, dict) and not data.get("_ht"):                # v0.13: the on-screen title looked bad, off for all
            data["_ht"] = True
            data["auto_hook_title"] = "hic"
            write_json(SETTINGS_FILE, data)
        data = read_json(SETTINGS_FILE, None)
        if isinstance(data, dict) and not data.get("_solo"):              # v0.16: works alone every Sunday, one short a day
            data.update(_solo=True, auto_review=False, auto_batch=7, auto_hook_title="hic")
            if len(str(data.get("tag_fill", ""))) >= 290:              # was cut at 300 letters when it was saved
                have = [x.strip() for x in str(data["tag_fill"]).rsplit(",", 1)[0].split(",") if x.strip()]
                data["tag_fill"] = ", ".join(have + [x for x in DEFAULT_TAG_FILL.split(", ") if x not in have])
            for k in ("auto_teaser", "tiktok_start", "tiktok_slots"):
                data.pop(k, None)
            write_json(SETTINGS_FILE, data)
        data = read_json(SETTINGS_FILE, None)
        if isinstance(data, dict) and not data.get("_ax"):                # v0.11: add the excluded videos to a saved list
            data["_ax"] = True
            if "auto_exclude" in data:
                have = str(data["auto_exclude"]).strip()
                data["auto_exclude"] = "\n".join(x for x in [have] + [l for l in DEFAULT_EXCLUDE.split("\n") if l not in have] if x)
                write_json(SETTINGS_FILE, data)
    except Exception:
        pass


OLD_FACE_NOTE = ("Yüzüm hiçbir zaman çok yakın olmasın. İçerik yatay, bu yüzden yüzüm kadrajda biraz uzak dursun ama "
                 "abartı derecede uzak da olmasın.")
FACE_NOTE = ("Yüzüm hiçbir zaman çok yakın olmasın ama fazla uzak da durmasın: yüzüm kadrajın kabaca üçte birini "
             "kaplasın. Kamera yüzümü sürekli ortada tutsun (anahtar kareli, yumuşak takip). "
             "Yüz ve altyazı platformların üst ve alt arayüzüne girmesin.")
DEFAULT_NOTES = (
    FACE_NOTE + " Transkriptte cümlelerime dikkat et: cümlem bitmeden videoyu ya da "
    "klibi bitirme, anlamlı bir cümle tamamlanınca bitir. Samimi, komik ve en iyi anları yakala. "
    "Çıktı her zaman 60 fps ve yüksek kalitede olsun.")

_migrate()
_upgrade_settings()

# GitHub "kullanici/depo" adi; doluysa arac yeni surumleri oradan kendisi cekebilir
UPDATE_REPO = "furkankarabusiness/shortwaytocreateshorts"

OUT_W, OUT_H = 1080, 1920

DEFAULTS = {
    "gemini_key": "",
    "gemini_model": "gemini-flash-latest",
    "whisper_model": "large-v3-turbo",   # small | medium | large-v3-turbo
    "language": "tr",              # tr | en | auto
    "hints": "",                   # names / words for the transcription
    "fixes": "",                   # "yanlis=dogru" per line
    "clip_count": 6,
    "min_len": 20,
    "max_len": 60,
    "layout": "crop",              # crop | blur
    "closeness": "orta",           # uzak | orta | yakin : how big the face is in the vertical frame
    "dynamic_zoom": True,          # the window follows the face size (person walks closer/away) with a slow zoom
    "allow_pad": False,            # True: open space above/below/sides and fill it with a blurred background
    "tag_seeds": "",               # fixed tags added to every clip first; empty: YouTube's own upload defaults already add them
    "tag_general": "shorts, youtube shorts, keşfet, kısa video, shorts vlog, günlük vlog",   # broad tags for Shorts reach, added first
    "tag_fill": DEFAULT_TAG_FILL,  # general tags that top every clip up to about 500 characters
    "tag_reserved": "",            # tags YouTube Studio adds by default (counted in the 500 characters, never repeated)
    "tag_auto": True,              # make the YouTube tags as soon as a clip is ready
    "auto_channel": "https://www.youtube.com/@furkankaramemories",   # automatic mode: link of the user's own channel
    "auto_exclude": DEFAULT_EXCLUDE,   # automatic mode: videos never used (id, link or part of the title, one per line)
    "auto_whisper": "small",           # picks the moment fast; captions still use whisper_model
    "auto_fast": True,             # pick the moment from YouTube's captions and download only that part
    "auto_publish": False,         # True: plan the weekly set on the slots below (YouTube then publishes it at that time)
    "auto_slots": "07:00, 17:00",  # publishing times (this computer's clock)
    "auto_desc": "",               # description of every short; empty: copied from the channel's earlier uploads
    "auto_hashtags": "#vlog #günlükvlog #türkçevlog",   # last line of the description
    "auto_hook_title": "hic",      # big title on the first seconds: "hic" (user disliked it), "yarisi", "hep"
    "auto_review": False,          # True: keep new shorts on this computer until the user approves them in the app
    "loudnorm": True,              # bring every short to the same loudness
    "clip_whisper": "large-v3",    # automatic mode: only the chosen seconds, with the most accurate model
    "auto_batch": 7,               # automatic mode: shorts made every Sunday (one a day)
    "auto_time": "09:00",          # automatic mode: what time the computer starts working
    "auto_min_sec": 180,           # automatic mode: source videos shorter than this are ignored
    "auto_min_len": 20,            # automatic mode: Shorts sweet spot is roughly 20-40 s
    "auto_max_len": 45,
    "auto_gap_days": 14,           # automatic mode: the same source video is not used again within this many days
    "title_upper": True,           # titles in CAPITALS (Turkish i -> İ)
    "auto_clear_old": True,        # opening another video clears the previous video's clips from the tool (files stay on disk)
    "zoom": 1.0,
    "notes": DEFAULT_NOTES,        # free-text notes: used when picking clips and when revising
    "use_ai": True,                # Gemini is optional; False = everything stays on this computer
    "ai_fix_text": True,           # let Gemini repair mis-heard words in the clip text
    "fps": 60,                      # final clips are always 60 fps
    "crf": 16,                      # high quality (lower = better)
    "caption_style": "kalin",    # vurgulu | sade | kutulu | kapali
    "caption_words": 3,
    "caption_size": 76,
    "caption_y": 62,               # percent from the top (center of caption)
    "caption_color": "#FFFFFF",
    "caption_hi_color": "#F5C518",
    "yt_cookies": "auto",           # YouTube bot check: auto = try Firefox/Edge/Chrome/Brave cookies, off = never
    "yt_cookie_file": "",          # optional cookies.txt exported from a browser
    "out_dir": "",
}

_lock = threading.Lock()


def load_settings():
    with _lock:
        data = read_json(SETTINGS_FILE, {}) or {}
    s = dict(DEFAULTS)
    s.update({k: v for k, v in data.items() if k in DEFAULTS})
    if not s["gemini_key"]:
        s["gemini_key"] = os.environ.get("GEMINI_API_KEY", "")
    return s


def save_settings(patch):
    with _lock:
        data = read_json(SETTINGS_FILE, {}) or {}
        for k, v in patch.items():
            if k in DEFAULTS:
                data[k] = v
        write_json(SETTINGS_FILE, data)
    return load_settings()


def public_settings(s=None):
    s = dict(s or load_settings())
    s["has_key"] = bool(s.get("gemini_key"))
    s["gemini_key"] = ""
    s["out_default"] = str(OUT_DEFAULT)
    s["data_dir"] = str(DATA)
    return s


def out_dir_for(name, settings=None):
    s = settings or load_settings()
    base = Path(s["out_dir"]) if s.get("out_dir") else OUT_DEFAULT
    return base / name
