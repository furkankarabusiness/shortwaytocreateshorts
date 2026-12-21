"""v0.9.0 UI: tags next to every ready clip (auto, edit, counter, copy, refresh, offline), upload plan carries the tags."""
import sys, os, json, time, subprocess, tempfile, socket, shutil, threading, http.server, urllib.request, urllib.parse as up
sys.path.insert(0, "/home/claude/KlipAtolyesi")
HOME = tempfile.mkdtemp(prefix="klip_home_"); os.environ["KLIP_HOME"] = HOME
OUTBASE = tempfile.mkdtemp(prefix="klip_out_")
# fake YouTube suggest endpoint (real HTTP path)
asked = []; DOWN = {"v": False}
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        q = up.parse_qs(up.urlparse(self.path).query).get("q", [""])[0]; asked.append(q)
        out = [q, [q + " tarifi", q + " nasıl yapılır", "iphone 17 fiyat"]]
        self.send_response(200); self.send_header("Content-Type", "application/json; charset=UTF-8"); self.end_headers(); self.wfile.write(json.dumps(out).encode())
    def log_message(self, *a): pass
fake = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=fake.serve_forever, daemon=True).start()
os.environ["KLIP_SUGGEST_URL"] = f"http://127.0.0.1:{fake.server_port}/complete/search"
from app import project, config, tags as T
from app.common import safe_name
SRC = "/tmp/vlog_src.mp4"
settings = config.save_settings({"out_dir": OUTBASE}) or config.load_settings()
proj = project.open_project(SRC)
sents = ["Bugün size çok güzel bir kahvaltı sofrası hazırladım.", "Kahvaltı sofrası için simit aldım, simit taze.", "Sonra çay demledim, çay çok güzel oldu.",
         "Kahvaltı sofrası tamam, simit ve çay hazır."]
segs, t = [], 0.2
for s_ in sents:
    ws, st = [], t
    for w in s_.split(): ws.append({"w": w, "s": round(t, 3), "e": round(t + 0.30, 3)}); t += 0.36
    segs.append({"start": st, "end": round(t, 3), "text": s_, "words": ws}); t += 0.4
project.save_transcript(proj, {"language": "tr", "model": "x", "segments": segs}, project.transcript_sig(config.load_settings()))
out = config.out_dir_for(safe_name(proj["name"])); out.mkdir(parents=True, exist_ok=True)
tiny = "/tmp/tiny_out.mp4"
if not os.path.exists(tiny):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=black:s=64x112:d=1", "-pix_fmt", "yuv420p", tiny], check=True)
proj["clips"] = []
for i, (t_, d_) in enumerate([("kahvaltı sofrası hazır", "Kahvaltı sofrası #kahvaltı #simit"), ("çay demlemek", "Çay demleme #çay")], 1):
    shutil.copy(tiny, out / f"{i:02d} - {t_}.mp4")
    proj["clips"].append({"id": i, "start": 0.2, "end": 6.0, "title": t_, "description": d_, "reason": "", "score": 7, "include": True,
                          "text_override": None, "versions": [{"file": f"{i:02d} - {t_}.mp4", "ver": 1, "note": "x"}]})
proj["next_id"] = 3; project.save(proj)
srv = subprocess.Popen([sys.executable, "-m", "app.server"], cwd="/home/claude/KlipAtolyesi",
                       env=dict(os.environ, KLIP_NO_BROWSER="1", PYTHONUTF8="1"), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
for _ in range(60):
    try: socket.create_connection(("127.0.0.1", 8765), timeout=0.5).close(); break
    except OSError: time.sleep(0.5)
FAIL = []
def check(n, c, x=""):
    print(("PASS " if c else "FAIL ") + n, "" if c else x)
    if not c: FAIL.append(n)
def post(path, body):
    r = urllib.request.Request("http://127.0.0.1:8765" + path, json.dumps(body).encode(), {"Content-Type": "application/json", "X-Klip": "1"})
    try: return 200, json.load(urllib.request.urlopen(r))
    except urllib.error.HTTPError as e: return e.code, json.loads(e.read() or b"{}")
from playwright.sync_api import sync_playwright
try:
    c, r = post("/api/open", {"path": SRC}); check("project opens", c == 200 and len(r["project"]["clips"]) == 2, (c, str(r)[:150]))
    c, r = post("/api/settings", {"tag_seeds": "Furkan Kara, shorts", "tag_general": "", "tag_auto": True}); check("settings accept fixed tags", c == 200 and r["settings"]["tag_seeds"] == "Furkan Kara, shorts", (c, str(r)[:200]))
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
        pg = b.new_page(viewport={"width": 1100, "height": 1100}); errs = []; dialogs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.goto("http://127.0.0.1:8765/"); pg.wait_for_selector("#path")
        pg.evaluate("[...document.querySelectorAll('details')].forEach(d=>d.open=true)")
        pg.wait_for_function("[...document.querySelectorAll('.tgtxt')].length==2 && [...document.querySelectorAll('.tgtxt')].every(t=>t.value.length>3)", timeout=30000)
        v = [pg.locator(".tgtxt").nth(i).input_value() for i in range(2)]
        print(v)
        check("tags appear by themselves next to each ready clip", all(v), v)
        check("fixed tags first", all(x.startswith("Furkan Kara, shorts") for x in v), v)
        check("clip 1 tags are about its speech/title", "kahvaltı" in v[0] and "simit" in v[0] and "çay" not in v[0].split(", ")[2:4], v[0])
        check("clip 2 tags are about its own speech", "çay" in v[1], v[1])
        check("a real search from YouTube is used", "kahvaltı sofrası tarifi" in v[0] or "kahvaltı tarifi" in v[0], v[0])
        check("unrelated search never used", all("iphone" not in x for x in v), v)
        check("YouTube was asked (several queries)", len(asked) >= 3, asked)
        stems_have = lambda lst, st: sum(1 for x in lst if st in {w[:5] for w in T.fold(x).split()})
        check("no stuffing: the extra word ('tarifi'/'nasıl yapılır') is only reused with a NEW subject word, list stays short", stems_have(T.parse_text(v[0]), "tarif") <= 2 and stems_have(T.parse_text(v[0]), "yapil") <= 1 and len(T.parse_text(v[0])) <= 14, v[0])
        cnt = pg.locator(".tgcount").nth(0).inner_text()
        lst = T.parse_text(v[0]); check("counter equals the YouTube rule", cnt == f"{T.tags_len(lst)}/500" and T.tags_len(lst) <= 500, (cnt, T.tags_len(lst)))
        check("status says YouTube suggestions were used", "YouTube arama önerileri" in pg.locator(".tgstat").nth(0).inner_text(), pg.locator(".tgstat").nth(0).inner_text())
        # persisted in the project
        saved = json.load(open(project.proj_dir(proj) / "project.json", encoding="utf-8"))
        check("tags saved in the project file", all(c.get("tags") for c in saved["clips"]) and saved["clips"][0]["tags_info"]["mode"] == "online")
        # editing -> counter live, over 500 turns red, copy asks
        ta = pg.locator(".tgtxt").nth(0)
        ta.fill(", ".join(f"deneme etiketi {i}" for i in range(40))); time.sleep(0.2)
        check("counter live + over-500 state", "over" in pg.locator(".tgcount").nth(0).get_attribute("class") and not pg.locator(".tgcount").nth(0).inner_text().startswith("0/"), pg.locator(".tgcount").nth(0).inner_text())
        def decline(d): dialogs.append(d.message); d.dismiss()
        pg.once("dialog", decline); pg.locator(".tgcopy").nth(0).click(); time.sleep(0.4)
        check("copy over 500 asks first", dialogs and "500" in dialogs[0], dialogs)
        ta.fill("kahvaltı, simit, Mehmet's özel"); ta.blur(); time.sleep(0.8)
        saved = json.load(open(project.proj_dir(proj) / "project.json", encoding="utf-8"))
        check("hand edit saved", saved["clips"][0]["tags"] == ["kahvaltı", "simit", "Mehmet's özel"] and saved["clips"][0]["tags_info"]["mode"] == "elle", saved["clips"][0]["tags"])
        check("status says edited by hand", "elle" in pg.locator(".tgstat").nth(0).inner_text().lower() or "Kaydedildi" in pg.locator(".tgstat").nth(0).inner_text(), pg.locator(".tgstat").nth(0).inner_text())
        pg.context.grant_permissions(["clipboard-read", "clipboard-write"])
        pg.locator(".tgcopy").nth(0).click(); time.sleep(0.5)
        clip = pg.evaluate("navigator.clipboard.readText()")
        check("copy puts the comma list on the clipboard", clip == "kahvaltı, simit, Mehmet's özel", clip)
        # refresh regenerates and replaces the edit
        pg.locator(".tgnew").nth(0).click(); time.sleep(2.5)
        check("Yenile makes new tags again", pg.locator(".tgtxt").nth(0).input_value().startswith("Furkan Kara, shorts"), pg.locator(".tgtxt").nth(0).input_value())
        # hepsi için
        n0 = len(asked); pg.click("#tgall"); time.sleep(3.0)
        check("'Hepsi için' runs for both clips", pg.locator(".tgtxt").nth(1).input_value().startswith("Furkan Kara"), pg.locator(".tgtxt").nth(1).input_value())
        # offline: stop the fake endpoint, change the speech so nothing is cached, refresh
        fake.shutdown(); fake.server_close()
        code, r = post("/api/clips", {"clips": [{"id": 1, "start": 0.2, "end": 6.0, "title": "sabah rutini", "include": True, "text_override": "sabah rutinim çok değişti sabah rutini yeni düzen sabah rutini harika uyanmak kolay"}]})
        pg.reload(); pg.wait_for_selector("#path"); pg.evaluate("[...document.querySelectorAll('details')].forEach(d=>d.open=true)"); pg.wait_for_selector(".tgtxt"); time.sleep(0.8)
        pg.locator(".tgnew").nth(0).click(); time.sleep(4.0)
        off = pg.locator(".tgtxt").nth(0).input_value(); st = pg.locator(".tgstat").nth(0).inner_text()
        check("offline: still gets tags from the clip's own words", off.startswith("Furkan Kara, shorts") and "sabah rutini" in off, off)
        check("offline: says so honestly", "ulaşılamadı" in st, st)
        # plan carries the tags
        code, r = post("/api/plan", {"per_day": 1}); check("upload plan lists tags with the 500 counter", code == 200 and "Etiketler (" in r["text"] and "/500)" in r["text"], r.get("text", "")[:400])
        check("no JS errors", not errs, errs)
        pg.screenshot(path="/tmp/tags_ui.png", full_page=False)
        b.close()
finally:
    srv.terminate()
print("ALL PASS" if not FAIL else f"FAILS: {FAIL}")
sys.exit(1 if FAIL else 0)
