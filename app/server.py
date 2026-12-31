"""Local web app: python -m app.server  (serves the UI on http://127.0.0.1:8765)."""
import hashlib
import json
import mimetypes
import os
import re
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from . import winsys
winsys.quiet_console()            # desktop icon (pythonw): give prints somewhere to go before anything else loads
from . import tags as tags_mod
from . import __version__, auto, brain, winsys, youtube_api, bridge, captions, clips as clips_mod, config, copytext, gemini, jobs, listen, localai, media, plan, project, reframe, render, revise, stats, transcribe, updater, ytdl
from .common import Cancelled, clean_path, read_json, safe_name, tr_upper

STATE = {"project": None, "port": 8765}
LOCK = threading.RLock()

INT_KEYS = {"clip_count": (1, 20), "min_len": (5, 170), "max_len": (10, 180), "fps": (24, 60),
            "crf": (10, 28), "caption_words": (1, 6), "caption_size": (40, 160), "caption_y": (30, 90),
            "auto_batch": (1, 21), "auto_min_sec": (60, 7200), "auto_min_len": (10, 60),
            "auto_max_len": (15, 90), "auto_gap_days": (0, 120)}
BOOL_KEYS = {"dynamic_zoom", "allow_pad", "ai_fix_text", "use_ai", "auto_clear_old", "tag_auto", "title_upper", "auto_fast", "auto_publish", "auto_review"}
CHOICES = {"whisper_model": {"small", "medium", "large-v3-turbo", "large-v3"}, "language": {"tr", "en", "auto"},
           "layout": {"crop", "blur"}, "yt_cookies": {"auto", "off", "firefox", "edge", "chrome", "brave"}, "closeness": {"uzak", "orta", "yakin"}, "caption_style": {"vurgulu", "sade", "kutulu", "kalin", "kalin_sari", "minimal", "altin", "kapali"}}


# ----------------------------------------------------------------------------- helpers
def _clean_settings(patch):
    out = {}
    for k, v in patch.items():
        if k not in config.DEFAULTS:
            continue
        if k in INT_KEYS:
            lo, hi = INT_KEYS[k]
            try:
                out[k] = max(lo, min(hi, int(float(v))))
            except (TypeError, ValueError):
                continue
        elif k == "zoom":
            try:
                out[k] = max(1.0, min(2.0, float(v)))
            except (TypeError, ValueError):
                continue
        elif k in BOOL_KEYS:
            out[k] = v if isinstance(v, bool) else str(v).strip().lower() in ("1", "true", "on", "evet")
        elif k in CHOICES:
            if v in CHOICES[k]:
                out[k] = v
        elif k == "gemini_key":
            if isinstance(v, str) and v.strip():       # empty = keep the stored key
                out[k] = v.strip()
        elif k == "notes":
            out[k] = str(v)[:2000]
        elif k == "auto_time":
            if re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(v)):
                out[k] = str(v)
        elif k == "auto_exclude":
            out[k] = str(v)[:4000]
        elif k == "tag_fill":
            out[k] = str(v)[:1200]
        elif k in ("tag_seeds", "tag_general"):
            out[k] = str(v)[:300]
        elif k == "tag_reserved":
            out[k] = str(v)[:600]
        elif k == "yt_cookie_file":
            out[k] = str(v).strip().strip('"')[:400]
        else:
            out[k] = str(v)
    return out


def _open_folder(d):
    if os.name == "nt":
        os.startfile(str(d))      # noqa
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(d)])


def _out_dir(proj, settings=None):
    return config.out_dir_for(safe_name(proj["name"]), settings)


def _outputs(proj):
    """Finished files: those made for a clip (with their versions) first, then any other mp4 in the folder."""
    d = _out_dir(proj)
    hidden = set(proj.get("hidden_outs") or [])      # removed from the tool by the user; the files stay on disk
    res, seen = [], set()
    for c in proj["clips"]:
        for v in c.get("versions") or []:
            p = d / v["file"]
            if p.is_file() and v["file"] not in hidden:
                seen.add(v["file"])
                res.append({"name": v["file"], "size": p.stat().st_size, "url": "/media/out/" + urlquote(v["file"]),
                            "clip_id": c["id"], "ver": v.get("ver", 1), "note": v.get("note", ""),
                            "title": c.get("title", "")})
    if d.is_dir():
        for p in sorted(d.glob("*.mp4")):
            if p.name not in seen and p.name not in hidden:
                res.append({"name": p.name, "size": p.stat().st_size, "url": "/media/out/" + urlquote(p.name),
                            "clip_id": None, "ver": 1, "note": "", "title": p.stem})
    return res


def urlquote(s):
    from urllib.parse import quote
    return quote(s)


def project_json(proj):
    settings = config.load_settings()
    cl = []
    for c in proj["clips"]:
        d = dict(c)
        d["text"] = project.clip_text(proj, c, settings)
        cl.append(d)
    return {"id": proj["id"], "name": proj["name"], "path": proj["path"],
            "duration": proj["duration"], "fps": proj["fps"], "width": proj["width"],
            "height": proj["height"], "has_audio": proj["has_audio"],
            "transcribed": bool(proj.get("transcript_sig")), "clips": cl,
            "outputs": _outputs(proj), "out_dir": str(_out_dir(proj, settings))}


def _need_project():
    p = STATE["project"]
    if not p:
        raise ValueError("Önce bir video seçin.")
    return p


def pick_file():
    code = ("import tkinter as tk\nfrom tkinter import filedialog\n"
            "r = tk.Tk(); r.withdraw(); r.attributes('-topmost', True)\n"
            "p = filedialog.askopenfilename(title='Video seç', filetypes=[('Video', '*.mp4 *.mov *.mkv "
            "*.avi *.webm *.m4v *.mts *.mpg *.mpeg *.wmv'), ('Tümü', '*.*')])\n"
            "print(p)\n")
    env = dict(os.environ, PYTHONUTF8="1")
    r = media.run([sys.executable, "-c", code], stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    if r.returncode != 0:
        raise RuntimeError("Dosya penceresi açılamadı. Video yolunu kutuya yapıştırın.")
    p = r.stdout.decode("utf-8", "replace").strip()
    return os.path.normpath(p) if p else ""


def pick_cookies():
    code = ("import tkinter as tk\nfrom tkinter import filedialog\n"
            "r = tk.Tk(); r.withdraw(); r.attributes('-topmost', True)\n"
            "print(filedialog.askopenfilename(title='cookies.txt seç', filetypes=[('Metin', '*.txt'), ('Tümü', '*.*')]))\n")
    r = media.run([sys.executable, "-c", code], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                  env=dict(os.environ, PYTHONUTF8="1"))
    if r.returncode != 0:
        raise RuntimeError("Dosya penceresi açılamadı. Dosya yolunu kutuya yapıştırın.")
    p = r.stdout.decode("utf-8", "replace").strip()
    return os.path.normpath(p) if p else ""


def pick_dir():
    code = ("import tkinter as tk\nfrom tkinter import filedialog\n"
            "r = tk.Tk(); r.withdraw(); r.attributes('-topmost', True)\n"
            "print(filedialog.askdirectory(title='Klipler nereye kaydedilsin?'))\n")
    r = media.run([sys.executable, "-c", code], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                  env=dict(os.environ, PYTHONUTF8="1"))
    if r.returncode != 0:
        raise RuntimeError("Klasör penceresi açılamadı. Klasör yolunu kutuya yazın.")
    p = r.stdout.decode("utf-8", "replace").strip()
    return os.path.normpath(p) if p else ""


# ----------------------------------------------------------------------------- jobs
def hear_clips(job, proj, found, settings, wav):
    """{index: text} of the clips Gemini listened to. Stops at the first refusal (quota, no internet)."""
    out = {}
    if not Path(wav).exists():
        return out
    audio = transcribe.load_wav(wav)
    for i, c in enumerate(found):
        if job.cancelled():
            raise Cancelled()
        job.update(f"Klipler dinleniyor, altyazılar düzeltiliyor ({i + 1}/{len(found)})...", 0.95)
        draft = project.clip_text(proj, c, settings)
        try:
            text, _ = listen.ask_gemini(settings, audio[int(c["start"] * listen.SR):int(c["end"] * listen.SR)], [draft], proj.get("name", ""))
        except Exception as e:
            print("[dinleme]", e.__class__.__name__, str(e)[:120])
            break
        if text and listen.believable(text, [draft]):
            out[i] = text
    return out


def do_analyze(job, proj, settings):
    d = project.proj_dir(proj)
    wav = d / "audio.wav"
    sig = project.transcript_sig(settings)
    tr = project.load_transcript(proj) if proj.get("transcript_sig") == sig else None
    if tr is None:
        if not proj.get("has_audio"):
            raise RuntimeError("Bu videoda ses yok; altyazı ve klip seçimi için konuşma gerekir.")
        job.update("Ses ayrıştırılıyor...", 0.01)
        media.extract_audio(proj["path"], wav)
        if job.cancelled():
            raise Cancelled()

        def prog(msg, frac):
            job.update(msg, 0.03 + 0.82 * frac)

        tr = transcribe.transcribe(wav, proj["duration"], settings, prog, job.cancelled)
        if not tr["segments"]:
            raise RuntimeError("Videoda konuşma bulunamadı (ses yok ya da çok sessiz).")
        project.save_transcript(proj, tr, sig)
    job.update("En iyi anlar seçiliyor...", 0.88)
    found, notice = clips_mod.choose(tr, proj["duration"], settings, wav,
                                     lambda m, f: job.update(m, f))
    if found and settings.get("ai_fix_text", True) and gemini.ai_ready(settings):
        job.update("Altyazıdaki yanlış kelimeler düzeltiliyor...", 0.95)
        try:
            fixed = hear_clips(job, proj, found, settings, wav)
            items = [{"id": i, "text": project.clip_text(proj, c, settings)} for i, c in enumerate(found) if i not in fixed]
            if items:                                    # the ones it could not listen to: at least the text is checked
                fixed.update(clips_mod.fix_texts(settings, [x for x in items if x["text"].strip()]))
            for i, t in fixed.items():
                found[i]["text_override"] = t
            if fixed:
                notice = (notice + " " if notice else "") + f"{len(fixed)} klipte yanlış duyulan kelimeler Gemini ile düzeltildi."
        except Exception:
            pass                       # optional extra: the free name correction (hint list) is already applied
    with LOCK:
        for c in found:
            c["id"] = proj["next_id"]
            proj["next_id"] += 1
        proj["clips"] = found
        project.save(proj)
    job.result = {"notice": notice, "count": len(found)}


def do_download(job, url):
    path = ytdl.download(url, job.update, job.cancelled, config.load_settings())
    job.update("Video açılıyor...", 0.99)
    proj = project.open_project(str(path))
    cleared = switch_project(proj)
    job.result = {"project": project_json(proj), "cleared": cleared}


def do_login(job):
    job.update("Tarayıcıda açılan Google sayfasında kanalının hesabını seçip izin ver (3 dakika bekler)...", 0.3)
    job.result = {"channel": youtube_api.login(timeout=180)}


def do_auto(job, settings, count, dry):
    job.update("Hazırlanıyor...", 0.0)
    job.result = auto.run(settings, count=count, dry=dry, job=job)


def do_update(job):
    res = updater.apply(job.update, job.cancelled)
    job.update("Güncelleme tamam.", 1.0)
    job.result = res


def _clip_file(proj, c, ver):
    idx = proj["clips"].index(c) + 1
    base = f"{idx:02d} - {safe_name(c['title'])}"
    return base + (f" v{ver}" if ver > 1 else "") + ".mp4"


def _next_ver(c):
    return max([v.get("ver", 1) for v in c.get("versions") or []] or [0]) + 1


def _render_version(job, proj, c, settings, out_dir, note, prog):
    eff = project.effective(settings, c)
    words = project.clip_words(proj, c, eff)
    ver = _next_ver(c)
    name = _clip_file(proj, c, ver)
    while (out_dir / name).exists():                 # a file kept on disk (even if removed from the list) is never overwritten
        ver += 1
        name = _clip_file(proj, c, ver)
    render.render_clip(proj, c, eff, words, out_dir / name, prog, job.cancelled)
    with LOCK:
        c.setdefault("versions", []).append({"file": name, "ver": ver, "note": note[:300]})
        project.save(proj)
    return name, ver


def do_render(job, proj, settings, ids):
    out_dir = _out_dir(proj, settings)
    out_dir.mkdir(parents=True, exist_ok=True)
    sel = [c for c in proj["clips"] if c["id"] in ids]
    if not sel:
        raise RuntimeError("Seçili klip yok.")
    made = []
    for k, c in enumerate(sel):
        def prog(frac, msg, k=k):
            job.update(f"Klip {k + 1}/{len(sel)}: {msg}", (k + frac) / len(sel))

        note = "Yeniden oluşturuldu" if c.get("versions") else "İlk sürüm"
        name, _ = _render_version(job, proj, c, settings, out_dir, note, prog)
        made.append(name)
    job.result = {"files": made, "notes": [], "out_dir": str(out_dir)}


def _understand(settings, cmd, clip, eff, text, scope="clip"):
    """Free local parser first (no limits); Gemini only helps when it is on, and never blocks the work.
    Returns (result dict or None, message, understood)."""
    loc = localai.parse_command(cmd, eff, scope=scope)
    unmatched = [u for u in (loc.get("unmatched") or []) if u]
    if scope == "settings" and not loc.get("understood") and not gemini.ai_ready(settings):
        return None, "Notlarında kadraj ya da altyazı ile ilgili bir ayar bulamadım (notların klip seçerken yine kullanılır).", False
    if loc.get("understood") and not unmatched:
        return loc, str(loc.get("summary") or ""), True
    if gemini.ai_ready(settings):
        try:
            res = clips_mod.interpret_command(settings, cmd, revise.describe_state(clip, eff, text), scope=scope)
            if res.get("understood", True):
                return res, str(res.get("summary") or ""), True
        except Exception:
            pass                                       # limit / key / model problem -> stay on the free path
    if loc.get("understood"):
        return loc, "Anlayamadığım kısım: " + "; ".join(unmatched) + ". Gerisini uyguladım.", True
    return None, "Bu komutu anlayamadım. " + localai.EXAMPLES, False


def remove_outputs(proj, ids):
    """Take the finished videos of the given clips off the tool's list. NOTHING is deleted from the computer:
    the files stay in the output folder; they are only hidden here so they do not come back as 'other videos'."""
    removed = 0
    with LOCK:
        hidden = list(proj.get("hidden_outs") or [])
        for c in proj["clips"]:
            if c["id"] not in ids:
                continue
            for v in c.get("versions") or []:
                name = os.path.basename(str(v.get("file", "")))
                if name:
                    removed += 1
                    if name not in hidden:
                        hidden.append(name)
            c["versions"] = []
        proj["hidden_outs"] = hidden
        project.save(proj)
    return {"removed": removed}


def clear_project(proj):
    """Empty a finished project inside the tool (clips, versions, list of ready videos). Files on disk are not touched;
    the transcript stays so the same video does not need transcribing again."""
    with LOCK:
        names = [o["name"] for o in _outputs(proj)]
        hidden = list(proj.get("hidden_outs") or [])
        hidden += [n for n in names if n not in hidden]
        n = len(proj.get("clips") or [])
        proj["hidden_outs"] = hidden
        proj["clips"] = []
        project.save(proj)
    return n


def switch_project(new, settings=None, allow_clear=True):
    """Make `new` the open project. If another video was open, its clips are cleared from the tool (setting auto_clear_old)."""
    settings = settings or config.load_settings()
    with LOCK:
        old = STATE["project"]
        STATE["project"] = new
    if allow_clear and settings.get("auto_clear_old", True):
        n = clear_project(old) if old and old["id"] != new["id"] else 0
        return n + clear_others(new["id"])
    return 0


def clear_others(keep_id):
    """Every other video the tool still remembers (e.g. from an earlier session) is emptied as well: a new video starts clean.
    Only the tool's lists are emptied, never the files in the folders."""
    n = 0
    root = Path(config.DATA)
    if not root.is_dir():
        return 0
    for pj in sorted(root.glob("*/project.json")):
        d = read_json(pj)
        if d and d.get("id") != keep_id and d.get("clips"):
            try:
                n += clear_project(d)
            except Exception:
                pass
    return n




def make_tags(proj, ids, settings, only_missing=False):
    """Make YouTube tags for the given clips from what is said in them. Internet is optional (fails soft)."""
    done = []
    for c in [c for c in proj["clips"] if c["id"] in ids]:
        if only_missing and c.get("tags") and c.get("copy"):
            continue
        try:
            words = [w["w"] for w in project.clip_words(proj, c, project.effective(settings, c))]
        except Exception:
            words = []
        text = " ".join(words)
        reserved = tags_mod.parse_text(settings.get("tag_reserved", ""))
        pack = None
        try:                                         # what the clip is about, not pieces of its sentences
            pack = brain.package(settings, text, proj.get("name", ""))
        except Exception as e:
            print("[etiket]", e.__class__.__name__, str(e)[:120])
        own = (pack or {}).get("tags") or brain.topic_tags(text, c.get("title", ""))
        seeds = tags_mod.parse_text(settings.get("tag_seeds", ""))
        full = brain.tag_list(own, reserved + seeds, settings.get("tag_general", ""), settings.get("tag_fill", ""))
        skip = {tags_mod.tr_lower(t) for t in reserved}
        tags = [t for t in full if tags_mod.tr_lower(t) not in skip]
        src = {t: "sabit" if t in seeds else ("klip" if t in own else "genel") for t in tags}
        r = {"tags": tags, "src": src, "chars": tags_mod.tags_len(full), "reserved_chars": tags_mod.tags_len(reserved) if reserved else 0,
             "mode": "online" if pack else "yok", "ok": 0, "asked": 0}
        with LOCK:
            c["tags"] = r["tags"]
            c["tags_info"] = {"mode": r["mode"], "ok": r["ok"], "asked": r["asked"], "chars": r["chars"], "reserved": r.get("reserved_chars", 0), "src": r["src"]}
            old = c.get("copy") or {}
            cp = copytext.make((pack or {}).get("title") or c.get("title", ""), c.get("description", ""), c.get("hook", ""), " ".join(words), r["tags"], r["src"])
            if old.get("edited"):                       # what the user typed by hand stays
                for k in ("title", "desc"):
                    if old.get("edited_" + k):
                        cp[k] = old[k]
                cp["edited"], cp["edited_title"], cp["edited_desc"] = True, old.get("edited_title"), old.get("edited_desc")
            if settings.get("title_upper", True) and not old.get("edited_title"):
                cp["title"] = tr_upper(cp.get("title") or "")
                cp["titles"] = [tr_upper(t) for t in cp.get("titles") or []]
            cp["i"] = 0
            c["copy"] = cp
        done.append(c["id"])
    with LOCK:
        project.save(proj)
    return done


def do_revise(job, proj, settings, items):
    """items: [{clip_id, command, quick:[...]}]. Changes only that clip, then renders it again."""
    out_dir = _out_dir(proj, settings)
    out_dir.mkdir(parents=True, exist_ok=True)
    results = []
    for k, it in enumerate(items):
        def prog(frac, msg, k=k):
            job.update(f"Revize {k + 1}/{len(items)}: {msg}", (k + frac) / len(items))

        with LOCK:
            c = next((x for x in proj["clips"] if x["id"] == it["clip_id"]), None)
        if c is None:
            continue
        title = c.get("title", "")
        job.update(f"Revize {k + 1}/{len(items)}: komut anlaşılıyor...", k / len(items))
        done, said, understood = [], "", True
        quick = [q for q in it.get("quick", []) if q in revise.QUICK or q == "reset"]
        cmd = (it.get("command") or "").strip()
        with LOCK:
            for q in quick:
                eff = project.effective(settings, c)
                d = revise.apply_quick(c, eff, q)
                if d:
                    done.append(d)
        if cmd:
            with LOCK:
                eff = project.effective(settings, c)
                text = " ".join(w["w"] for w in project.clip_words(proj, c, eff))
            res, said, understood = _understand(settings, cmd, c, eff, text)

            if res is not None:
                def text_now(c=c):
                    e2 = project.effective(settings, c)
                    return " ".join(w["w"] for w in project.clip_words(proj, c, e2))
                with LOCK:
                    done += revise.apply_interp(c, eff, res, proj["duration"], text_now)
        if not done:
            msg = said if (cmd and not understood) else (said or "Bu komutla değişecek bir şey bulamadım; klip aynı kaldı.")
            results.append({"clip_id": c["id"], "title": title, "ok": False, "message": msg})
            continue
        with LOCK:
            project.save(proj)
        note = "; ".join(done)
        name, ver = _render_version(job, proj, c, settings, out_dir, note, prog)
        results.append({"clip_id": c["id"], "title": title, "ok": True, "file": name, "ver": ver,
                        "message": "Yaptıklarım: " + "; ".join(done) + "."})
    job.result = {"results": results}


def _preview_name(proj, c, eff, words):
    keys = ("layout", "closeness", "zoom", "shift_x", "shift_y", "allow_pad", "dynamic_zoom", "caption_style", "caption_size",
            "caption_y", "caption_words", "caption_color", "caption_hi_color", "fps")
    blob = json.dumps([c["start"], c["end"], words, {k: eff.get(k) for k in keys}], sort_keys=True, ensure_ascii=False)
    return "p_" + hashlib.sha1(blob.encode("utf-8")).hexdigest()[:14] + ".mp4"


def do_previewvideo(job, proj, settings, ids):
    d = project.proj_dir(proj) / "preview"
    d.mkdir(parents=True, exist_ok=True)
    sel = [c for c in proj["clips"] if c["id"] in ids]
    if not sel:
        raise RuntimeError("Önizlenecek klip yok.")
    files = {}
    for k, c in enumerate(sel):
        eff = project.effective(settings, c)
        words = project.clip_words(proj, c, eff)
        name = _preview_name(proj, c, eff, words)

        def prog(frac, msg, k=k):
            job.update(f"Önizleme {k + 1}/{len(sel)}: {msg}", (k + frac) / len(sel))

        if not (d / name).is_file():
            render.render_clip(proj, c, eff, words, d / name, prog, job.cancelled, preview=True)
        files[str(c["id"])] = "/media/preview/" + name
    for old in sorted(d.glob("p_*.mp4"), key=lambda p: p.stat().st_mtime)[:-60]:
        try:
            old.unlink()
        except OSError:
            pass
    job.result = {"files": files}


_BG = {}


def _clip_from_request(proj, c):
    clip = {"start": float(c["start"]), "end": float(c["end"]), "text_override": c.get("text_override")}
    if clip["end"] - clip["start"] < 1:
        raise ValueError("Klip çok kısa.")
    stored = next((x for x in proj["clips"] if x["id"] == c.get("id")), None)
    if stored:
        clip["ov"] = stored.get("ov")
    return clip, stored


_PLAN_LOCK = threading.Lock()


def crop_plan_json(proj, clip, settings):
    """The camera path of a clip (per frame crop window in source pixels) so the page can show the face-follow live."""
    fps = int(settings.get("fps", 30))
    with _PLAN_LOCK:                      # two cards asking at once must not track the same faces twice
        plan = reframe.get_plan(proj, clip, settings, fps)
    out = {"kind": plan.kind, "fps": fps, "W": proj["width"], "H": proj["height"], "note": plan.note,
           "found": round(float(plan.ratio), 2)}
    if plan.kind == "crop":
        cw = [round(float(x), 1) for x in plan.cw] if plan.dyn else None
        out.update({"cw": round(float(plan.cw.max() if plan.dyn else plan.cw), 1), "ch": round(float(plan.ch.max() if plan.dyn else plan.ch), 1),
                    "cws": cw, "pad": bool(plan.pad),
                    "xs": [round(float(x), 1) for x in plan.xs], "ys": [round(float(y), 1) for y in plan.ys]})
    return out


def live_words(proj, settings):
    """Words (times relative to the first word) for the live caption preview: the first clip that has speech, else a sample."""
    words, sample = [], True
    if proj:
        for c in proj.get("clips", []):
            try:
                ws = project.clip_words(proj, c, project.effective(settings, c))
            except Exception:
                ws = []
            if len(ws) >= 3:
                t0 = ws[0]["s"]
                words = [{"w": w["w"], "s": round(w["s"] - t0, 3), "e": round(w["e"] - t0, 3)} for w in ws[:16]]
                sample = False
                break
    if not words:
        text = "Bu videoda sana çok önemli bir şey anlatacağım, hazır mısın?"
        words = [{"w": t, "s": round(i * 0.38, 2), "e": round(i * 0.38 + 0.34, 2)} for i, t in enumerate(text.split())]
    return {"words": words, "sample": sample}


def style_preview(proj, style, settings):
    """Small JPEG showing what a caption style looks like on (a frame of) the user's own video."""
    s = dict(settings, caption_style=style)
    s.update(captions.PRESETS.get(style, {}))
    text = "Bu videoda sana çok önemli bir şey anlatacağım"
    if proj and proj.get("clips"):
        try:
            w = project.clip_words(proj, proj["clips"][0], settings)[:6]
            if len(w) >= 3:
                text = " ".join(x["w"] for x in w)
        except Exception:
            pass
    words = [{"w": t, "s": round(i * 0.4, 2), "e": round(i * 0.4 + 0.38, 2)} for i, t in enumerate(text.split()[:6])]
    bg = None
    if proj:
        if proj["id"] not in _BG:
            try:
                _BG[proj["id"]] = render.cover_frame(proj)
            except Exception:
                _BG[proj["id"]] = None
        bg = _BG[proj["id"]]
    return render.style_preview_jpeg(bg, words, s)


# ----------------------------------------------------------------------------- HTTP
class QuietServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        et = sys.exc_info()[0]
        if et is not None and issubclass(et, OSError):   # browser closed a video request: harmless
            return
        super().handle_error(request, client_address)


class Handler(BaseHTTPRequestHandler):
    server_version = "KlipAtolyesi/" + __version__
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    # --- plumbing
    def _host_ok(self):
        host = (self.headers.get("Host") or "").lower()
        port = STATE["port"]
        return host in (f"127.0.0.1:{port}", f"localhost:{port}")

    def _send(self, code, body=b"", ctype="application/json; charset=utf-8", extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"))

    def _err(self, msg, code=400):
        self._json({"error": str(msg)}, code)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode("utf-8"))
        except ValueError:
            return {}

    def _file(self, path, download=False):
        path = Path(path)
        if not path.is_file():
            return self._err("Dosya yok.", 404)
        size = path.stat().st_size
        ctype = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        start, end, code = 0, size - 1, 200
        rng = self.headers.get("Range")
        if rng:
            m = re.match(r"bytes=(\d*)-(\d*)", rng)
            if m:
                if m.group(1):
                    start = int(m.group(1))
                    if m.group(2):
                        end = min(size - 1, int(m.group(2)))
                elif m.group(2):
                    start = max(0, size - int(m.group(2)))
                if start > end or start >= size:
                    return self._send(416, b"", extra={"Content-Range": f"bytes */{size}"})
                code = 206
        length = end - start + 1
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        if code == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        if download:
            self.send_header("Content-Disposition", "attachment")
        self.end_headers()
        if self.command == "HEAD":
            return
        try:
            with open(path, "rb") as f:
                f.seek(start)
                left = length
                while left > 0:
                    chunk = f.read(min(1 << 20, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
        except (ConnectionError, OSError):
            pass

    # --- routes
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        if not self._host_ok():
            return self._err("Yetkisiz.", 403)
        u = urlparse(self.path)
        p = u.path
        try:
            if p in ("/", "/index.html"):
                return self._file(config.WEB_DIR / "index.html")
            if p == "/favicon.ico":
                return self._send(204)
            if p == "/api/ping":
                return self._json({"app": "klip", "version": __version__, "root": str(config.ROOT), "data": str(config.DATA),
                                   "busy": bool(jobs.running())})
            if p == "/api/auto":
                j = jobs.running()
                o = auto.overview(config.load_settings())
                o["job"] = j.id if j and j.kind in ("auto", "ytlogin") else None
                return self._json(o)
            if p == "/api/state":
                with LOCK:
                    proj = STATE["project"]
                    return self._json({"version": __version__,
                                       "settings": config.public_settings(),
                                       "ai": gemini.ai_status(config.load_settings()),
                                       "project": project_json(proj) if proj else None,
                                       "update": updater.check(),
                                       "presets": captions.PRESETS,
                                       "cap_styles": captions.STYLES,
                                       "busy": bool(jobs.running())})
            if p == "/api/auto/log":
                return self._json({"lines": auto.log_tail()})
            if p == "/api/auto/top":                     # view counts, asked again every 10 minutes at most
                d = stats.refresh()
                return self._json({"shorts": [{k: r.get(k) for k in ("id", "title", "views", "likes", "new")} for r in d["shorts"][:10]],
                                   "at": d["at"], "total": len(d["shorts"]), "error": d.get("error", "")})
            if p.startswith("/api/job/"):
                j = jobs.get(p.rsplit("/", 1)[1])
                return self._json(j.to_dict()) if j else self._err("İş bulunamadı.", 404)
            if p == "/media/source":
                proj = _need_project()
                return self._file(proj["path"])
            if p == "/api/livewords":
                with LOCK:
                    proj = STATE["project"]
                    return self._json(live_words(proj, config.load_settings()))
            if p.startswith("/fonts/"):
                name = os.path.basename(unquote(p[len("/fonts/"):]))
                if name not in captions._FONT_FILES.values():
                    return self._err("Bulunamadı.", 404)
                return self._file(config.FONT_DIR / name)
            if p == "/api/styleprev":
                st = parse_qs(u.query).get("style", ["kalin"])[0]
                if st not in CHOICES["caption_style"]:
                    return self._err("Bilinmeyen stil.", 400)
                with LOCK:
                    proj = STATE["project"]
                    jpg = style_preview(proj, st, config.load_settings())
                return self._send(200, jpg, "image/jpeg", {"Cache-Control": "max-age=300"})
            if p == "/api/auto/video":
                item = auto.review_item((parse_qs(u.query).get("id") or [""])[0])
                return self._file(item["file"]) if item else self._err("Yok.", 404)
            if p.startswith("/media/preview/"):
                proj = _need_project()
                name = os.path.basename(unquote(p[len("/media/preview/"):]))
                return self._file(project.proj_dir(proj) / "preview" / name)
            if p.startswith("/media/out/"):
                proj = _need_project()
                name = os.path.basename(unquote(p[len("/media/out/"):]))
                dl = "dl" in parse_qs(u.query)
                return self._file(_out_dir(proj) / name, download=dl)
            self._err("Bulunamadı.", 404)
        except Exception as e:
            self._err(e, 500)

    def do_POST(self):
        if not self._host_ok() or self.headers.get("X-Klip") != "1":
            return self._err("Yetkisiz.", 403)
        p = urlparse(self.path).path
        try:
            data = self._body()
            if p == "/api/settings":
                s = config.save_settings(_clean_settings(data))
                return self._json({"settings": config.public_settings(s)})
            if p == "/api/auto/client":
                youtube_api.save_client(str(data.get("text", ""))[:20000])
                return self._json({"ok": True})
            if p == "/api/auto/login":
                youtube_api.client()                                   # fail at once if the file is missing
                job = jobs.start("ytlogin", do_login)
                return self._json({"job": job.id})
            if p == "/api/auto/run":
                dry = bool(data.get("dry"))
                count = max(1, min(21, int(data.get("count") or 1)))
                if not dry:
                    youtube_api.access_token()                         # not signed in -> say so before starting
                settings = config.load_settings()
                job = jobs.start("auto", lambda j: do_auto(j, settings, count, dry))
                return self._json({"job": job.id})
            if p == "/api/auto/review":
                auto.set_review(str(data.get("id") or ""), data.get("status"), data.get("title"))
                return self._json({"ok": True})
            if p == "/api/auto/publish":
                def work(j):
                    j.result = auto.publish_approved(j)
                return self._json({"job": jobs.start("auto", work).id})
            if p == "/api/auto/redo":
                ids = [str(x) for x in data.get("ids") or []][:21]

                def work(j):
                    j.result = auto.redo(ids, j)
                return self._json({"job": jobs.start("auto", work).id})
            if p == "/api/auto/schedule":
                t = str(data.get("time") or "09:00")
                if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t):
                    raise ValueError("Saati 09:00 gibi yaz.")
                config.save_settings({"auto_time": t})
                auto.set_schedule(bool(data.get("on")), t)
                return self._json(auto.overview(config.load_settings()))
            if p == "/api/shortcut":
                winsys.make_shortcut(force=True)
                return self._json({"ok": True})
            if p == "/api/quit":
                if jobs.running():
                    raise RuntimeError("Bir işlem sürüyor; bitince kapat.")
                self._json({"ok": True})
                threading.Timer(0.4, lambda: os._exit(0)).start()
                return
            if p == "/api/pick":
                return self._json({"path": pick_file()})
            if p == "/api/update/check":
                return self._json({"update": updater.check(force=True)})
            if p == "/api/update":
                job = jobs.start("update", do_update)
                return self._json({"job": job.id})
            if p == "/api/restart":
                if jobs.running():
                    raise RuntimeError("Bir işlem sürüyor; bitince yeniden başlat.")
                self._json({"ok": True})
                updater.restart_process()
                return
            if p == "/api/download":
                url = data.get("url", "")
                if not ytdl.looks_like_url(url):
                    raise ValueError("Bu bir internet bağlantısı gibi görünmüyor.")
                url = ytdl.normalize_url(url)
                job = jobs.start("download", lambda j: do_download(j, url))
                return self._json({"job": job.id})
            if p == "/api/open":
                if ytdl.looks_like_url(data.get("path", "")):
                    raise ValueError("Bu bir internet bağlantısı; indirme için 'Aç / İndir' düğmesini kullan.")
                proj = project.open_project(data.get("path", ""))
                cleared = switch_project(proj, allow_clear=not jobs.running())
                return self._json({"project": project_json(proj), "cleared": cleared})
            if p == "/api/analyze":
                proj = _need_project()
                settings = config.load_settings()
                job = jobs.start("analyze", lambda j: do_analyze(j, proj, settings))
                return self._json({"job": job.id})
            if p == "/api/clips":
                proj = _need_project()
                incoming = {int(c["id"]): c for c in data.get("clips", []) if "id" in c}
                with LOCK:
                    for c in proj["clips"]:
                        n = incoming.get(c["id"])
                        if not n:
                            continue
                        c["start"] = round(max(0.0, float(n.get("start", c["start"]))), 2)
                        c["end"] = round(min(proj["duration"], float(n.get("end", c["end"]))), 2)
                        c["title"] = str(n.get("title", c["title"]))[:80]
                        if "description" in n:
                            c["description"] = str(n.get("description") or "")[:500]
                        c["include"] = bool(n.get("include", True))
                        ov = n.get("text_override")
                        c["text_override"] = ov.strip() if isinstance(ov, str) and ov.strip() else None
                    project.save(proj)
                return self._json({"project": project_json(proj)})
            if p == "/api/cliptext":
                proj = _need_project()
                a, b = float(data["start"]), float(data["end"])
                return self._json({"text": project.clip_text(proj, {"start": a, "end": b},
                                                             config.load_settings())})
            if p == "/api/clipwords":
                proj = _need_project()
                clip, stored = _clip_from_request(proj, data.get("clip") or {})
                words = project.clip_words(proj, clip, project.effective(config.load_settings(), clip))
                return self._json({"words": [{"w": w["w"], "s": round(w["s"], 3), "e": round(w["e"], 3)} for w in words],
                                   "ov": clip.get("ov") or {}})
            if p == "/api/cropplan":
                proj = _need_project()
                if jobs.running():
                    return self._json({"kind": "none", "busy": True})
                clip, stored = _clip_from_request(proj, data.get("clip") or {})
                return self._json(crop_plan_json(proj, clip, project.effective(config.load_settings(), clip)))
            if p == "/api/preview":
                proj = _need_project()
                c = data.get("clip") or {}
                clip = {"start": float(c["start"]), "end": float(c["end"]),
                        "text_override": c.get("text_override")}
                if clip["end"] - clip["start"] < 1:
                    raise ValueError("Klip çok kısa.")
                stored = next((x for x in proj["clips"] if x["id"] == c.get("id")), None)
                if stored:
                    clip["ov"] = stored.get("ov")
                settings = project.effective(config.load_settings(), clip)
                words = project.clip_words(proj, clip, settings)
                jpg, info = render.preview_jpeg(proj, clip, settings, words, float(data.get("pos", 0.5)))
                extra = {"X-Klip-Info": json.dumps(info, ensure_ascii=True)}
                return self._send(200, jpg, "image/jpeg", extra)
            if p == "/api/render":
                proj = _need_project()
                settings = config.load_settings()
                ids = {int(i) for i in data.get("ids", [])}
                job = jobs.start("render", lambda j: do_render(j, proj, settings, ids))
                return self._json({"job": job.id})
            if p == "/api/revise":
                proj = _need_project()
                settings = config.load_settings()
                items = []
                for it in data.get("items", []):
                    try:
                        cid = int(it["clip_id"])
                    except (KeyError, TypeError, ValueError):
                        continue
                    quick = [str(q) for q in (it.get("quick") or [])][:10]
                    cmd = str(it.get("command") or "")[:1500]
                    if quick or cmd.strip():
                        items.append({"clip_id": cid, "quick": quick, "command": cmd})
                if not items:
                    raise ValueError("Önce revize edilecek klibi seç ve bir komut yaz ya da düğmelerden birine bas.")
                job = jobs.start("revise", lambda j: do_revise(j, proj, settings, items))
                return self._json({"job": job.id})
            if p == "/api/tags":
                proj = _need_project()
                ids = set()
                for i in data.get("clip_ids", []):
                    try:
                        ids.add(int(i))
                    except (TypeError, ValueError):
                        pass
                if not ids:
                    raise ValueError("Önce etiket üretilecek klibi seç.")
                done = make_tags(proj, ids, config.load_settings(), bool(data.get("missing")))
                return self._json({"project": project_json(proj), "done": len(done)})
            if p == "/api/tagsave":
                proj = _need_project()
                try:
                    cid = int(data.get("id"))
                except (TypeError, ValueError):
                    raise ValueError("Klip bulunamadı.")
                field = str(data.get("field") or "tags")
                with LOCK:
                    c = next((c for c in proj["clips"] if c["id"] == cid), None)
                    if c is None:
                        raise ValueError("Klip bulunamadı.")
                    if field in ("title", "desc", "pick"):
                        cp = c.setdefault("copy", {"titles": [], "title": "", "desc": ""})
                        if field == "pick":
                            ts = cp.get("titles") or []
                            if ts:
                                cp["i"] = (int(cp.get("i", 0)) + 1) % len(ts)
                                cp["title"], cp["edited_title"] = ts[cp["i"]], False
                        else:
                            cp[field] = str(data.get("text", ""))[: (100 if field == "title" else 5000)]
                            cp["edited"], cp["edited_" + field] = True, True
                        project.save(proj)
                        return self._json({"copy": cp})
                    lst = tags_mod.parse_text(str(data.get("text", ""))[:3000])
                    c["tags"] = lst
                    c["tags_info"] = {"mode": "elle", "ok": 0, "asked": 0, "chars": tags_mod.tags_len(lst), "src": {}}
                    project.save(proj)
                return self._json({"tags": lst, "chars": tags_mod.tags_len(lst)})
            if p in ("/api/removeouts", "/api/deleteouts"):      # old name kept; it never deletes files either
                proj = _need_project()
                ids = set()
                for i in data.get("clip_ids", []):
                    try:
                        ids.add(int(i))
                    except (TypeError, ValueError):
                        pass
                if not ids:
                    raise ValueError("Önce listeden kaldıracağın videoları işaretle.")
                if jobs.running():
                    raise ValueError("Şu an bir işlem sürüyor. Bitince tekrar dene.")
                return self._json(remove_outputs(proj, ids))
            if p == "/api/previewvideo":
                proj = _need_project()
                settings = config.load_settings()
                ids = {int(i) for i in data.get("ids", [])}
                job = jobs.start("previewvideo", lambda j: do_previewvideo(j, proj, settings, ids))
                return self._json({"job": job.id})
            if p == "/api/resetclip":
                proj = _need_project()
                with LOCK:
                    for c in proj["clips"]:
                        if c["id"] == int(data.get("id", -1)):
                            c["ov"] = {}
                    project.save(proj)
                return self._json({"project": project_json(proj)})
            if p == "/api/plan":
                settings = config.load_settings()
                per_day = max(1, min(3, int(data.get("per_day") or 1)))
                rows = plan.build(settings, per_day)
                text = plan.as_text(rows, per_day)
                saved = ""
                if rows and STATE["project"]:
                    d = _out_dir(STATE["project"], settings)
                    d.mkdir(parents=True, exist_ok=True)
                    (d.parent / "yukleme-plani.txt").write_text(text, encoding="utf-8")
                    saved = str(d.parent / "yukleme-plani.txt")
                return self._json({"text": text, "count": len(rows), "file": saved})
            if p == "/api/claude/prompt":
                proj = _need_project()
                return self._json({"prompt": bridge.make_prompt(proj, config.load_settings())})
            if p == "/api/claude/apply":
                proj = _need_project()
                settings = config.load_settings()
                found, fixes = bridge.apply_answer(proj, settings, str(data.get("text") or ""))
                new_fixes, added = bridge.merge_fixes(settings.get("fixes", ""), fixes)
                if added:
                    config.save_settings({"fixes": new_fixes})
                with LOCK:
                    for c in found:
                        c["id"] = proj["next_id"]
                        proj["next_id"] += 1
                    proj["clips"] = found
                    project.save(proj)
                msg = f"Claude'un seçtiği {len(found)} klip eklendi."
                if added:
                    msg += f" {added} kelime düzeltmesi de kaydedildi."
                return self._json({"project": project_json(proj), "notice": msg})
            if p == "/api/notes2settings":
                settings = config.load_settings()
                notes = str(data.get("notes") or settings.get("notes") or "").strip()
                if not notes:
                    raise ValueError("Önce 'Notlarım' kutusuna ne istediğini yaz.")
                res, msg, ok = _understand(settings, notes, {"start": 0, "end": 0, "title": ""}, settings, "", scope="settings")
                if res is None:
                    return self._json({"settings": config.public_settings(settings), "changed": [], "summary": msg})
                patch = {k: res[k] for k in ("closeness", "layout", "allow_pad", "caption_style", "caption_size",
                                             "caption_y", "caption_words") if res.get(k) is not None}
                patch = _clean_settings(patch)
                saved = config.save_settings(patch) if patch else config.load_settings()
                return self._json({"settings": config.public_settings(saved), "changed": sorted(patch),
                                   "summary": str(res.get("summary") or msg or "")})
            if p == "/api/pickdir":
                return self._json({"path": pick_dir()})
            if p == "/api/pickcookies":
                return self._json({"path": pick_cookies()})
            if p == "/api/cancel":
                return self._json({"ok": jobs.cancel(data.get("job", ""))})
            if p == "/api/reveal":
                proj = _need_project()
                d = _out_dir(proj)
                d.mkdir(parents=True, exist_ok=True)
                _open_folder(d)
                return self._json({"ok": True})
            self._err("Bulunamadı.", 404)
        except (ValueError, KeyError, FileNotFoundError, RuntimeError) as e:
            self._err(e, 400)
        except gemini.GeminiError as e:
            self._err(gemini.explain(e), 400)
        except Exception as e:
            import traceback
            traceback.print_exc()
            self._err(f"{e.__class__.__name__}: {e}", 500)


_LOCAL = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _local(port, path, post=False, timeout=1.5):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", b"{}" if post else None,
                                 {"X-Klip": "1", "Content-Type": "application/json"} if post else {})
    with _LOCAL.open(req, timeout=timeout) as r:
        return json.load(r)


def running_instance():
    """(port, info) of a copy of this same install that is already running, else None."""
    ports = []
    try:
        ports.append(int((config.DATA / "port.txt").read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    if 8765 not in ports:
        ports.append(8765)
    for port in ports:
        try:
            d = _local(port, "/api/ping")
        except Exception:
            continue
        if d.get("app") == "klip" and d.get("root") == str(config.ROOT) and d.get("data") == str(config.DATA):
            return port, d
    return None


def self_update(module="app.server", args=()):
    """Update BEFORE starting, so the newest version always opens. -> True when a child process of the new version did the work."""
    if os.environ.get("KLIP_UPDATED") or os.environ.get("KLIP_NO_UPDATE"):
        return False
    try:
        info = updater.check(force=True)
        if not info.get("available"):
            return False
        print(f"Yeni sürüm indiriliyor: v{info['latest']} ...")
        if not updater.apply(lambda msg, frac=None: print(msg), lambda: False).get("restart"):
            return False
    except Exception as e:                      # no internet etc.: just open what is here
        print("[guncelleme] yapilamadi:", e)
        return False
    env = dict(os.environ, KLIP_UPDATED="1", PYTHONUTF8="1")
    subprocess.call([sys.executable, "-m", module, *args], cwd=str(config.ROOT), env=env)
    return True


def _desktop_icon():
    try:
        winsys.make_shortcut()
    except Exception as e:
        print("[ikon] yapilamadi:", e)


def main():
    winsys.quiet_console()
    config.DATA.mkdir(parents=True, exist_ok=True)
    try:
        wait = float(os.environ.get("KLIP_WAIT") or 0)
    except ValueError:
        wait = 0
    open_browser = os.environ.get("KLIP_NO_BROWSER") != "1"
    if wait > 0:
        time.sleep(wait)                  # restart: let the old process release the port
    else:
        other = running_instance()
        if other:
            port, d = other
            newer = not os.environ.get("KLIP_NO_UPDATE") and updater.check(force=True).get("available")
            if newer and not d.get("busy"):
                try:
                    _local(port, "/api/quit", post=True)
                    time.sleep(1.5)
                except Exception:
                    newer = False
            if not newer or d.get("busy"):
                print("Klip Atölyesi zaten açık; tarayıcıda açılıyor.")
                if open_browser:
                    webbrowser.open(f"http://127.0.0.1:{port}")
                return
        if self_update():
            return
    httpd = None
    for port in range(8765, 8785):
        try:
            httpd = QuietServer(("127.0.0.1", port), Handler)
            STATE["port"] = port
            break
        except OSError:
            continue
    if httpd is None:
        print("Uygun port bulunamadı.")
        return
    url = f"http://127.0.0.1:{STATE['port']}"
    try:
        (config.DATA / "port.txt").write_text(str(STATE["port"]), encoding="utf-8")
    except OSError:
        pass
    print(f"Klip Atölyesi çalışıyor: {url}")
    print("Bu pencereyi AÇIK bırakın. Kapatmak için pencereyi kapatabilirsiniz.")
    updater.check_async()
    threading.Thread(target=_desktop_icon, daemon=True).start()
    if open_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
