"""v0.13: no on-screen title, mini trailer / loop ending, approval screen (nothing goes to YouTube before a yes), redo."""
import sys, os, json, time, tempfile, shutil, threading, http.server, datetime as dt, random, urllib.request, subprocess, wave
import numpy as np
sys.path.insert(0, "/home/claude/KlipAtolyesi")
HOME = tempfile.mkdtemp(prefix="klip_home_"); os.environ["KLIP_HOME"] = HOME
os.environ["KLIP_TAGS_OFFLINE"] = "1"; os.environ["KLIP_NO_UPDATE"] = "1"
for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY"): os.environ.pop(k, None)
FAIL = []
def check(n, c, x=""):
    print(("PASS " if c else "FAIL ") + n, "" if c else x)
    if not c: FAIL.append(n)
# an old saved settings file with the title switched on
os.makedirs(os.path.join(HOME), exist_ok=True)
rec = {"meta": [], "n": 0}
class H(http.server.BaseHTTPRequestHandler):
    def _j(self, code, obj, hdr=None):
        b = json.dumps(obj).encode(); self.send_response(code); self.send_header("Content-Type", "application/json")
        for k, v in (hdr or {}).items(): self.send_header(k, v)
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self): self._j(200, {"items": [{"snippet": {"title": "K", "customUrl": "@x"}}]})
    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if self.path.startswith("/token"): return self._j(200, {"access_token": "AT", "refresh_token": "RT", "expires_in": 3600})
        rec["meta"].append(json.loads(body)); rec["n"] += 1
        return self._j(200, {}, {"Location": f"http://127.0.0.1:{self.server.server_port}/session/{rec['n']}"})
    def do_PUT(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0)); self._j(200, {"id": "VID" + self.path.rsplit("/", 1)[1]})
    def log_message(self, *a): pass
fake = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=fake.serve_forever, daemon=True).start()
os.environ["KLIP_YT_BASE"] = f"http://127.0.0.1:{fake.server_port}"; os.environ["KLIP_YT_TOKEN_URL"] = f"http://127.0.0.1:{fake.server_port}/token"

from app import config, project, media, render, teaser, auto, youtube_api, server, clips as clips_mod

# ---- settings
config.SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
config.SETTINGS_FILE.write_text(json.dumps({"_v": 5, "_tg2": True, "_ax": True, "auto_hook_title": "yarisi"}), encoding="utf-8")
config._upgrade_settings()
s = config.load_settings()
check("saved 'title on half the clips' is switched off once", s["auto_hook_title"] == "hic", s["auto_hook_title"])
check("approval first and mini trailer are on by default", s["auto_review"] and s["auto_teaser"] and not s["auto_publish"])

# ---- choosing the trailer line
def words(*sentences):
    out, t = [], 0.2
    for text in sentences:
        for w in text.split():
            out.append({"w": w, "s": round(t, 2), "e": round(t + 0.3, 2)}); t += 0.35
        t += 0.3
    return out, round(t + 0.2, 2)
S = dict(s, use_ai=False)
W, D = words("Bugün markete gittim ve bir sürü şey aldım kendime.", "Sonra eve döndüm ve hepsini tek tek yerleştirdim dolaba.",
             "Bunu nasıl yaptım?", "Neyse sonra oturup biraz dinlendim ve çay içtim kendime.")
got = teaser.plan(W, D, S)
i = [w["w"] for w in W].index("Bunu")
check("the curious line in the middle goes first, then the whole clip", got and not got["loop"] and abs(got["parts"][0][0] - W[i]["s"]) < 0.15
      and got["parts"][1] == [0.0, D] and got["parts"][0][1] >= W[i + 2]["e"], (got, W[i]))
W, D = words("Bugün markete gittim ve bir sürü şey aldım kendime.", "Sonra eve döndüm ve hepsini tek tek yerleştirdim dolaba.",
             "Kasada bir baktım cüzdanım yok.", "Gerçekten inanılmaz değil mi?")
got = teaser.plan(W, D, S)
i = [w["w"] for w in W].index("Gerçekten")
check("punchline at the very end -> loop: clip stops right before it", got and got["loop"] and got["parts"][0][0] > W[i - 1]["e"]
      and got["parts"][1][0] == 0.0 and W[i - 1]["e"] <= got["parts"][1][1] <= W[i]["s"], (got, W[i]))
got = teaser.plan(W, D + 3.0, S)
check("footage after the last line -> no loop, the whole clip is kept", got and not got["loop"] and got["parts"][1] == [0.0, D + 3.0], got)
W, D = words("Bugün markete gittim ve bir sürü şey aldım kendime.", "Sonra eve döndüm ve oturdum.", "Akşam yemek yedim ve yattım.")
check("nothing striking -> the clip stays as it is", teaser.plan(W, D, S) is None)
check("... unless it is clearly louder", teaser.plan(W, D, S, lambda a, b: 2.0 if a > 4 else 1.0) is not None)
W, D = words("Nasıl yani bu ne?", "Sonra eve döndüm ve hepsini tek tek yerleştirdim dolaba güzelce.")
check("a line that already opens the clip is not repeated", teaser.plan(W, D, S) is None)
from app import gemini
real_ready, real_ask = gemini.ai_ready, gemini.ask_json
gemini.ai_ready = lambda st: True
gemini.ask_json = lambda *a, **k: ({"pick": -1}, "m")
W, D = words("Bugün markete gittim ve bir sürü şey aldım kendime.", "Sonra eve döndüm ve oturdum.", "Bunu nasıl yaptım?")
check("AI says nothing is worth it -> no trailer", teaser.plan(W, D, S) is None)
def boom(*a, **k): raise RuntimeError("quota")
gemini.ask_json = boom
check("AI fails -> the free rule decides", teaser.plan(W, D, S) is not None)
gemini.ai_ready, gemini.ask_json = real_ready, real_ask

# ---- rendering: trailer part first, audio in the same order, exact length
src = "/tmp/v013_src.mp4"
subprocess.run([media.ff(), "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30:duration=20",
                "-f", "lavfi", "-i", "aevalsrc='0.4*sin(2*PI*(300+100*floor(t))*t)':s=44100:d=20",
                "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest", src], check=True)
proj = project.open_project(src)
RS = dict(S, fps=30, crf=28, loudnorm=False, caption_style="vurgulu", layout="crop")
clip = {"id": 1, "start": 2.0, "end": 12.0, "parts": [[8.0, 10.0], [2.0, 12.0]], "parts_for": [2.0, 12.0], "loop": False}
def tone(path, at):
    wav = "/tmp/v013.wav"; media.extract_audio(path, wav)
    with wave.open(wav, "rb") as w:
        w.setpos(int(at * 16000)); x = np.frombuffer(w.readframes(8000), np.int16).astype(float)
    return np.argmax(np.abs(np.fft.rfft(x))) * 16000 / len(x)
W = [{"w": "bir", "s": 1.0, "e": 1.4}, {"w": "iki.", "s": 6.5, "e": 7.0}]
for st_ in (RS, dict(RS, loudnorm=True)):
    out = f"/tmp/v013_{int(st_['loudnorm'])}.mp4"
    render.render_clip(proj, clip, st_, W, out, lambda f, m: None, lambda: False)
    m = media.probe(out)
    check(f"trailer + clip is 2 + 10 s (loudness {st_['loudnorm']})", abs(m["duration"] - 12) < 0.15 and m["has_audio"], m)
    check("sound starts with the trailer (source 8 s), then the clip from 2 s", abs(tone(out, 0.3) - 1100) < 40 and abs(tone(out, 2.3) - 500) < 40 and abs(tone(out, 3.3) - 600) < 40,
          (tone(out, 0.3), tone(out, 2.3), tone(out, 3.3)))
loop = dict(clip, parts=[[10.0, 12.0], [2.0, 10.0]], loop=True)
render.render_clip(proj, loop, RS, W, "/tmp/v013_loop.mp4", lambda f, m: None, lambda: False)
def level(path, a, b):
    wav = "/tmp/v013.wav"; media.extract_audio(path, wav)
    with wave.open(wav, "rb") as w:
        x = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(float)
    return float(np.sqrt(np.mean(x[int(a * 16000):int(b * 16000)] ** 2)))
check("loop: same total length, no fade at the end", abs(media.probe("/tmp/v013_loop.mp4")["duration"] - 10) < 0.15
      and level("/tmp/v013_loop.mp4", 9.82, 9.92) > 0.7 * level("/tmp/v013_loop.mp4", 5, 6), (level("/tmp/v013_loop.mp4", 9.82, 9.92), level("/tmp/v013_loop.mp4", 5, 6)))
stale = dict(clip, end=11.0)
check("an edited clip drops the old trailer", render.clip_parts(stale) == ([(2.0, 11.0)], False))

# ---- approval screen: nothing reaches YouTube before a yes
youtube_api._dir().joinpath("client.json").write_text(json.dumps({"installed": {"client_id": "c", "client_secret": "s"}}), encoding="utf-8")
vs = [{"id": f"vid{i}abcdefg"[:11], "title": f"Vlog {i}", "url": f"https://www.youtube.com/watch?v=" + f"vid{i}abcdefg"[:11]} for i in range(4)]
srcs = {}
for i, v in enumerate(vs):
    p = f"/tmp/v013_{i}.mp4"; shutil.copy(src, p); open(p, "ab").write(b"\0" * (i + 1)); srcs[v["id"]] = p
auto.list_videos = lambda ch, ms: [dict(v, duration=600) for v in vs]
auto.fetch = lambda url, settings, *a: srcs[url.split("v=")[1]]
sents = ["Bugün markete gittim ve bir şeyler aldım.", "Sonra eve döndüm ve oturdum.", "Bunu nasıl yaptım?", "Akşam da yattım erkenden."]
segs, t = [], 0.2
for text in sents:
    ws, a = [], t
    for w in text.split(): ws.append({"w": w, "s": round(t, 3), "e": round(t + 0.45, 3)}); t += 0.55
    segs.append({"start": a, "end": round(t, 3), "text": text, "words": ws}); t += 0.7
def fake_analyze(job, proj, settings):
    tr = {"language": "tr", "model": "x", "segments": segs}; project.save_transcript(proj, tr, project.transcript_sig(settings))
    wds = [w for g in segs for w in g["words"]]
    proj["clips"] = [{"id": proj["next_id"], "start": 0.1, "end": round(wds[-1]["e"] + 0.2, 2), "title": "Market günü", "description": "", "hook": "",
                      "cover_at": None, "reason": "", "score": 8, "include": True, "text_override": None}]
    proj["next_id"] += 1; project.save(proj)
server.do_analyze = fake_analyze
toasts = []; auto.toast = lambda a, b: toasts.append(b)
S = dict(config.load_settings(), use_ai=False, fps=30, crf=28, auto_channel="@x", auto_batch=3, auto_min_sec=5, auto_min_len=3, auto_max_len=30,
         auto_whisper="", auto_fast=False, auto_exclude="")
D_ = dt.date(2026, 12, 27)
st = auto.load_state(); st["start"] = D_.isoformat(); auto.save_state(st)
r = auto.run(S, today=D_, rng=random.Random(1))            # NOT signed in: clips are still made
st = auto.load_state()
check("Sunday set is made without sign-in and goes to the approval screen, nothing uploaded",
      r.get("review") == 3 and r["uploaded"] == 0 and len(st["review"]) == 3 and not st["uploads"] and not rec["meta"], r)
check("each has a trailer mark, no on-screen title, a private-ready text", all(i["edit"] in ("fragman", "döngü") and not i["hook_title"] and i["title"] and os.path.isfile(i["file"]) for i in st["review"]),
      [(i["edit"], i["hook_title"]) for i in st["review"]])
check("the set is not made twice the next day", auto.run(S, today=dt.date(2026, 12, 28))["uploaded"] == 0 and len(auto.load_state()["review"]) == 3)
a, b, c = [i["rid"] for i in st["review"]]
stale = auto.load_state()                                   # what a long running job holds in memory
with auto._Lock():                                          # ... while it holds the run lock
    auto.set_review(a, status="onay")
    auto.save_state(stale)
check("a yes given while a job runs works and is not wiped by the job's save", auto.review_item(a)["status"] == "onay")
auto.set_review(a, status="bekliyor")
try:
    auto.publish_approved(settings=S); ok = False
except youtube_api.AuthError:
    ok = True
check("publishing without sign-in says so, nothing changes", ok and len(auto.load_state()["review"]) == 3)
youtube_api._dir().joinpath("token.json").write_text(json.dumps({"refresh_token": "RT", "handle": "@x"}), encoding="utf-8")
try:
    auto.publish_approved(settings=S); ok = False
except RuntimeError as e:
    ok = "Onayladığın" in str(e)
check("nothing approved -> nothing sent", ok and not rec["meta"])
gone = auto.review_item(b)["file"]
auto.set_review(a, status="onay", title="  Yeni <başlık>  ")
auto.set_review(b, status="elendi")
st = auto.load_state()
check("a no takes it off the list, the file stays", len(st["review"]) == 2 and os.path.isfile(gone) and st["rejected"][0]["file"] == gone)
check("a rejected clip still counts for the week (not silently replaced)", auto.quota(st, S, dt.date(2026, 12, 29)) == 0)
auto.set_review(c, status="onay")
r = auto.publish_approved(settings=dict(S, auto_publish=True))
st = auto.load_state()
check("approved ones are uploaded PRIVATE with a publishing time, in order", r["uploaded"] == 2 and len(rec["meta"]) == 2 and not st["review"]
      and all(m["status"]["privacyStatus"] == "private" and m["status"]["publishAt"] for m in rec["meta"]) and len(set(r["times"])) == 2
      and all(t.endswith(("07:00", "17:00")) for t in r["times"]), (r, [m["status"] for m in rec["meta"]]))
check("the edited title is used", rec["meta"][0]["snippet"]["title"] == "Yeni başlık", rec["meta"][0]["snippet"]["title"])
from app import tiktok
tt = tiktok.overview(S)
check("the published ones are also in the TikTok folder, ready to drag", r["tiktok"] == 2 and [i["n"] for i in tt["items"]] == [1, 2]
      and tt["items"][0]["title"] == "Yeni başlık" and all(u["approved"] for u in st["uploads"]), (r.get("tiktok"), tt))

# ---- redo an uploaded short: no title, new version on the approval screen, YouTube untouched
n = len(rec["meta"]); old = st["uploads"][0]
r = auto.redo([old["yt_id"]], settings=S)
st = auto.load_state()
it = st["review"][0]
check("redo renders a new file for approval, keeps the title, uploads nothing", r == {"review": 1, "failures": []} and it["title"] == old["title"] and it["replaces"] == old["yt_id"]
      and it["file"] != old["file"] and os.path.isfile(old["file"]) and os.path.isfile(it["file"]) and len(rec["meta"]) == n, (r, it, old))
check("asking twice does not make it twice", auto.redo([old["yt_id"]], settings=S)["review"] == 0 and len(auto.load_state()["review"]) == 1)

# ---- the app's routes
httpd = server.QuietServer(("127.0.0.1", 0), server.Handler); threading.Thread(target=httpd.serve_forever, daemon=True).start()
server.STATE["port"] = httpd.server_port
def call(path, body=None, raw=False, hdr=None):
    h = dict({"X-Klip": "1"} if body is not None else {}, **(hdr or {}))
    req = urllib.request.Request(f"http://127.0.0.1:{httpd.server_port}{path}", None if body is None else json.dumps(body).encode(), h)
    try:
        with urllib.request.urlopen(req, timeout=300) as r_: return r_.status, (r_.read() if raw else json.load(r_))
    except urllib.error.HTTPError as e:
        return e.code, (b"" if raw else json.loads(e.read()))
o = call("/api/auto")[1]
rid = o["review"][0]["rid"]
check("page gets the waiting list", o["review"][0]["replaces"] and o["slots"] and "file" not in o["review"][0], o["review"])
c, data = call("/api/auto/video?id=" + rid, raw=True, hdr={"Range": "bytes=0-99"})
check("the video plays from the tool (only listed clips)", c == 206 and len(data) == 100 and call("/api/auto/video?id=../../x", raw=True)[0] == 404, c)
check("title and yes through the page", call("/api/auto/review", {"id": rid, "title": "Sayfadan", "status": "onay"})[0] == 200 and call("/api/auto")[1]["review"][0]["title"] == "Sayfadan")
config.save_settings({k: S[k] for k in ("auto_channel", "auto_exclude", "auto_min_sec")})
config.save_settings({"auto_publish": True})
c, o = call("/api/auto/publish", {})
for _ in range(100):
    j = call("/api/job/" + o["job"])[1]
    if j["state"] != "running": break
    time.sleep(0.2)
check("'Onaylananları planla' button uploads and plans", j["state"] == "done" and j["result"]["uploaded"] == 1 and rec["meta"][-1]["status"]["publishAt"] and not call("/api/auto")[1]["review"], j)
httpd.shutdown()
# ---- approval without planning (the default): private draft with the user's fixed answers and full tags
stx = auto.load_state()
stx["review"].append({"rid": "v015", "status": "onay", "made": "2026-12-22", "title": "TASLAK DENEMESİ", "desc": "d", "tags": ["vlog"], "edit": "",
                     "hook_title": False, "file": gone, "source_id": "x", "source_title": "y", "kind": "elle", "period": "", "took": ""})
for i_ in stx["review"][:-1]:
    i_["status"] = "bekliyor"
auto.save_state(stx)
r = auto.publish_approved(settings=S)
m = rec["meta"][-1]
from app import tags as tg
check("approved -> uploaded private with NO publishing time", r["uploaded"] == 1 and r["times"] == [] and m["status"]["privacyStatus"] == "private"
      and "publishAt" not in m["status"], (r, m["status"]))
check("Turkish video and title language, AI no, paid promotion no, not for kids", m["snippet"]["defaultLanguage"] == "tr"
      and m["snippet"]["defaultAudioLanguage"] == "tr" and m["status"]["containsSyntheticMedia"] is False
      and m["status"]["selfDeclaredMadeForKids"] is False and m["paidProductPlacementDetails"] == {"hasPaidProductPlacement": False}, m)
check("tags are topped up to about 500 characters, no repeats", 470 <= tg.tags_len(m["snippet"]["tags"]) <= 500
      and len({tg.tr_lower(t) for t in m["snippet"]["tags"]}) == len(m["snippet"]["tags"]), (tg.tags_len(m["snippet"]["tags"]), m["snippet"]["tags"]))

print("\nFAILED:" if FAIL else "\nALL PASS", FAIL if FAIL else "")
sys.exit(1 if FAIL else 0)
