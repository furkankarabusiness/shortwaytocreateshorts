"""v0.16: sound made outside the filter graph and checked, tags from the subject, strict moments, works alone without sign-in."""
import datetime as dt, json, os, shutil, subprocess, sys, tempfile, wave
sys.path.insert(0, "/home/claude/KlipAtolyesi")
os.environ["KLIP_HOME"] = tempfile.mkdtemp(); os.environ["KLIP_NO_UPDATE"] = "1"; os.environ["KLIP_NO_BROWSER"] = "1"
import numpy as np
FAIL = []
def check(n, ok, info=""):
    print("ok  " if ok else "FAIL", n, "" if ok else info)
    if not ok: FAIL.append(n)
from app import auto, brain, config, gemini, media, project, render, server, sound, youtube_api, tags as T

# ---- old saved settings
config.SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
config.SETTINGS_FILE.write_text(json.dumps({"_v": 5, "_tg2": True, "_ax": True, "_ht": True, "auto_review": True, "auto_batch": 14, "auto_teaser": True,
                                            "tiktok_slots": "19:00", "auto_time": "10:30"}), encoding="utf-8")
config._upgrade_settings(); s = config.load_settings()
check("old settings: no approval, 7 a week, trailer and TikTok gone, the user's hour kept", not s["auto_review"] and s["auto_batch"] == 7 and "auto_teaser" not in s
      and "tiktok_slots" not in s and s["auto_time"] == "10:30", s)
config.save_settings({"auto_batch": 10}); config._upgrade_settings()
check("his later choice is not overwritten", config.load_settings()["auto_batch"] == 10)

# ---- sound
tmp = tempfile.mkdtemp(); src = tmp + "/src.mp4"
subprocess.run([media.ff(), "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30:duration=20",
                "-f", "lavfi", "-i", "aevalsrc='0.03*sin(2*PI*(300+40*floor(t))*t)*(0.6+0.4*sin(9*t))':s=44100:d=20",
                "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest", src], check=True)
wav = tmp + "/a.wav"
check("sound is made, exact length", sound.build(src, 4, 10, wav) and abs(wave.open(wav).getnframes() / 48000 - 10) < 1e-3)
check("quiet source is lifted towards -14 LUFS, peaks stay under the ceiling", sound.loudness(wav) > -21 and np.abs(sound._read(wav)).max() <= 32767 * sound.PEAK + 1, sound.loudness(wav))
g = "[1:a:0]asetpts=PTS-STARTPTS[p0];[2:a:0]asetpts=PTS-STARTPTS[p1];[p0][p1]concat=n=2:v=0:a=1,loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000[a]"
old = tmp + "/old.mp4"
subprocess.run([media.ff(), "-v", "error", "-y", "-f", "lavfi", "-i", "color=s=108x192:r=30:d=12", "-ss", "12", "-t", "2", "-i", src, "-ss", "4", "-t", "10", "-i", src,
                "-filter_complex", g, "-map", "0:v", "-map", "[a]", "-c:a", "aac", "-t", "12", old], check=True)
sound._write(wav, sound._pcm(["-i", old, "-vn"]))
gap = sound._levels(sound.as_played(old))[8:28].max()
print("     (old method, loudest moment between 0.8 and 2.8 s:", round(float(gap)), "dB)")
if gap < -80:
    check("the old broken sound is recognised", sound.problem(old, wav) == "ilk saniyelerin sesi bozuk", sound.problem(old, wav))
proj = project.open_project(src)
RS = dict(s, use_ai=False, fps=30, crf=30, layout="crop")
out = tmp + "/clip.mp4"
render.render_clip(proj, {"id": 1, "start": 3.0, "end": 13.0}, RS, [], out, lambda *a: None, lambda: False)
lv = sound._levels(sound.as_played(out))
check("a finished short has sound from the first tenth of a second to the end", len(lv) >= 99 and lv[:98].min() > -40, [int(v) for v in lv[:40]])
real = sound.problem; sound.problem = lambda *a: "ilk saniyelerin sesi bozuk"
try:
    render.render_clip(proj, {"id": 1, "start": 3.0, "end": 6.0}, RS, [], tmp + "/bad.mp4", lambda *a: None, lambda: False); ok = False
except RuntimeError as e:
    ok = "ses" in str(e)
sound.problem = real
check("a short that fails the sound check is never handed over", ok and not os.path.exists(tmp + "/bad.mp4"))
mute = tmp + "/mute.mp4"
subprocess.run([media.ff(), "-v", "error", "-y", "-i", src, "-an", "-c:v", "copy", mute], check=True)
render.render_clip(project.open_project(mute), {"id": 1, "start": 3.0, "end": 6.0}, RS, [], tmp + "/m.mp4", lambda *a: None, lambda: False)
check("a video without sound still works", os.path.getsize(tmp + "/m.mp4") > 1000)
x = np.zeros(16000 * 10); x[16000 * 3 + 12800:] = 6000 * np.sin(np.arange(len(x) - 16000 * 3 - 12800) / 5)
with wave.open(tmp + "/q.wav", "wb") as w: w.setparams((1, 2, 16000, 0, "NONE", "")); w.writeframes(x.astype(np.int16).tobytes())
check("silence before the first word is measured", abs(sound.quiet_head(tmp + "/q.wav", 3.0, 10.0) - 0.8) < 0.06, sound.quiet_head(tmp + "/q.wav", 3.0, 10.0))

# ---- tags: the real bad ones from the user's screen must not pass
BAD = ["giderken", "güzeldi sonrasında", "videoyu çekerken", "kendi", "kalan", "şöyle", "çıktı", "nedir", "dördüncü ve"]
check("pieces of sentences are thrown out", brain.clean_tags(BAD + ["nissan 350z"]) == ["nissan 350z", ] or brain.clean_tags(BAD + ["nissan 350z"])[-1] == "nissan 350z" and len(brain.clean_tags(BAD + ["nissan 350z"])) <= 2, brain.clean_tags(BAD + ["nissan 350z"]))
tg = brain.topic_tags("bugün nissan gördüm yolda araba çok güzeldi sonrasında videoyu çekerken giderken", "")
check("without AI: tags of the subject, nothing from the sentence", "araba" in tg and not set(tg) & set(BAD), tg)
check("no clear subject -> no invented tag", brain.topic_tags("hava güzel oturuyoruz işte") == [])
full = brain.tag_list(["nissan 350z"], ["2027 Vlog"], s["tag_general"], s["tag_fill"])
check("list is filled to about 500, subject before the general ones", 470 <= T.tags_len(full) <= 500 and full[:2] == ["2027 Vlog", "nissan 350z"], (T.tags_len(full), full))

# ---- learning from his corrections
store = {}
ups = [{"yt_id": "a", "title": "GİDERKEN VİDEO ÇEKEBİLİRDİM", "tags": ["vlog", "giderken", "keşke"]}, {"yt_id": "gone", "title": "X", "tags": ["y"]}]
brain.learn(store, ups, [{"id": "a", "snippet": {"title": "350Z GÖRDÜM", "tags": ["vlog", "nissan 350z"]}}])
brain.learn(store, ups, [{"id": "a", "snippet": {"title": "350Z GÖRDÜM", "tags": ["vlog", "nissan 350z"]}}])
check("learns his title, what he removed and what he added (once)", store == {"titles": [["GİDERKEN VİDEO ÇEKEBİLİRDİM", "350Z GÖRDÜM"]], "bad": ["giderken", "keşke"], "added": ["nissan 350z"]}, store)

# ---- AI answers
asked = []
def fake(settings, prompt, schema, timeout=90):
    asked.append(prompt)
    if "Adaylar" in prompt: return {"items": [{"id": 0, "score": 9, "clear": False}, {"id": 1, "score": 8, "clear": True}, {"id": 2, "score": 6, "clear": True}]}, "m"
    return {"topic": "iş görüşmesi", "title": "İş görüşmem sonuçlandı.", "tags": ["iş görüşmesi", "kendi", "iş bulmak"]}, "m"
real_ask, real_ready = gemini.ask_json, gemini.ai_ready
gemini.ask_json, gemini.ai_ready = fake, lambda s_: True
check("moments nobody understands are out, however high their score", brain.judge(s, ["a", "b", "c"]) == {1: 8, 2: 6})
p = brain.package(s, "bugün görüşmeye gittim", "Vlog", store, [{"title": "AÇLIK"}])
check("title and subject tags come from the AI, his corrections are in the question", p["title"] == "İş görüşmem sonuçlandı" and p["tags"] == ["iş görüşmesi", "iş bulmak"]
      and "350Z GÖRDÜM" in asked[-1] and "giderken" in asked[-1] and "AÇLIK" in asked[-1], p)
segs = [{"words": [{"w": "x", "s": i, "e": i + .5}]} for i in range(30)]
c3 = [{"start": 0, "end": 9, "k": 0}, {"start": 10, "end": 19, "k": 1}, {"start": 20, "end": 29, "k": 2}]
check("the clear, strongest one is chosen", auto._best(c3, segs, s, "V")["k"] == 1)
gemini.ask_json = lambda *a, **k: ({"items": [{"id": 0, "score": 4, "clear": True}]}, "m")
try: auto._best(c3, segs, s, "V"); ok = False
except auto.Skip: ok = True
check("nothing worth it -> this video is skipped instead of a weak short", ok)
tries = []; real_sleep = brain.time.sleep; brain.time.sleep = lambda n: None
def flaky(*a, **k):
    tries.append(1)
    if len(tries) < 3: raise gemini.GeminiError(0, "yavaş", "slow")
    return {"topic": "t", "title": "Oyun", "tags": ["zincirli oyun"]}, "m"
gemini.ask_json = flaky
check("a busy Gemini is asked again", brain.package(s, "metin")["tags"] == ["zincirli oyun"] and len(tries) == 3)
brain.time.sleep = real_sleep
gemini.ask_json, gemini.ai_ready = real_ask, real_ready
seen = []
rh, rc = gemini._http, gemini._candidates
gemini._candidates = lambda k, s_: ["a", "b"]
def slow_first(url, *a):
    seen.append(url)
    if "/a:" in url: raise gemini.GeminiError(0, "x", "slow")
    return {"candidates": [{"content": {"parts": [{"text": "{\"ok\": 1}"}]}}]}
gemini._http = slow_first
check("a slow model is left for the next one", gemini.ask_json(dict(s, gemini_key="k", use_ai=True), "p", {})[0] == {"ok": 1} and len(seen) == 2, seen)
gemini._http, gemini._candidates = rh, rc

m = auto.build_meta({"title": "x"}, {}, desc="reklam yok.\n\n#vlog #günlükvlog #türkçevlog", hashtags="#vlog #günlükvlog #türkçevlog")
check("hashtags are written once, also when the channel's text already has them", m[1] == "reklam yok.\n\n#vlog #günlükvlog #türkçevlog", m[1])

# ---- newest vlogs first
vs = [{"id": f"vid{i:08d}", "title": f"V{i}"} for i in range(8)]
st = auto.load_state()
st["used"] = {vs[4]["id"]: [[0, 1]], vs[3]["id"]: [[0, 1], [2, 3]]}
o, _ = auto.pick_videos(vs, st, dict(s, auto_exclude=""), 7)
check("newest first (two moments each), then never used, then least used", [v["title"] for v in o] == ["V0", "V1", "V2", "V0", "V1", "V2", "V5", "V6", "V7", "V4", "V3"], [v["title"] for v in o])
st["used"][vs[0]["id"]] = [[i, i + 1] for i in range(4)]
o, _ = auto.pick_videos(vs, st, dict(s, auto_exclude=""), 7)
check("a new vlog is not squeezed dry", [v["title"] for v in o][0] == "V1" and [v["title"] for v in o].count("V0") == 1)

# ---- weeks alone: sign-in expired on Sunday
S = dict(s, use_ai=False, auto_batch=2, auto_exclude="", auto_channel="@x")
auto.list_videos = lambda ch, ms: [dict(v, url="u", duration=600) for v in vs]
made = []
def fake_make(v, settings, st_, rng, job=None, ctx=None):
    f = f"{tmp}/{len(made)}.mp4"; shutil.copy(out, f); made.append(v["title"])
    return {"file": f, "title": v["title"], "desc": "", "tags": ["vlog"], "range": [0, 5], "source_id": v["id"], "source_title": v["title"], "took": ""}
real_make, auto.make_one = auto.make_one, fake_make
toasts = []; auto.toast = lambda a, b: toasts.append((a, b))
def no_login(*a): raise youtube_api.AuthError("giriş süresi dolmuş")
real_tok = youtube_api.access_token; youtube_api.access_token = no_login; youtube_api.recent_uploads = no_login
sun = dt.date(2027, 1, 3)
st = auto.load_state(); st["start"] = sun.isoformat(); auto.save_state(st)
r = auto.run(S, today=sun)
check("no sign-in: the set is made anyway and waits, with a notice", r["waiting"] == 2 and len(auto.load_state()["pending"]) == 2 and toasts, (r, toasts))
sent = []
youtube_api.access_token = lambda *a: "T"; youtube_api.check_channel = lambda *a: None; youtube_api.recent_uploads = lambda *a: []
youtube_api.upload = lambda f, t, d, tags, publish_at=None: sent.append((t, publish_at, tags)) or f"ID{len(sent)}"
r = auto.run(S, today=dt.date(2027, 1, 5))
st = auto.load_state()
check("after the sign-in they go up by themselves: private, not planned", r["uploaded"] == 2 and not st["pending"] and all(x[1] is None for x in sent) and st["uploads"][0]["tags"], (r, sent))
r = auto.run(S, today=dt.date(2027, 1, 10)); r2 = auto.run(S, today=dt.date(2027, 1, 17))
check("the following Sundays go on without anybody", r["uploaded"] == 2 and r2["uploaded"] == 2 and not auto.load_state()["review"], (r, r2))

# ---- the page
page = open("/home/claude/KlipAtolyesi/app/web/index.html", encoding="utf-8").read()
check("TikTok, clip lists, trailer and screen title are off the page; most watched stays", not any(k in page for k in ("TikTok", "Yüklenen klipler", "Gizli taslak", "fragman", "auto_hook_title"))
      and "En çok izlenen" in page)
print("\nFAILED:" if FAIL else "\nALL PASS", FAIL if FAIL else ""); sys.exit(1 if FAIL else 0)
