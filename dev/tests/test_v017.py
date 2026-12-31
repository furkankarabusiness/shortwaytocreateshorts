"""v0.17: three listeners, Gemini watches the vlog, view counts steer the picks, description names the vlog."""
import base64, datetime as dt, json, os, sys, tempfile, time, wave, threading, urllib.request
sys.path.insert(0, "/home/claude/KlipAtolyesi")
os.environ["KLIP_HOME"] = tempfile.mkdtemp(); os.environ["KLIP_NO_UPDATE"] = "1"; os.environ["KLIP_NO_BROWSER"] = "1"
import numpy as np
FAIL = []
def check(n, ok, info=""):
    print("ok  " if ok else "FAIL", n, "" if ok else info)
    if not ok: FAIL.append(n)
from app import auto, brain, clips, config, gemini, listen, project, server, stats, youtube_api
S = dict(config.load_settings(), gemini_key="k", use_ai=True, listen_turkish=True)

# ---- words on times
W = lambda t: [{"w": w, "s": round(i * 0.4, 2), "e": round(i * 0.4 + 0.35, 2)} for i, w in enumerate(t.split())]
w = W("bugün nisan üç yüz elli zi gördüm yolda")
a = listen.align(w, "Bugün Nissan 350Z gördüm yolda.".split())
check("right words take the right times", [x["w"] for x in a] == ["Bugün", "Nissan", "350Z", "gördüm", "yolda."] and a[0]["s"] == 0 and a[3]["s"] == w[6]["s"] and a[4]["e"] == w[7]["e"], a)
check("times never run backwards", all(x["s"] <= x["e"] <= y["s"] + 1e-6 for x, y in zip(a, a[1:])), a)
a = listen.align(W("ben eve gittim"), "ben dün akşam eve gittim".split())
check("a missed word is squeezed in between", len(a) == 5 and all(x["e"] > x["s"] for x in a) and all(x["e"] <= y["s"] + 1e-6 for x, y in zip(a, a[1:])) and a[3]["s"] == 0.4, a)
r = project.retime(w, "Bugün Nissan 350Z gördüm yolda.".split())
check("clip captions use the same alignment", r[3]["s"] == w[6]["s"], r)
check("made-up text is refused, a better spelling is not", not listen.believable("Abone olmayı ve videoyu beğenmeyi unutmayın arkadaşlar", ["bugün nisan üç yüz elli gördüm yolda gidiyordu"])
      and listen.believable("Bugün Nissan 350Z gördüm, yolda gidiyordu.", ["bugün nisan üç yüz elli z gördüm yolda gidiyordu"]))

# ---- who is believed
snd = np.zeros(listen.SR * 3, np.float32)
asked = []
def ask(settings, prompt, schema, timeout=90, parts=None, low_res=False):
    asked.append((prompt, parts, low_res)); return answer(prompt), "m"
gemini.ask_json, gemini.ai_ready = ask, lambda s: True
listen.turkish = lambda au: "bugün Nissan 350Z gördüm yolda gidiyordu"
timed = "bugün nisan üç yüz elli z gördüm yolda gidiyordu"
answer = lambda p: {"text": "[müzik] Bugün Nissan 350Z gördüm, yolda gidiyordu.", "about": "Yolda hayalindeki arabayı görüyor."}
t, about, who, dr = listen.best_text(S, snd, timed)
check("Gemini hears the sound with both drafts in hand", who == "gemini" and t.startswith("Bugün Nissan 350Z") and "[" not in t and about and "nisan üç" in asked[-1][0] and "Nissan 350Z gördüm yolda" in asked[-1][0]
      and asked[-1][1][0]["inline_data"]["mime_type"] == "audio/wav" and base64.b64decode(asked[-1][1][0]["inline_data"]["data"])[:4] == b"RIFF", (who, t))
answer = lambda p: {"text": "Kanalıma hoş geldiniz abone olun", "about": ""}
check("Gemini making things up -> the Turkish model's text", listen.best_text(S, snd, timed)[2] == "türkçe model")
def bad(*a, **k): raise RuntimeError("yok")
gemini.ask_json, listen.turkish = bad, bad
check("both fail -> Whisper's text, no crash", listen.best_text(S, snd, timed)[:3] == (timed, "", "whisper"))
gemini.ask_json = ask

# ---- watching the vlog
answer = lambda p: {"clips": [{"start": "00:40", "end": "01:10", "title": "A", "score": 6, "what": "kahve döküyor"}, {"start": "12:05", "end": "12:40", "title": "B", "score": 9, "what": "arabayı görüyor"},
                              {"start": "99:00", "end": "99:30", "title": "yok", "score": 9, "what": ""}, {"start": "x", "end": "2", "title": "", "score": 1, "what": ""}]}
c = brain.watch(S, "abcdefghijk", "Vlog", 900, 6, 20, 45, "- kedi tuttu", [[100, 130]])
check("watch: real moments, best first, impossible times dropped", [(x["title"], x["start"], x["end"]) for x in c] == [("B", 725, 760), ("A", 40, 70)], c)
p, parts, low = asked[-1]
check("watch: the video itself is sent, cheap resolution, lesson and used ranges in the question", parts[0]["file_data"]["file_uri"].endswith("v=abcdefghijk") and low and "kedi tuttu" in p and "01:40-02:10" in p, (parts, low))

# ---- view counts
now = dt.datetime(2027, 1, 5, 12, tzinfo=dt.timezone.utc)
def vid(i, views, days, sec="PT30S", st="public", likes=0):
    return {"id": i, "snippet": {"title": i, "publishedAt": (now - dt.timedelta(days=days)).isoformat().replace("+00:00", "Z")}, "status": {"privacyStatus": st},
            "statistics": {"viewCount": str(views), "likeCount": str(likes)}, "contentDetails": {"duration": sec}}
items = [vid("eski", 40, 30), vid("yeni", 30, 3), vid("vlog", 900, 9, "PT25M3S"), vid("gizli", 0, 1, st="private"), vid("dün", 25, 1), vid("zayıf", 3, 20)]
calls = []; youtube_api.recent_uploads = lambda n=50: calls.append(n) or items
d = stats.refresh(now)
check("only public Shorts, most watched first", [r["title"] for r in d["shorts"]] == ["eski", "yeni", "dün", "zayıf"], d["shorts"])
stats.refresh(now + dt.timedelta(minutes=5)); check("not asked again within 10 minutes", len(calls) == 1)
items[0]["statistics"]["viewCount"] = "55"
d = stats.refresh(now + dt.timedelta(days=1)); check("next day: how many new views", d["shorts"][0]["new"] == 15 and len(calls) == 2, d["shorts"][0])
check("ranking is fair to new ones, yesterday's is not judged yet", [r["title"] for r in stats.ranked(stats.refresh(now, force=True))][:2] == ["yeni", "eski"], stats.ranked(stats.load()))
def down(n=50): raise RuntimeError("internet yok")
youtube_api.recent_uploads = down
d = stats.refresh(now + dt.timedelta(days=3)); check("no internet: old numbers stay", d["shorts"] and "internet" in d["error"])
youtube_api.recent_uploads = lambda n=50: items
answer = lambda p: {"lesson": "- kısa ve komik"}
st = auto.load_state(); n = len(asked)
x = auto.what_works(S, st, {}); y = auto.what_works(S, st, {})
check("the best Shorts are watched once, then remembered", x["lesson"] == y["lesson"] == "- kısa ve komik" and len(asked) == n + 1 and len(asked[-1][1]) == 3 and x["top"], (x, len(asked) - n))

# ---- paging of the channel list
rec = []
class R:
    def __init__(s, o): s.o = o
    def __enter__(s): return s
    def __exit__(s, *a): pass
    def read(s, *a): return json.dumps(s.o).encode()
import importlib; importlib.reload(youtube_api)
def api(m, url, *a):
    rec.append(url)
    if "/channels" in url: return R({"items": [{"contentDetails": {"relatedPlaylists": {"uploads": "PL"}}}]})
    if "/playlistItems" in url:
        k = 50 if "pageToken" in url else 0
        return R(dict({"items": [{"contentDetails": {"videoId": f"v{i}"}} for i in range(k, k + 50)]}, **({} if k else {"nextPageToken": "N"})))
    return R({"items": [{"id": i} for i in url.split("&id=")[1].split(",")]})
youtube_api._api = api
check("more than 50 videos are read", len(youtube_api.recent_uploads(200)) == 100, rec)

# ---- description
t, d_, _ = auto.build_meta({"title": "x"}, {"title": "GÜMÜŞHANE"}, desc="reklam yok.\n\n#vlog", hashtags="#vlog #günlükvlog #türkçevlog", mark="sümela")
check("description: vlog name, his own text, subject hashtag", d_ == "Vlogun tamamı: GÜMÜŞHANE\n\nreklam yok.\n\n#vlog #sümela #günlükvlog", d_)
prof = auto.channel_profile([dict(vid(f"p{i}", 1, 5), snippet={"title": "t", "description": f"Vlogun tamamı: V{i}\n\nreklam yok.\n\n#vlog #k{i}", "publishedAt": now.isoformat()}) for i in range(5)], now)
check("his standing text is still found under changing lines", prof["desc"] == "reklam yok.", prof)

# ---- the page
httpd = server.QuietServer(("127.0.0.1", 0), server.Handler); threading.Thread(target=httpd.serve_forever, daemon=True).start(); server.STATE["port"] = httpd.server_port
stats.youtube_api.recent_uploads = lambda n=50: items
o = json.load(urllib.request.urlopen(f"http://127.0.0.1:{httpd.server_port}/api/auto/top"))
check("the page gets the numbers", o["shorts"] and o["total"] == 4, o)
from playwright.sync_api import sync_playwright
real = server.auto.overview
server.auto.overview = lambda s: dict(real(s), signed_in=True, client=True, wrong=False)
with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"]); pg = b.new_page(viewport={"width": 1100, "height": 900}); errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(f"http://127.0.0.1:{httpd.server_port}/"); pg.evaluate("document.querySelector('#s5').open=true"); pg.wait_for_selector("#topbox", timeout=15000); pg.wait_for_timeout(800)
    closed = pg.evaluate("!document.querySelector('#topbox').open"); pg.click("#topbox summary"); pg.wait_for_timeout(300)
    pg.evaluate("loadAuto()"); pg.wait_for_timeout(800)
    check("most watched opens and closes, stays open on refresh, no page errors", closed and pg.evaluate("document.querySelector('#topbox').open") and "izlenme" in pg.inner_text("#topbox") and not errs, errs)
    pg.locator("#topbox").scroll_into_view_if_needed(); pg.screenshot(path="/tmp/top.png"); b.close()
print("\nFAILED:" if FAIL else "\nALL PASS", FAIL if FAIL else ""); sys.exit(1 if FAIL else 0)
