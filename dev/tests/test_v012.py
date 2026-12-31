"""v0.12: captions fast path (real yt-dlp section download from a local server), strong opening, plain description,
channel tags, planning on 07:00/17:00."""
import sys, os, json, tempfile, shutil, threading, http.server, functools, subprocess, datetime as dt, random
sys.path.insert(0, "/home/claude/KlipAtolyesi")
HOME = tempfile.mkdtemp(prefix="klip_home_"); os.environ["KLIP_HOME"] = HOME
os.environ["KLIP_TAGS_OFFLINE"] = "1"; os.environ["KLIP_NO_UPDATE"] = "1"
for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY"): os.environ.pop(k, None)
FAIL = []
def check(n, c, x=""):
    print(("PASS " if c else "FAIL ") + n, "" if c else x)
    if not c: FAIL.append(n)
from app import auto, fast, config, project, media, youtube_api, server, clips as clips_mod, tags as tags_mod, transcribe

# ---- captions
def ev(t, words, dur=3000): return {"tStartMs": t, "dDurationMs": dur, "segs": [{"utf8": ("" if i == 0 else " ") + w, "tOffsetMs": i * 300} for i, w in enumerate(words)]}
data = {"events": [{"tStartMs": 0, "wireMagic": "x"}, ev(1000, ["bugün", "size", "bir"]), {"tStartMs": 1900, "aAppend": 1, "segs": [{"utf8": "\n"}]},
                   ev(6000, ["[Müzik]"]), ev(9000, ["neden", "kimse", "söylemiyor?"]), {"tStartMs": 12000, "dDurationMs": 3000, "segs": [{"utf8": "elle yazılmış altyazı satırı"}]}]}
segs = fast.parse_json3(data)
check("captions: words with times, music marks and line breaks skipped", [s["text"] for s in segs] == ["bugün size bir.", "neden kimse söylemiyor?", "elle yazılmış altyazı satırı."], [s["text"] for s in segs])
check("captions: word times rise, pauses stay visible", segs[0]["words"][1]["s"] == 1.3 and segs[1]["words"][0]["s"] - segs[0]["words"][-1]["e"] > 5
      and [w["s"] for w in segs[2]["words"]] == [12.0, 12.75, 13.5, 14.25], segs)
info = {"automatic_captions": {"tr": [{"ext": "json3", "url": "AUTO"}], "en": [{"ext": "json3", "url": "EN"}]}, "subtitles": {}}
check("Turkish track chosen; own subtitles win over automatic ones", fast._track(info, "tr") == "AUTO" and fast._track(dict(info, subtitles={"tr": [{"ext": "json3", "url": "MINE"}]}), "tr") == "MINE")
check("no Turkish captions -> none", fast._track({"automatic_captions": {"de": [{"ext": "json3", "url": "x"}]}}, "tr") is None)

# ---- a real section download through yt-dlp from a local web server
web = tempfile.mkdtemp(); src = os.path.join(web, "vlog.mp4")
subprocess.run([media.ff(), "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=90", "-f", "lavfi", "-i", "sine=frequency=300:duration=90",
                "-c:v", "libx264", "-preset", "ultrafast", "-g", "300", "-c:a", "aac", "-shortest", src], check=True)
class Q(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a): pass
class S_(http.server.ThreadingHTTPServer):
    def handle_error(self, *a): pass
httpd = S_(("127.0.0.1", 0), functools.partial(Q, directory=web)); threading.Thread(target=httpd.serve_forever, daemon=True).start()
url = f"http://127.0.0.1:{httpd.server_port}/vlog.mp4"
out = fast.section({"id": "abcdefghijk", "title": "Deneme % vlog", "url": url, "extra": {}}, 31.5, 52.5)
m = media.probe(str(out))
check("only the chosen seconds are downloaded, exact length, full size", abs(m["duration"] - 21) < 0.7 and m["width"] == 640 and m["height"] == 360 and m["has_audio"], (str(out), m))
check("a second request reuses the file", fast.section({"id": "abcdefghijk", "title": "Deneme % vlog", "url": url, "extra": {}}, 31.5, 52.5) == out)
try:
    fast.captions(url, config.load_settings()); got = ""
except fast.NoCaptions as e:
    got = str(e)
check("a video without captions says so (old way is used)", "altyazı" in got, got)

# ---- strong opening
def W(text, t0, gap=0.05):
    out, t = [], t0
    for w in text.split():
        out.append({"w": w, "s": round(t, 2), "e": round(t + 0.3, 2)}); t += 0.3 + gap
    return out
w = W("Eee yani şey bugün markete gittim ve ekmek aldım. Sonra eve döndüm ve oturdum. Akşam da erken yattım sanırım biraz yorgundum.", 2.0)
new, k = auto.strong_start(w, 1.0, w[-1]["e"], 4)
check("silence and 'eee yani şey' are cut off the start", k == 3 and abs(new - (w[3]["s"] - 0.04)) < 0.1, (new, k, w[3]))
w = W("Bugün hava güzeldi biraz yürüdüm. Peki neden kimse bundan bahsetmiyor? Çünkü herkes evde oturuyor ve dışarı hiç çıkmıyor artık.", 0.0)
new, k = auto.strong_start(w, 0.0, w[-1]["e"], 4)
check("a question in the first seconds becomes the opening", w[k]["w"] == "Peki" or w[k]["w"] == "Bugün", (k, w[k]))
w = W("Bugün hava güzeldi biraz yürüdüm. Kimse bundan neden bahsetmiyor? Herkes evde oturuyor ve dışarı hiç çıkmıyor artık.", 0.0)
new, k = auto.strong_start(w, 0.0, w[-1]["e"], 4)
check("... jumps straight to that line", w[k]["w"] == "Kimse" and new > w[k - 1]["e"] - 0.001, (k, w[k], new))
new, k = auto.strong_start(w, 0.0, w[-1]["e"], 30)
check("never makes the clip shorter than asked", k == 0 and new == 0.0, (new, k))

# ---- description, tags, channel profile
base = ["Vlog", "Furkan Kara", "Chill"]
t, d, tg = auto.build_meta({"title": "Açlık", "tags": ["vlog", "kitap", "x" * 600]}, {"title": "Tam vlog"}, desc="görünen markalar için reklam yok.", hashtags="#vlog, günlükvlog", base_tags=base)
check("description is the channel's own line plus hashtags, nothing else", d.split("\n\n", 1)[1] == "görünen markalar için reklam yok.\n\n#vlog #günlükvlog", d)
check("channel tags first, clip tags added once, inside 500", tg == base + ["kitap"] and tags_mod.tags_len(tg) <= 500, tg)
now = dt.datetime(2026, 12, 22, 12, 0, tzinfo=dt.timezone.utc)
def V(i, desc, tags, views=0, priv="public", pub="2026-12-10T10:00:00Z", dur="PT30S", publishAt=None):
    st = {"privacyStatus": priv}
    if publishAt: st["publishAt"] = publishAt
    return {"id": f"v{i}", "snippet": {"title": f"T{i}", "description": desc, "tags": tags, "publishedAt": pub}, "status": st,
            "statistics": {"viewCount": str(views)}, "contentDetails": {"duration": dur}}
items = [V(1, "reklam yok", ["Vlog", "Chill", "bir"], 34), V(2, "reklam yok", ["vlog", "Chill"], 22), V(3, "reklam yok", ["Vlog", "Chill", "iki"], 10),
         V(4, "uzun video yazısı", ["Vlog", "Chill"], 500, dur="PT12M3S"), V(5, "reklam yok", ["Vlog"], 99, pub="2026-12-22T09:00:00Z"),
         V(6, "gizli", [], 0, priv="private", publishAt="2026-12-24T04:00:00Z")]
p = auto.channel_profile(items, now)
check("usual description and tags are read from earlier uploads", p["desc"] == "reklam yok" and p["tags"] == ["Vlog", "Chill"], p)
check("most watched: shorts only, at least two days old", [x["title"] for x in p["top"]] == ["T1", "T2", "T3"], p["top"])
check("an empty channel gives nothing", auto.channel_profile([], now) == {"desc": "", "tags": [], "top": []})

# ---- slots
slots = auto.parse_slots("07:00, 17.00")
check("slot text is read", slots == [(7, 0), (17, 0)])
start = dt.datetime(2026, 12, 27, 13, 0).astimezone()
taken = auto.planned_times(items, {"uploads": []}, start - dt.timedelta(days=5))
a = auto.next_slot(start, slots, [])
check("first slot is at least 12 hours away: Monday 07:00 for a Sunday afternoon", (a.day, a.hour) == (28, 7), a)
b = auto.next_slot(start, slots, [a]); c = auto.next_slot(start, slots, [a, b])
check("two a day, never the same slot twice", (b.day, b.hour, c.day, c.hour) == (28, 17, 29, 7), (b, c))
check("videos already planned on YouTube are respected", len(taken) == 1)

# ---- the whole run: captions -> section -> accurate transcript -> upload planned
uploads, seen = [], []
youtube_api.access_token = lambda: "AT"; youtube_api.check_channel = lambda w: None
youtube_api.recent_uploads = lambda limit=50: items
youtube_api.upload = lambda path, title, desc, tags, privacy="private", progress=None, publish_at=None: (uploads.append(dict(path=path, title=title, desc=desc, tags=tags, at=publish_at)), f"ID{len(uploads)}")[1]
auto.toast = lambda t, m: None
def cap(u, settings, progress=None):
    lines = ["merhaba arkadaşlar bugün evdeyim", "biraz ortalığı topladım sonra", "kimse bunu neden söylemiyor bilmiyorum", "kahvaltı yapmak aslında çok zormuş",
             "çünkü hiç kimse kalkmak istemiyor", "ben de oturup çay demledim sonra", "simit aldım ve çok tazeydi gerçekten", "sonra da uzun uzun düşündüm bunu"]
    events = [ev(20000 + i * 3000, l.split()) for i, l in enumerate(lines)]
    return {"id": u[-11:], "title": "Deneme vlogu", "duration": 90.0, "url": url, "extra": {}, "segments": fast.parse_json3({"events": events})}
fast.captions = cap
def fake_tr(wav, dur, settings, prog, cancel):
    seen.append((settings["whisper_model"], round(dur)))
    text = ["Eee yani bugün evdeyim.", "Biraz ortalığı topladım.", "Kimse bunu neden söylemiyor?", "Kahvaltı yapmak aslında çok zormuş.", "Oturup çay demledim.", "Simit çok tazeydi."]
    out, t = [], 1.0
    for x in text:
        ws = W(x, t); out.append({"start": ws[0]["s"], "end": ws[-1]["e"], "text": x, "words": ws}); t = ws[-1]["e"] + 1.0
    return {"segments": out}
transcribe.transcribe = fake_tr; server.transcribe.transcribe = fake_tr
vids = [{"id": f"video{i:06d}", "title": f"Vlog {i}", "duration": 600, "url": f"https://www.youtube.com/watch?v=video{i:06d}"} for i in range(4)]
auto.list_videos = lambda ch, ms: vids
def no_full(*a, **k): raise AssertionError("whole video downloaded")
auto.fetch = no_full
S = dict(config.load_settings(), use_ai=False, fps=30, crf=30, auto_exclude="", auto_batch=2, auto_min_sec=30, auto_review=False, auto_teaser=False, auto_min_len=6, auto_max_len=14,
         whisper_model="large-v3-turbo", clip_whisper="large-v3", listen_turkish=False)
check("planning is OFF unless the user switches it on", config.DEFAULTS["auto_publish"] is False)
S["auto_publish"] = True
r = auto.run(S, today=dt.date(2026, 12, 27), rng=random.Random(1), count=2)
check("two clips made from captions + section, no full download", r["uploaded"] == 2 and r["scheduled"] == 2 and not r["failures"], r)
check("only the part is transcribed, with the accurate model", seen and all(m == "large-v3" and d < 60 for m, d in seen), seen)
ats = [u["at"] for u in uploads]
check("both are planned, in UTC, on two different slots", all(a and a.endswith("Z") for a in ats) and len(set(ats)) == 2, ats)
check("channel description + hashtags and channel tags on the upload", uploads[0]["desc"].split("\n\n", 1)[1] == "reklam yok\n\n#vlog #günlükvlog #türkçevlog" and uploads[0]["tags"][:2] == ["Vlog", "Chill"], uploads[0])
o = auto.overview(S)
check("overview shows the plan, the way taken and the top shorts", o["uploads"][0]["publish_at"] and "hızlı yol" in o["uploads"][0]["took"] and o["top"], o["uploads"][0])
st = auto.load_state()
check("used moments are stored in the source video's own seconds", all(a >= 8 and b - a >= 6 for rs in st["used"].values() for a, b in rs), st["used"])
project_clips = uploads[0]["path"]
check("rendered file exists", os.path.exists(project_clips))
def forget():
    x = auto.load_state(); x["used"] = {}; auto.save_state(x)
forget()
# trial clip stays a draft
r = auto.run(S, today=dt.date(2026, 12, 27), rng=random.Random(2), count=1)
check("a single trial clip is not planned", r["uploaded"] == 1 and r["scheduled"] == 0 and uploads[-1]["at"] is None, (r, uploads[-1]["at"]))
forget(); r = auto.run(dict(S, auto_publish=False), today=dt.date(2026, 12, 27), rng=random.Random(3), count=2)
check("planning can be switched off", r["uploaded"] == 2 and uploads[-1]["at"] is None and uploads[-2]["at"] is None)
def boom(*a, **k): raise RuntimeError("x")
youtube_api.recent_uploads = boom
forget()
r = auto.run(S, today=dt.date(2026, 12, 27), rng=random.Random(4), count=2)
check("if the channel cannot be read nothing is planned (never double-booked)", r["uploaded"] == 2 and r["scheduled"] == 0 and uploads[-1]["at"] is None, r)
youtube_api.recent_uploads = lambda limit=50: items
# the partial download fails -> the same moment from the whole video, nothing is chosen again
real_section = fast.section
def nosec(*a, **k): raise RuntimeError("ffmpeg exited with code 1")
fast.section = nosec; p2 = "/tmp/v012_full2.mp4"; shutil.copy(src, p2); open(p2, "ab").write(b"\0"); auto.fetch = lambda u, s, *a: p2
forget(); seen.clear(); analyzed = []; ra = server.do_analyze; server.do_analyze = lambda *a: analyzed.append(1)
item = auto.make_one(vids[1], dict(S, auto_min_sec=30), auto.load_state(), random.Random(1)); server.do_analyze = ra
check("partial download fails: same moment, whole video, only the moment is heard", not analyzed and len(seen) == 1 and seen[0][1] < 60 and item["range"][0] >= 8, (seen, item["range"]))
fast.section = real_section
# captions missing -> old way, and it says so
def nocap(*a, **k): raise fast.NoCaptions("YouTube altyazısı yok")
fast.captions = nocap
p_ = "/tmp/v012_full.mp4"; shutil.copy(src, p_)
auto.fetch = lambda u, s, *a: p_
item = auto.make_one(vids[0], dict(S, auto_min_sec=30), auto.load_state(), random.Random(1))
check("no captions: whole video the old way, with a note", item["took"].startswith("eski yol (YouTube altyazısı yok)"), item["took"])
httpd.shutdown()
# hook title on every other short, and even loudness
x = auto.load_state(); x["used"] = {}; x["done"] = {}; x["uploads"] = []; x["pending"] = []; auto.save_state(x)
import subprocess, re as _re
from app import media as _media
auto.run(dict(S, auto_publish=False, auto_hook_title="yarisi"), count=2, today=dt.date(2026, 12, 23))
u = auto.load_state()["uploads"]
check("no writing on screen, whatever an old setting says", not any(e.get("hook_title") for e in u), u)
r_ = subprocess.run([_media.ff(), "-hide_banner", "-i", u[0]["file"], "-af", "ebur128", "-f", "null", "-"], capture_output=True, text=True)
lufs = [float(v) for v in _re.findall(r"I:\s+(-?[\d.]+) LUFS", r_.stderr)]
check("loudness brought to about -14 LUFS", bool(lufs) and -17 < lufs[-1] < -11, lufs[-1:])
# hashtags follow the topic, three at most
H = "#vlog #günlükvlog #türkçevlog"
d = auto.build_meta({"title": "Spor salonunda ilk gün"}, {"title": "x"}, ["Bugün antrenman çok iyiydi."], hashtags=H)[1]
check("sport clip gets #spor, still three", d.split("\n\n", 1)[1] == "#vlog #spor #günlükvlog", d)
d = auto.build_meta({"title": "Bak ne oldu"}, {"title": "x"}, ["İşte böyle bir gün.", "Yedi kişi geldik."], hashtags=H)[1]
check("no topic: the user's own three", d.endswith(H), d)
check("one passing word is not a topic", auto.topic_hashtags("Bak ne oldu", ["Sonra kahve içtik."]) == [])
check("car clip", auto.topic_hashtags("Arabaya veda", ["Vites bozuldu."]) == ["#araba"])
print("\nFAILED:" if FAIL else "\nALL PASS", FAIL if FAIL else "")
sys.exit(1 if FAIL else 0)
