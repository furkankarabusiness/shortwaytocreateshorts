"""v0.11.0: Shorts logic in clip picking, automatic mode (different videos, weekly Sunday set, exclusions, private upload, report, notifications)."""
import sys, os, json, time, tempfile, shutil, threading, http.server, datetime as dt, random, urllib.request
sys.path.insert(0, "/home/claude/KlipAtolyesi")
HOME = tempfile.mkdtemp(prefix="klip_home_"); os.environ["KLIP_HOME"] = HOME
os.environ["KLIP_TAGS_OFFLINE"] = "1"; os.environ["KLIP_FAST_OFF_TEST"] = "1"; os.environ["KLIP_NO_UPDATE"] = "1"; os.environ["KLIP_YT_CHUNK"] = str(256 * 1024)
FAIL = []
def check(n, c, x=""):
    print(("PASS " if c else "FAIL ") + n, "" if c else x)
    if not c: FAIL.append(n)

# ---------------- fake YouTube (token, channel, resumable upload)
rec = {"meta": [], "puts": 0, "bytes": {}, "n": 0, "auth": [], "limit": None}
class H(http.server.BaseHTTPRequestHandler):
    def _j(self, code, obj, hdr=None):
        b = json.dumps(obj).encode(); self.send_response(code); self.send_header("Content-Type", "application/json")
        for k, v in (hdr or {}).items(): self.send_header(k, v)
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        rec["auth"].append(self.headers.get("Authorization"))
        if self.path.startswith("/youtube/v3/channels"): return self._j(200, {"items": [{"snippet": {"title": "Furkan Kara Vlog"}}]})
        self._j(404, {})
    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0); body = self.rfile.read(n)
        if self.path.startswith("/token"):
            return self._j(200, {"access_token": "AT", "refresh_token": "RT", "expires_in": 3600})
        if self.path.startswith("/upload/youtube/v3/videos"):
            if rec["limit"] is not None and len(rec["meta"]) >= rec["limit"]:
                return self._j(403, {"error": {"message": "The user has exceeded the number of videos they may upload. (uploadLimitExceeded)"}})
            rec["meta"].append(json.loads(body)); rec["n"] += 1; sid = rec["n"]
            return self._j(200, {}, {"Location": f"http://127.0.0.1:{self.server.server_port}/session/{sid}"})
        self._j(404, {})
    def do_PUT(self):
        n = int(self.headers.get("Content-Length") or 0); body = self.rfile.read(n); sid = int(self.path.rsplit("/", 1)[1])
        a, b, tot = [int(x) for x in self.headers["Content-Range"].replace("bytes ", "").replace("/", "-").split("-")]
        rec["puts"] += 1; rec["bytes"][sid] = rec["bytes"].get(sid, 0) + len(body)
        if b + 1 < tot:
            self.send_response(308); self.send_header("Range", f"bytes=0-{b}"); self.send_header("Content-Length", "0"); self.end_headers(); return
        self._j(200, {"id": f"VID{sid}"})
    def log_message(self, *a): pass
fake = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=fake.serve_forever, daemon=True).start()
os.environ["KLIP_YT_BASE"] = f"http://127.0.0.1:{fake.server_port}"; os.environ["KLIP_YT_TOKEN_URL"] = f"http://127.0.0.1:{fake.server_port}/token"

from app import config, project, clips as clips_mod, auto, youtube_api, server, tags as tags_mod
import webbrowser

# ---------------- 1) Shorts logic in clip picking
def W(t, s):
    out, x = [], s
    for w in t.split(): out.append({"w": w, "s": round(x, 2), "e": round(x + 0.3, 2)}); x += 0.35
    return out
filler = W("Yani şey bugün sizinle merhaba diyorum neyse devam ediyorum " * 3, 0)
strong = W("Aslında bunu kimseye söylemedim ama hayatımı değiştiren şey çok basitti " * 6, 100)
check("filler opening scores lower than a strong, 20-40 s opening", clips_mod.shorts_adjust(filler, 0, 9.5) < clips_mod.shorts_adjust(strong, 100, 130))
p = clips_mod.build_prompt({"segments": [{"start": 0, "end": 1, "text": "x", "words": []}]}, 60, 3, 20, 45)
check("prompt carries the Shorts rules (swipe-away, first 10 s, 20-40 s, loop-friendly ending)", all(k in p for k in ("SHORTS MANTIĞI", "kaydır", "ilk ~10 saniye", "20-40 saniye", "başa dönünce")))
allw = filler + strong
items = [{"start": 0.0, "end": 9.5, "title": "a", "score": 8}, {"start": 100.0, "end": 128.0, "title": "b", "score": 7}]
cl = clips_mod.build_clips(items, allw, 200, 5, 60, 2)
check("same raw score: the strong 20-40 s clip is ranked above the filler one", cl and cl[0]["title"] == "b", [(c["title"], c["score"]) for c in cl])

# ---------------- 2) YouTube API: login, token refresh, resumable upload in several chunks
youtube_api._dir().joinpath("client.json").write_text(json.dumps({"installed": {"client_id": "cid", "client_secret": "sec"}}), encoding="utf-8")
def fake_browser(url):
    import urllib.parse as up
    q = up.parse_qs(up.urlparse(url).query); red = q["redirect_uri"][0]
    check("login uses PKCE and asks for upload scope", q.get("code_challenge_method") == ["S256"] and "youtube.upload" in q["scope"][0])
    threading.Thread(target=lambda: urllib.request.urlopen(red + "/?code=abc").read(), daemon=True).start()
webbrowser.open = fake_browser
name = youtube_api.login()
check("login stores a token and returns the channel title", name == "Furkan Kara Vlog" and youtube_api.access_token() == "AT", name)
video = "/tmp/auto_test_src.mp4"; shutil.copy("/tmp/vlog_src.mp4", video)
junk = "/tmp/auto_junk.bin"; open(junk, "wb").write(os.urandom(700 * 1024))
vid = youtube_api.upload(junk, "T" * 150, "açıklama", ["a", "b c"])
check("upload returns an id, sends in chunks, is PRIVATE with title cut to 100", vid.startswith("VID") and rec["puts"] >= 3 and rec["meta"][-1]["status"]["privacyStatus"] == "private"
      and len(rec["meta"][-1]["snippet"]["title"]) == 100 and rec["meta"][-1]["snippet"]["tags"] == ["a", "b c"], (rec["puts"], rec["meta"][-1]))
check("upload sends the whole file", rec["bytes"][rec["n"]] == 700 * 1024, rec["bytes"])
rec["meta"].clear()

# ---------------- 3) helpers: exclusions, weekly set, different videos
vs = [{"id": f"vid{i:08d}x"[:11], "title": t, "url": f"https://www.youtube.com/watch?v=vid{i:08d}x"[:43]} for i, t in enumerate(
      ["Sabah rutinim", "Kolajen denedim", "İzmir günlüğü", "Özel video", "Spor sonrası"])]
check("exclusion by title part (case/diacritic tolerant)", auto.excluded(vs[3], "özel") and auto.excluded(vs[3], "ÖZEL VİDEO") and not auto.excluded(vs[0], "özel"))
check("exclusion by id and by link", auto.excluded(vs[1], vs[1]["id"]) and auto.excluded(vs[1], "https://youtu.be/" + vs[1]["id"]) and not auto.excluded(vs[0], "https://youtu.be/" + vs[1]["id"]))
mine = ["DRIFT YARIŞMASINA GİTTİK", "babişkolarla snapchat", "FİNAL HER ŞEYDEN ÖNEMLİDİR", "GECELER KARA TREN", "Ilgaz Anadolu’nun, sen yüce bir dağısın", "KERİFORNİCATİON"]
miss = [t for t in mine if not auto.excluded({"id": "x" * 11, "title": t}, config.DEFAULTS["auto_exclude"])]
check("the six videos the user excluded are excluded by default (curly apostrophe, dotted I)", not miss, miss)
check("a normal vlog is not excluded by the default list", not auto.excluded(vs[0], config.DEFAULTS["auto_exclude"]))
S = dict(config.load_settings(), auto_exclude="özel video", auto_batch=3, auto_gap_days=14)
st = auto.load_state()
order, nx = auto.pick_videos(vs, st, S, 2, random.Random(1), log_fn=lambda m: None)
check("excluded video never picked, the rest are all there", nx == 1 and {v["id"] for v in order} == {v["id"] for v in vs} - {vs[3]["id"]})
st["done"][vs[0]["id"]] = {"title": "x", "date": dt.date.today().isoformat()}
order, _ = auto.pick_videos(vs, st, S, 2, random.Random(2), log_fn=lambda m: None)
check("newest first; a video used lately still has its turn", [v["id"] for v in order][:1] == [vs[0]["id"]] and len(order) >= 4, order)
sun = dt.date(2026, 12, 27)
check("a week starts on Sunday", auto.period_start(sun) == sun and auto.period_start(dt.date(2027, 1, 2)) == sun and auto.next_sunday(dt.date(2026, 12, 22)) == sun and auto.next_sunday(sun) == sun)
st = auto.load_state(); st["start"] = sun.isoformat()
check("nothing before the first scheduled Sunday", auto.quota(st, S, dt.date(2026, 12, 23)) == 0 and auto.quota(st, S, sun) == 3)
st["uploads"] = [{"kind": "elle", "period": "", "date": "2026-12-27"}, {"kind": "haftalik", "period": "2026-12-27", "date": "2026-12-27"}]
st["pending"] = [{"kind": "haftalik", "period": "2026-12-27"}]
check("manual clips do not count, uploaded and waiting scheduled ones do", auto.quota(st, S, dt.date(2026, 12, 28)) == 1)
check("next Sunday is a new set", auto.quota(st, S, dt.date(2027, 1, 3)) == 3)
t, d, tg = auto.build_meta({"title": "Sabah rutinim", "tags": ["shorts", "sabah rutini"], "copy": {"title": "Sabah rutinim nasıl", "desc": "Sabah rutinim\n\n#Shorts #sabah"}}, {"title": "Tam vlog adı"})
check("meta: no machine-written description, tags passed on", d == "Vlogun tamamı: Tam vlog adı" and tg == ["shorts", "sabah rutini"], (t, d))
check("title is CAPITAL letters with Turkish dots", t in ("SABAH RUTİNİM", "SABAH RUTİNİM NASIL"), t)
check("capitals can be switched off", auto.build_meta({"title": "Sabah rutinim"}, {}, upper=False)[0] == "Sabah rutinim")

# ---------------- 3b) title style: short, clear, curious
tc = auto.pick_title({"title": "Bugün sizlere çok uzun bir başlık ile vlog çektim ve anlatıyorum", "hook": "Bunu kimse bilmiyor", "copy": {"title": "Merhaba arkadaşlar bugün"}})
check("long/greeting titles lose to a short curious one", tc == "Bunu kimse bilmiyor", tc)
tq = auto.pick_title({"title": "Sabah rutinim"}, ["Sabah 5te ne oldu?", "Çay içtim ve"])
check("a punchy line said in the clip can become the title", tq == "Sabah 5te ne oldu?", tq)
check("a title never ends on a dangling word or a full stop", auto.pick_title({"title": "Pişman oldum."}) == "Pişman oldum" and auto.title_score("Kahvaltı sofrası ve") < auto.title_score("Kahvaltı sofrası"))
check("title is capped at 100 chars", len(auto.pick_title({"title": "a " * 80})) <= 100)
check("default channel is the user's channel", config.DEFAULTS["auto_channel"].endswith("@furkankaramemories"))
p2 = clips_mod.build_prompt({"segments": [{"start": 0, "end": 1, "text": "x", "words": []}]}, 60, 3, 20, 45)
check("prompt asks for short, curiosity-waking titles", "MERAK UYANDIRAN" in p2 and "Nasıl işsiz kaldım" in p2)

# ---------------- 4) a full automatic run (real render/tags, fake channel + fake YouTube)
srcs = {}
for i, v in enumerate(vs):
    p_ = f"/tmp/auto_src_{i}.mp4"; shutil.copy("/tmp/vlog_src.mp4", p_); srcs[v["id"]] = p_
auto.list_videos = lambda ch, ms: [dict(v, duration=600) for v in vs]
auto.fetch = lambda url, settings, *a: srcs[url.split("v=")[1]]
sents = ["Aslında bugün size çok güzel bir kahvaltı sofrası hazırladım.", "Kahvaltı sofrası için simit aldım ama simit çok tazeydi.",
         "Sonra çay demledim, çay gerçekten çok güzel oldu.", "Kahvaltı sofrası tamam, simit ve çay hazır, afiyet olsun."]
segs, t_ = [], 0.2
for s_ in sents:
    ws, st_ = [], t_
    for w in s_.split(): ws.append({"w": w, "s": round(t_, 3), "e": round(t_ + 0.30, 3)}); t_ += 0.36
    segs.append({"start": st_, "end": round(t_, 3), "text": s_, "words": ws}); t_ += 0.4
def fake_analyze(job, proj, settings):
    tr = {"language": "tr", "model": "x", "segments": segs}; project.save_transcript(proj, tr, project.transcript_sig(settings))
    found, _ = clips_mod.choose(tr, proj["duration"], settings, None, lambda m, f: None)
    with server.LOCK:
        for c in found: c["id"] = proj["next_id"]; proj["next_id"] += 1
        for c in found: c["ov"] = {"layout": "blur", "allow_pad": True, "zoom": 1.1}
        proj["clips"] = found; project.save(proj)
server.do_analyze = fake_analyze
_render_seen = []
_real_render = server.do_render
def spy_render(job, proj, settings, ids):
    _render_seen.append((settings.get("layout"), settings.get("allow_pad"), [dict(c.get("ov") or {}) for c in proj["clips"] if c["id"] in ids]))
    return _real_render(job, proj, settings, ids)
server.do_render = spy_render
_real_hear = auto.hear; auto.hear = lambda *a, **k: {}
toasts = []; auto.toast = lambda t, m: toasts.append((t, m))
S = dict(config.load_settings(), use_ai=False, fps=30, crf=28, auto_channel="https://www.youtube.com/@x", auto_exclude="özel video",
         auto_batch=3, auto_min_sec=5, auto_min_len=3, auto_max_len=6, auto_gap_days=14, auto_whisper="", auto_fast=False, auto_review=False, auto_teaser=False)
rec["meta"].clear()
D = dt.date
# one test clip right now (the button)
r = auto.run(S, today=D(2026, 12, 22), rng=random.Random(5), count=1)
st = auto.load_state()
check("'1 deneme klibi' uploads exactly one", r["uploaded"] == 1 and len(rec["meta"]) == 1 and st["uploads"][0]["kind"] == "elle", r)
m0 = rec["meta"][0]
check("trial clip: private draft with tags, CAPITAL title, plain hashtags", m0["status"]["privacyStatus"] == "private" and "publishAt" not in m0["status"] and m0["snippet"]["tags"]
      and m0["snippet"]["title"] == auto.tr_upper(m0["snippet"]["title"]) and m0["snippet"]["description"].startswith("Vlogun tamamı: ") and m0["snippet"]["description"].endswith("\n\n#vlog #yemek #günlükvlog"), m0)
check("general Shorts tags are on the uploaded video", "shorts" in [x.lower() for x in m0["snippet"]["tags"]], m0["snippet"]["tags"])
check("auto mode renders FULL-frame crops: no blur layout, no padding, clip-level blur override removed",
      _render_seen and all(l == "crop" and a is False and all("layout" not in o and "allow_pad" not in o for o in ovs) for l, a, ovs in _render_seen), _render_seen)
# schedule switched on: Tuesday 22 -> first run Sunday 27
reg = []
auto.winsys.register_task = lambda t: reg.append(t); auto.winsys.unregister_task = lambda: reg.append("off")
auto.set_schedule(True, "09:00", today=D(2026, 12, 22))
o = auto.overview(S, today=D(2026, 12, 22))
check("schedule on: task registered, first run is Sunday 27 Dec", reg == ["09:00"] and o["on"] and o["next_run"] == "2026-12-27", o)
r = auto.run(S, today=D(2026, 12, 23), rng=random.Random(6))
check("scheduled run before the first Sunday does nothing", r["uploaded"] == 0 and len(rec["meta"]) == 1, r)
r = auto.run(S, today=D(2026, 12, 27), rng=random.Random(7))
st = auto.load_state()
week = [u for u in st["uploads"] if u["kind"] == "haftalik"]
check("Sunday: the whole set is uploaded", r["uploaded"] == 3 and len(week) == 3, r)
check("at most two clips of a set come from the same video, never an excluded one", max(sum(1 for u in week if u["source_id"] == x["id"]) for x in vs) <= 2 and vs[3]["id"] not in {u["source_id"] for u in week}, week)
check("notification says how many are waiting in Studio", any("3 klip" in m for t, m in toasts), toasts)
check("the next day nothing more is made", auto.run(S, today=D(2026, 12, 28), rng=random.Random(8))["uploaded"] == 0)
check("report file lists the uploads with Studio links", "studio.youtube.com/video/VID" in (auto._dir() / "rapor.txt").read_text(encoding="utf-8"))
# YouTube's daily limit in the middle of the next set -> rendered clip waits, sent later without rendering again
rec["limit"] = len(rec["meta"]) + 1; renders = len(_render_seen)
r = auto.run(S, today=D(2027, 1, 3), rng=random.Random(9))
st = auto.load_state()
check("upload limit: one sent, one rendered and waiting, then stop", r["uploaded"] == 1 and r["limit"] and len(st["pending"]) == 1 and len(_render_seen) == renders + 2, (r, st["pending"]))
rec["limit"] = None
r = auto.run(S, today=D(2027, 1, 4), rng=random.Random(10))
st = auto.load_state()
check("next day: the waiting one goes up first and the set is completed", r["uploaded"] == 2 and not st["pending"] and len(_render_seen) == renders + 3
      and sum(1 for u in st["uploads"] if u.get("period") == "2027-01-03") == 3, (r, len(_render_seen) - renders))
check("renders stay on disk (nothing is deleted)", all(os.path.exists(u["file"]) for u in st["uploads"]))
dry = auto.run(dict(S, auto_exclude="özel video"), today=D(2027, 1, 5), dry=True, rng=random.Random(1), count=14)
check("'listeyi göster' lists picks and left-out videos, uploads nothing", len(dry["would"]) == 4 and dry["left_out"] == ["Özel video"] and dry["videos"] == 5 and len(rec["meta"]) == 7, (dry, len(rec["meta"])))
# more clips than videos: still different moments, no crash, never the same moment twice
st = auto.load_state(); st["used"] = {}; auto.save_state(st)
r = auto.run(S, today=D(2027, 1, 6), rng=random.Random(2), count=6)
st = auto.load_state()
rng_ = {}
for u in st["uploads"]: rng_.setdefault(u["source_id"], []).append(u["file"])
check("asking for more clips than videos does not crash", r["uploaded"] >= 4, r)
check("no moment of a video is used twice", all(not auto._overlaps({"start": a, "end": b}, rs[:i] + rs[i+1:]) for rs in st["used"].values() for i, (a, b) in enumerate(rs)), st["used"])
auto.set_schedule(False, "09:00", today=D(2027, 1, 6))
check("schedule off", reg[-1] == "off" and not auto.overview(S)["on"])

# ---------------- 5) sign-in gone -> said BEFORE hours of work
os.remove(youtube_api._dir() / "token.json"); renders = len(_render_seen)
try:
    auto.run(S, today=D(2027, 1, 10), rng=random.Random(2), count=1); check("missing sign-in is reported", False)
except youtube_api.AuthError as e:
    check("missing sign-in is reported at once, nothing rendered", "bağlan" in str(e) and len(_render_seen) == renders, str(e))
check("--durum works without network", auto.main(["--durum"]) == 0)

# ---------------- 6) the app's routes for the buttons
httpd = server.QuietServer(("127.0.0.1", 0), server.Handler); threading.Thread(target=httpd.serve_forever, daemon=True).start()
server.STATE["port"] = httpd.server_port
def call(path, body=None):
    req = urllib.request.Request(f"http://127.0.0.1:{httpd.server_port}{path}", None if body is None else json.dumps(body).encode(), {"X-Klip": "1"} if body is not None else {})
    try:
        with urllib.request.urlopen(req, timeout=300) as r_: return r_.status, json.load(r_)
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())
c, o = call("/api/auto")
check("status route", c == 200 and o["client"] and not o["signed_in"] and o["uploads"], o)
c, o = call("/api/auto/client", {"text": "{}"})
check("wrong client file is refused with a clear message", c == 400 and "Masaüstü" in o["error"], o)
c, o = call("/api/auto/client", {"text": json.dumps({"installed": {"client_id": "a", "client_secret": "b"}})})
check("right client file is stored", c == 200, o)
c, o = call("/api/auto/run", {"count": 1})
check("run without sign-in: refused at once", c == 400 and "bağlan" in o["error"], o)
c, o = call("/api/auto/login", {})
for _ in range(100):
    j = call("/api/job/" + o["job"])[1]
    if j["state"] != "running": break
    time.sleep(0.2)
check("'YouTube'a bağlan' button signs in", j["state"] == "done" and j["result"]["channel"] == "Furkan Kara Vlog" and call("/api/auto")[1]["channel"] == "Furkan Kara Vlog", j)
rec["meta"].clear()
config.save_settings({k: S[k] for k in ("auto_review", "auto_teaser", "auto_fast", "auto_exclude", "auto_min_sec", "auto_min_len", "auto_max_len", "use_ai", "fps", "crf")})
c, o = call("/api/auto/run", {"count": 1})
for _ in range(600):
    j = call("/api/job/" + o["job"])[1]
    if j["state"] != "running": break
    time.sleep(0.2)
check("'1 deneme klibi' button: job finishes and uploads one private video", j["state"] == "done" and j["result"]["uploaded"] == 1 and len(rec["meta"]) == 1, j)
c, o = call("/api/auto/schedule", {"on": True, "time": "25:00"})
check("bad time refused", c == 400, o)
httpd.shutdown()

# ---------------- 5) wrong channel: nothing is uploaded
tokf = youtube_api._dir() / "token.json"
tk = json.loads(tokf.read_text(encoding="utf-8")); tk.update(channel="furkyeah", handle="@furkyeah", channel_id="UC" + "a" * 22); tokf.write_text(json.dumps(tk), encoding="utf-8")
W_ = dict(S, auto_channel="https://www.youtube.com/@furkankaramemories/videos")
n0 = len(rec["meta"]); n1 = len(_render_seen)
try:
    auto.run(W_, today=D(2027, 1, 7), rng=random.Random(3), count=1); err = ""
except youtube_api.AuthError as e:
    err = str(e)
check("another channel signed in: stops BEFORE any work, names both channels", "furkyeah" in err and "@furkankaramemories" in err and len(rec["meta"]) == n0 and len(_render_seen) == n1, err)
check("the overview marks the wrong channel", auto.overview(W_)["wrong"] and not auto.overview(dict(S, auto_channel="@FurkYeah"))["wrong"])
check("channel compare: id links, and unknown handle never blocks",
      youtube_api.wrong_channel("https://www.youtube.com/channel/UC" + "b" * 22, {"channel_id": "UC" + "a" * 22})
      and not youtube_api.wrong_channel("@furkankaramemories", {"handle": ""}))

auto.hear = _real_hear
# ---------------- 6) speed: small model reads the whole vlog, the accurate one only the chosen seconds
from app import transcribe
used_models, sliced = [], []
def fake_analyze2(job, proj, settings):
    used_models.append(settings.get("whisper_model"))
    media_wav = project.proj_dir(proj) / "audio.wav"
    import wave
    with wave.open(str(media_wav), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000); w.writeframes(b"\0\0" * int(16000 * proj["duration"]))
    fake_analyze(job, proj, settings)
    with server.LOCK:
        for c in proj["clips"]: c["text_override"] = "kaba metin"
def fake_tr(wav, dur, settings, prog, cancel):
    import wave
    with wave.open(str(wav), "rb") as w: sliced.append((settings["whisper_model"], w.getnframes() / w.getframerate(), dur))
    ws = [{"w": "Düzgün", "s": 0.5, "e": 1.0}, {"w": "altyazı", "s": 1.1, "e": 1.6}, {"w": "geldi.", "s": 1.7, "e": 2.6}]
    return {"segments": [{"start": 0.5, "end": 2.6, "text": "Düzgün altyazı geldi.", "words": ws}]}
server.do_analyze = fake_analyze2; transcribe.transcribe = fake_tr; auto.transcribe.transcribe = fake_tr
p_ = "/tmp/auto_src_fast.mp4"; shutil.copy("/tmp/vlog_src.mp4", p_)
with open(p_, "ab") as f: f.write(b"\0" * 64)
auto.fetch = lambda url, settings, *a: p_
st = auto.load_state(); st["used"] = {}; auto.save_state(st)
S2 = dict(S, whisper_model="large-v3-turbo", auto_whisper="small", clip_whisper="large-v3", listen_turkish=False)
item = auto.make_one(dict(vs[0], id="fastvideo01"), S2, auto.load_state(), random.Random(1))
check("whole video with the small model, chosen part with the accurate one", used_models == ["small"] and len(sliced) == 1 and sliced[0][0] == "large-v3"
      and sliced[0][1] <= item["range"][1] - item["range"][0] + 4.5, (used_models, sliced, item["range"]))
pr = project.open_project(p_); words = [w["w"] for seg in project.load_transcript(pr)["segments"] for w in seg["words"]]
done_clip = [c for c in pr["clips"] if c.get("versions")][0]
check("captions use the accurate words, the rough override is gone", "Düzgün" in words and not done_clip.get("text_override"), (words, done_clip.get("text_override")))
check("each upload reports where the time went", "seçme" in item["took"] and "video" in item["took"] and os.path.exists(item["file"]), item.get("took"))
used_models.clear(); sliced.clear()
auto.make_one(dict(vs[0], id="fastvideo02"), dict(S2, auto_whisper=""), auto.load_state(), random.Random(1))
check("fast mode can be switched off", used_models == ["large-v3-turbo"] and len(sliced) == 1, (used_models, sliced))

print("\nFAILED:" if FAIL else "\nALL PASS", FAIL if FAIL else "")
sys.exit(1 if FAIL else 0)
