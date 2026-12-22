"""v0.14.1: uploaded clips are grouped by what YouTube says today (planned, draft, public, deleted)."""
import sys, os, json, tempfile, threading, http.server, datetime as dt, urllib.request
sys.path.insert(0, "/home/claude/KlipAtolyesi")
os.environ["KLIP_HOME"] = tempfile.mkdtemp(prefix="klip_home_"); os.environ["KLIP_NO_UPDATE"] = "1"
for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY"): os.environ.pop(k, None)
FAIL = []
def check(n, c, x=""):
    print(("PASS " if c else "FAIL ") + n, "" if c else x)
    if not c: FAIL.append(n)
LATER = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
ON_YT = {"P1": {"privacyStatus": "private", "publishAt": LATER}, "D1": {"privacyStatus": "private"}, "D2": {"privacyStatus": "private"},
         "Y1": {"privacyStatus": "public"}}
class H(http.server.BaseHTTPRequestHandler):
    def _j(self, obj):
        b = json.dumps(obj).encode(); self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        q = self.path.split("id=")[-1].split(",")
        self._j({"items": [{"id": i, "status": ON_YT[i]} for i in q if i in ON_YT]})
    def do_POST(self): self._j({"access_token": "AT", "expires_in": 3600})
    def log_message(self, *a): pass
fake = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=fake.serve_forever, daemon=True).start()
os.environ["KLIP_YT_BASE"] = f"http://127.0.0.1:{fake.server_port}"; os.environ["KLIP_YT_TOKEN_URL"] = f"http://127.0.0.1:{fake.server_port}/t"
from app import config, auto, youtube_api, server
st = auto.load_state()
titles = [("X1", "BU ADAM NASIL ALACAK MAAŞINI?", "SİZ DE TÜKENİŞE GİDERKEN TÜKENENLERDEN MİSİNİZ çok uzun bir kaynak video adı daha da uzasın diye yazılan satır"),
          ("Y1", "AÇLIK", "TRY AGAIN"), ("D1", "DIŞARIDA VİDEO ÇEKEMİYORUM", "EVERYTHING YOU DO NOT APPRECIATE"), ("D2", "OSİMHEN Mİ?", "KONYA WEST"), ("P1", "OKEY ÇOK İYİYİM", "OKEY GECESİ")]
st["uploads"] = [{"yt_id": i, "title": t, "source_title": s, "date": "2026-12-22", "publish_at": "", "took": "video 23 sn", "edit": "", "hook_title": False} for i, t, s in titles]
st["top"] = [{"title": "8 YUMURTA YEME CHALLANGE", "views": 38}]
auto.save_state(st)
S = dict(config.load_settings(), auto_channel="@x")
config.save_settings({"auto_channel": "@x"})
check("not signed in -> nothing is claimed about the videos", auto.upload_status(S) == {})
config.SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
youtube_api._dir().joinpath("client.json").write_text(json.dumps({"installed": {"client_id": "a", "client_secret": "b"}}), encoding="utf-8")
youtube_api._dir().joinpath("token.json").write_text(json.dumps({"refresh_token": "RT", "handle": "@x"}), encoding="utf-8")
got = auto.upload_status(S)
check("states come from YouTube", {k: v["state"] for k, v in got.items()} == {"P1": "planli", "D1": "taslak", "D2": "taslak", "Y1": "yayinda", "X1": "silinmis"}, got)
check("another channel connected -> no 'deleted' claims", auto.upload_status(dict(S, auto_channel="@baska")) == {})
if "--shot" in sys.argv:
    httpd = server.QuietServer(("127.0.0.1", 0), server.Handler); threading.Thread(target=httpd.serve_forever, daemon=True).start()
    server.STATE["port"] = httpd.server_port
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        br = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
        pg = br.new_page(viewport={"width": 1100, "height": 900}, color_scheme="dark"); errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.goto(f"http://127.0.0.1:{httpd.server_port}/"); pg.wait_for_timeout(1500)
        pg.eval_on_selector("#s5", "e=>e.open=true"); pg.wait_for_timeout(2000)
        names = pg.locator("#autolist summary").all_inner_texts()
        check("four groups and the most watched, with counts", [" ".join(n.split()) for n in names] == ["Planlanan 1", "Gizli taslak 2", "Yayında 1", "YouTube'dan silinmiş 1", "En çok izlenen Shorts'ların 1"], names)
        check("published and deleted stay closed; a deleted one has no link", pg.locator("details[data-g=yayinda]").get_attribute("open") is None and pg.locator("details[data-g=silinmis] a").count() == 0)
        pg.locator("#autolist").screenshot(path="/tmp/hist.png")
        pg.click("details[data-g=silinmis] summary"); pg.wait_for_timeout(300)
        pg.evaluate("loadAuto()"); pg.wait_for_timeout(800)
        check("an opened group stays open after a refresh", pg.locator("details[data-g=silinmis]").get_attribute("open") is not None)
        check("no script errors", not errs, errs); br.close()
    httpd.shutdown()
print("\nFAILED:" if FAIL else "\nALL PASS", FAIL if FAIL else "")
sys.exit(1 if FAIL else 0)
