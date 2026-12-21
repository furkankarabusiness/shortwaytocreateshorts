"""v0.10.0: Shorts logic in clip picking, automatic mode (different videos, quota, exclusions, private upload, report, notifications)."""
import sys, os, json, time, tempfile, shutil, threading, http.server, datetime as dt, random, urllib.request
sys.path.insert(0, "/home/claude/KlipAtolyesi")
HOME = tempfile.mkdtemp(prefix="klip_home_"); os.environ["KLIP_HOME"] = HOME
os.environ["KLIP_TAGS_OFFLINE"] = "1"; os.environ["KLIP_YT_CHUNK"] = str(256 * 1024)
FAIL = []
def check(n, c, x=""):
    print(("PASS " if c else "FAIL ") + n, "" if c else x)
    if not c: FAIL.append(n)

# ---------------- fake YouTube (token, channel, resumable upload)
rec = {"meta": [], "puts": 0, "bytes": {}, "n": 0, "auth": []}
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

# ---------------- 3) helpers: exclusions, quota, different videos
vs = [{"id": f"vid{i:08d}x"[:11], "title": t, "url": f"https://www.youtube.com/watch?v=vid{i:08d}x"[:43]} for i, t in enumerate(
      ["Sabah rutinim", "Kolajen denedim", "İzmir günlüğü", "Özel video", "Spor sonrası"])]
check("exclusion by title part (case/diacritic tolerant)", auto.excluded(vs[3], "özel") and auto.excluded(vs[3], "ÖZEL VİDEO") and not auto.excluded(vs[0], "özel"))
check("exclusion by id and by link", auto.excluded(vs[1], vs[1]["id"]) and auto.excluded(vs[1], "https://youtu.be/" + vs[1]["id"]) and not auto.excluded(vs[0], "https://youtu.be/" + vs[1]["id"]))
st = auto.load_state(); S = dict(config.load_settings(), auto_exclude="özel video", auto_per_day=2, auto_week_cap=3, auto_gap_days=14)
order, nx = auto.pick_videos(vs, st, S, 2, random.Random(1), log_fn=lambda m: None)
check("excluded video never picked, the rest are all there", nx == 1 and len(order) == 4 and vs[3] not in order)
st["done"][vs[0]["id"]] = {"title": "x", "date": dt.date.today().isoformat()}
order, _ = auto.pick_videos(vs, st, S, 2, random.Random(2), log_fn=lambda m: None)
check("a video used lately goes to the back", order[-1]["id"] == vs[0]["id"])
st = auto.load_state()
d1 = dt.date(2026, 12, 21)                                          # a Monday
st["uploads"] = [{"date": "2026-12-21", "yt_id": "a", "title": "t", "source_id": "s", "source_title": "s", "file": "f"}]
check("quota: per-day and per-week limits (2/day, 3/week)", auto.quota(st, S, d1)[0] == 1 and auto.quota(st, dict(S, auto_week_cap=1), d1)[0] == 0 and auto.quota(st, S, dt.date(2026, 12, 22))[0] == 2)
check("quota: a new week starts clean", auto.quota(st, S, dt.date(2026, 12, 28))[0] == 2)
t, d, tg = auto.build_meta({"title": "Sabah rutinim", "tags": ["shorts", "sabah rutini"], "copy": {"title": "Sabah rutinim nasıl", "desc": "Sabah rutinim\n\n#Shorts #sabah"}}, {"title": "Tam vlog adı"})
check("meta: source video named before the hashtag line, tags passed on", d.endswith("#Shorts #sabah") and "Tam video: Tam vlog adı" in d and tg == ["shorts", "sabah rutini"] and t in ("Sabah rutinim nasıl", "Sabah rutinim"), (t, d))

# ---------------- 3b) title style: short, clear, curious
tc = auto.pick_title({"title": "Bugün sizlere çok uzun bir başlık ile vlog çektim ve anlatıyorum", "hook": "Bunu kimse bilmiyor", "copy": {"title": "Merhaba arkadaşlar bugün"}})
check("long/greeting titles lose to a short curious one", tc == "Bunu kimse bilmiyor", tc)
tq = auto.pick_title({"title": "Sabah rutinim"}, ["Sabah 5te ne oldu?", "Çay içtim ve"])
check("a punchy line said in the clip can become the title", tq == "Sabah 5te ne oldu?", tq)
check("a title never ends on a dangling word or a full stop", auto.pick_title({"title": "Pişman oldum."}) == "Pişman oldum" and auto.title_score("Kahvaltı sofrası ve") < auto.title_score("Kahvaltı sofrası"))
check("title is capped at 100 chars", len(auto.pick_title({"title": "a " * 80})) <= 100)
check("default channel is the user's channel", config.DEFAULTS["auto_channel"].endswith("@furkankaramemories"))
p2 = clips_mod.build_prompt({"segments": [{"start": 0, "end": 1, "text": "x", "words": []}]}, 60, 3, 20, 45)
check("prompt asks for short, curiosity-waking titles", "MERAK UYANDIRAN" in p2 and "Bunu kimse bilmiyor" in p2)

# ---------------- 4) a full automatic run (real render/tags, fake channel + fake YouTube)
srcs = {}
for i, v in enumerate(vs):
    p_ = f"/tmp/auto_src_{i}.mp4"; shutil.copy("/tmp/vlog_src.mp4", p_); srcs[v["id"]] = p_
auto.list_videos = lambda ch, ms: [dict(v, duration=600) for v in vs]
auto.fetch = lambda url, settings: srcs[url.split("v=")[1]]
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
toasts = []; auto.toast = lambda t, m: toasts.append((t, m))
S = dict(config.load_settings(), use_ai=False, fps=30, crf=28, auto_channel="https://www.youtube.com/@x", auto_exclude="özel video",
         auto_per_day=2, auto_week_cap=3, auto_min_sec=5, auto_min_len=3, auto_max_len=6, auto_gap_days=14)
rec["meta"].clear()
r = auto.run(S, today=dt.date(2026, 12, 21), rng=random.Random(5))
st = auto.load_state()
check("run 1: two shorts uploaded", r["uploaded"] == 2 and len(rec["meta"]) == 2, r)
check("the two shorts come from DIFFERENT videos", len({u["source_id"] for u in st["uploads"]}) == 2 and "özel video" not in [u["source_title"].lower() for u in st["uploads"]], st["uploads"])
m0 = rec["meta"][0]
check("uploaded private with tags, title and 'Tam video:' line in the description", m0["status"]["privacyStatus"] == "private" and m0["snippet"]["tags"] and m0["snippet"]["title"] and "Tam video:" in m0["snippet"]["description"], m0)
check("general Shorts tags are on the uploaded video", "shorts" in [x.lower() for x in m0["snippet"]["tags"]], m0["snippet"]["tags"])
check("auto mode renders FULL-frame crops: no blur layout, no padding, clip-level blur override removed",
      _render_seen and all(l == "crop" and a is False and all("layout" not in o and "allow_pad" not in o for o in ovs) for l, a, ovs in _render_seen), _render_seen)
check("report file lists the uploads with Studio links", "studio.youtube.com/video/VID" in (auto._dir() / "rapor.txt").read_text(encoding="utf-8"))
r2 = auto.run(S, today=dt.date(2026, 12, 21), rng=random.Random(6))
check("run again the same day: nothing more is uploaded", r2["uploaded"] == 0 and len(rec["meta"]) == 2, r2)
r3 = auto.run(S, today=dt.date(2026, 12, 22), rng=random.Random(7))
st = auto.load_state()
check("next day: the week cap (3) stops at one more", r3["uploaded"] == 1 and len(st["uploads"]) == 3, r3)
used_today = [u["source_id"] for u in st["uploads"] if u["date"] == "2026-12-22"]
first_two = [u["source_id"] for u in st["uploads"] if u["date"] == "2026-12-21"]
check("next day uses the video that was not used yet", used_today and used_today[0] not in first_two, (used_today, first_two))
check("weekly notification (week cap reached), once", sum(1 for t, m in toasts if "Bu hafta 3 klip" in m) == 1, toasts)
check("files in the output folder are untouched (renders stay on disk)", all(os.path.exists(u["file"]) for u in st["uploads"]))
dry = auto.run(dict(S, auto_week_cap=14), today=dt.date(2026, 12, 29), dry=True, rng=random.Random(1))
check("dry run lists the choice and uploads nothing", len(dry["would"]) == 2 and len(rec["meta"]) == 3, dry)

# ---------------- 5) sign-in gone -> clear message, notification, nothing uploaded
os.remove(youtube_api._dir() / "token.json"); toasts.clear()
try:
    auto.run(S, today=dt.date(2027, 1, 5), rng=random.Random(2)); check("missing sign-in is reported", False)
except youtube_api.AuthError as e:
    check("missing sign-in is reported (AuthError + notification)", "giriş" in str(e).lower() and any("giriş" in t.lower() for t, m in toasts), (str(e), toasts))
check("--durum works without network", auto.main(["--durum"]) == 0)
print("ALL PASS" if not FAIL else f"FAILS: {FAIL}")
sys.exit(1 if FAIL else 0)
