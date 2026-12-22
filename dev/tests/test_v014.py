"""v0.14: the TikTok folder. Approved shorts are copied (never moved) under numbered names with their captions."""
import sys, os, json, tempfile, threading, datetime as dt, urllib.request
sys.path.insert(0, "/home/claude/KlipAtolyesi")
HOME = tempfile.mkdtemp(prefix="klip_home_"); os.environ["KLIP_HOME"] = HOME
os.environ["KLIP_NO_UPDATE"] = "1"
for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY"): os.environ.pop(k, None)
FAIL = []
def check(n, c, x=""):
    print(("PASS " if c else "FAIL ") + n, "" if c else x)
    if not c: FAIL.append(n)
from app import config, auto, tiktok, server

out = tempfile.mkdtemp(prefix="klip_out_")
def mk(name, data):
    p = os.path.join(out, name); open(p, "wb").write(data); return p
config.save_settings({"out_dir": out})
s = config.load_settings()
check("defaults: from 1 January, 19:00 and 22:00", s["tiktok_start"] == "2027-01-01" and s["tiktok_slots"] == "19:00, 22:00")
A, B, C, D, E = (mk(f"{x}.mp4", x.encode() * 2000) for x in "abcde")
st = auto.load_state()
st["uploads"] = [{"title": "ELLE YÜKLENEN", "file": E, "yt_id": "x", "approved": False},
                 {"title": 'RANA BEY: "ÇALDI" MI?', "file": A, "yt_id": "y", "approved": True, "desc": "açıklama\n\n#vlog"}]
st["review"] = [{"rid": "r1", "title": "BEKLEYEN", "file": B, "status": "bekliyor"},
                {"rid": "r2", "title": "ONAYLI İKİ", "file": C, "status": "onay", "desc": "#vlog"},
                {"rid": "r3", "title": "DOSYASI YOK", "file": os.path.join(out, "yok.mp4"), "status": "onay"}]
auto.save_state(st)
now = dt.datetime(2026, 12, 22, 12, 0)
check("overview counts what is waiting before anything is copied", tiktok.overview(s)["waiting"] == 3)
r = tiktok.export(s, now)
dest = tiktok.folder(s)
names = sorted(p.name for p in dest.iterdir() if p.suffix == ".mp4")
check("only approved clips are copied, numbered, with date and time, Windows-safe",
      names == ["001 - 01.01 19.00 - RANA BEY ÇALDI MI.mp4", "002 - 01.01 22.00 - ONAYLI İKİ.mp4"], names)
check("copied, not moved, same bytes", os.path.isfile(A) and os.path.isfile(C) and (dest / names[0]).read_bytes() == b"a" * 2000)
check("a missing file is reported, no half files", r["added"] == 2 and r["missing"] == ["DOSYASI YOK"] and not list(dest.glob("*.part")), r)
text = (dest / tiktok.LIST_NAME).read_bytes()
check("the list opens right in Notepad and holds the captions", text.startswith(b"\xef\xbb\xbf") and b"\r\n" in text and b"\r\r" not in text
      and 'RANA BEY: "ÇALDI" MI?\r\n\r\naçıklama\r\n\r\n#vlog' in text.decode("utf-8-sig"), text[:300])
o = tiktok.overview(s)
check("the page gets the items and captions", [i["n"] for i in o["items"]] == [1, 2] and o["items"][1]["caption"] == "ONAYLI İKİ\n\n#vlog" and o["waiting"] == 1, o)
check("running it again copies nothing twice", tiktok.export(s, now)["added"] == 0 and len(list(dest.glob("*.mp4"))) == 2)
(dest / names[0]).unlink()                                    # posted and taken out by the user
check("a posted clip the user removed does not come back", tiktok.export(s, now)["added"] == 0 and len(tiktok.overview(s)["items"]) == 1)
st = auto.load_state(); st["review"][0]["status"] = "onay"; auto.save_state(st)
tiktok.export(s, now)
check("the next one takes the next free day", (dest / "003 - 02.01 19.00 - BEKLEYEN.mp4").is_file(), sorted(p.name for p in dest.iterdir()))
t = tiktok.next_time(s, [], dt.datetime(2027, 3, 5, 18, 30))
check("never in the past or less than an hour away", t == dt.datetime(2027, 3, 5, 22, 0), t)
t = tiktok.next_time(s, [dt.datetime(2027, 1, 2, 19, 0)], dt.datetime(2027, 3, 5, 23, 30))
check("after a break it goes on from today", t == dt.datetime(2027, 3, 6, 19, 0), t)
check("bad date from the page is ignored", "tiktok_start" not in server._clean_settings({"tiktok_start": "yarın"}))

httpd = server.QuietServer(("127.0.0.1", 0), server.Handler); threading.Thread(target=httpd.serve_forever, daemon=True).start()
server.STATE["port"] = httpd.server_port
opened = []; server._open_folder = opened.append
def call(path, body=None):
    req = urllib.request.Request(f"http://127.0.0.1:{httpd.server_port}{path}", None if body is None else json.dumps(body).encode(), {"X-Klip": "1"} if body is not None else {})
    with urllib.request.urlopen(req, timeout=60) as r_: return json.load(r_)
check("routes: overview, export, open", call("/api/auto")["tiktok"]["items"] and call("/api/tiktok/export", {})["added"] == 0
      and call("/api/tiktok/open", {})["ok"] and opened == [dest], opened)
if "--shot" in sys.argv:
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        br = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
        pg = br.new_page(viewport={"width": 1100, "height": 900}); errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.goto(f"http://127.0.0.1:{httpd.server_port}/"); pg.wait_for_timeout(1500)
        pg.eval_on_selector("#s5", "e=>e.open=true"); pg.wait_for_timeout(1200)
        pg.click("#ttlist .ttcopy >> nth=0"); pg.wait_for_timeout(300)
        pg.locator("#tt").screenshot(path="/tmp/tt.png"); br.close()
        check("page shows the block without script errors", not errs, errs)
httpd.shutdown()
print("\nFAILED:" if FAIL else "\nALL PASS", FAIL if FAIL else "")
sys.exit(1 if FAIL else 0)
