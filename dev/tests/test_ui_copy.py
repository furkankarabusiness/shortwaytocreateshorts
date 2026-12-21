"""v0.9.2: title + description suggestion per clip, no fixed tags by default, new video = everything old is gone."""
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
import subprocess as sp
from app import tags as _T
def tags_mod_len(res, lst): return _T.tags_len(_T.parse_text(res) + lst)
try:
    # --- defaults and one-time migration of the old "shorts" seed
    mig = sp.run([sys.executable, "-c", "import os,json,tempfile;h=tempfile.mkdtemp();os.environ['KLIP_HOME']=h;os.makedirs(h,exist_ok=True);json.dump({'_v':5,'tag_seeds':'shorts'},open(h+'/ayarlar.json','w'));"
                  "import sys;sys.path.insert(0,'/home/claude/KlipAtolyesi');from app import config;print(repr(config.load_settings()['tag_seeds']))"], capture_output=True, text=True)
    check("default fixed tags are empty (YouTube upload defaults already have them)", config.DEFAULTS["tag_seeds"] == "")
    check("old saved 'shorts' seed is cleared once", mig.stdout.strip() == "''", (mig.stdout, mig.stderr[-200:]))
    c, r = post("/api/open", {"path": SRC}); check("project opens", c == 200 and len(r["project"]["clips"]) == 2)
    c, r = post("/api/tags", {"clip_ids": [1, 2]}); cl = {x["id"]: x for x in r["project"]["clips"]}
    cp = cl[1]["copy"]
    check("copy made for each clip (titles, title, desc)", c == 200 and cp["title"] and cp["desc"] and cl[2]["copy"]["title"], str(cp)[:200])
    src1 = cl[1]["tags_info"]["src"]
    check("no fixed ('sabit') tag was added", "sabit" not in src1.values(), src1)
    check("general Shorts tags come first", cl[1]["tags"][:3] == ["shorts", "youtube shorts", "keşfet"] and list(src1.values()).count("genel") == 6, cl[1]["tags"])
    check("clip-specific tags follow", "kahvaltı sofrası" in cl[1]["tags"] and "kisa video" not in cl[1]["tags"], cl[1]["tags"])
    # the tags YouTube Studio already adds count toward the 500 and are never repeated
    RES = "Vlog, Günlük Vlog, Keşfet, Fyp, Lifestyle, Furkan Kara"
    c, _ = post("/api/settings", {"tag_reserved": RES}); c2, r2 = post("/api/tags", {"clip_ids": [1]}); t1 = {x["id"]: x for x in r2["project"]["clips"]}[1]["tags"]
    low = [x.lower() for x in t1]
    check("default tags are not repeated", not any(x in low for x in ("keşfet", "günlük vlog", "vlog")), t1)
    inf = {x["id"]: x for x in r2["project"]["clips"]}[1]["tags_info"]
    check("the room of the defaults is kept inside 500", inf["reserved"] > 0 and inf["chars"] == tags_mod_len(RES, t1) and inf["chars"] <= 500, inf["chars"])
    tiny_res = ", ".join(f"etiket numara {i}" for i in range(24))      # almost the whole 500 taken by defaults
    post("/api/settings", {"tag_reserved": tiny_res}); c3, r3 = post("/api/tags", {"clip_ids": [1]}); t3 = {x["id"]: x for x in r3["project"]["clips"]}[1]
    check("when the defaults fill the box the list is cut to fit", t3["tags_info"]["chars"] <= 500, t3["tags_info"]["chars"])
    post("/api/settings", {"tag_reserved": ""}); post("/api/tags", {"clip_ids": [1, 2]})
    first = cp["desc"].split("\n")[0]
    check("description: first line <=125 chars and carries a real keyword of the clip", len(first) <= 125 and "kahvaltı" in first.lower(), first)
    check("description ends with #Shorts + 2-5 hashtags", cp["desc"].splitlines()[-1].startswith("#Shorts") and 2 <= len(cp["desc"].splitlines()[-1].split()) <= 6, cp["desc"].splitlines()[-1])
    check("title is short (<=70) and not invented (made from the clip title)", 0 < len(cp["title"]) <= 70 and "kahvaltı" in cp["title"].replace("I", "ı").replace("İ", "i").lower() and cp["title"] == cp["title"].upper(), cp["title"])
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
        ctx = b.new_context(viewport={"width": 1100, "height": 1500}, permissions=["clipboard-read", "clipboard-write"]); pg = ctx.new_page(); errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.goto("http://127.0.0.1:8765/"); pg.wait_for_selector("#path"); pg.evaluate("[...document.querySelectorAll('details')].forEach(d=>d.open=true)")
        pg.wait_for_selector(".cpbox .cptitle", state="attached", timeout=15000)
        check("title + description boxes appear next to each ready clip", pg.locator(".cpbox").count() == 2)
        check("tag box sits inside the clip card, under the subtitle text", pg.locator(".clip .tgbox").count() == 2 and
              pg.evaluate("(()=>{const t=document.querySelector('.clip .txt'),g=document.querySelector('.clip .tgbox');return !!(t.compareDocumentPosition(g)&Node.DOCUMENT_POSITION_FOLLOWING)})()"))
        check("ready-video card has quick copy buttons instead of a second box", pg.locator(".ocard .qcopy").count() == 6 and pg.locator(".ocard .tgbox").count() == 0)
        pg.locator(".ocard .qcopy[data-f=tags]").first.click(); time.sleep(0.5)
        check("quick copy puts the tags on the clipboard", pg.evaluate("navigator.clipboard.readText()").startswith("shorts, youtube shorts"), pg.evaluate("navigator.clipboard.readText()"))
        pg.wait_for_function("[...document.querySelectorAll('.cptitle')].every(i=>i.value.length>3)", timeout=15000)
        t1 = pg.locator(".cptitle").first.input_value(); d1 = pg.locator(".cpdesc").first.input_value()
        check("boxes are filled", t1 and "#Shorts" in d1, (t1, d1[:80]))
        check("counter shows title length", pg.locator(".cpn1").first.inner_text() == f"{len(t1)}/100")
        pg.locator(".cptitle").first.fill("Benim elle yazdığım başlık"); pg.locator(".cptitle").first.blur(); time.sleep(0.8)
        pj = json.load(open(config.DATA / proj["id"] / "project.json", encoding="utf-8")); c1 = next(x for x in pj["clips"] if x["id"] == 1)
        check("hand-written title is saved", c1["copy"]["title"] == "Benim elle yazdığım başlık" and c1["copy"]["edited_title"], str(c1["copy"])[:200])
        pg.locator(".cpcopy[data-f=title]").first.click(); time.sleep(0.4)
        check("Kopyala puts the title on the clipboard", pg.evaluate("navigator.clipboard.readText()") == "Benim elle yazdığım başlık")
        pg.locator(".cpcopy[data-f=desc]").first.click(); time.sleep(0.4)
        check("Kopyala puts the description on the clipboard", pg.evaluate("navigator.clipboard.readText()") == pg.locator(".cpdesc").first.input_value())
        pg.locator(".tgnew").first.click(); time.sleep(2.5)
        check("Yenile keeps the title typed by hand", pg.locator(".cptitle").first.input_value() == "Benim elle yazdığım başlık")
        check("no JS errors", not errs, errs)
        pg.evaluate("document.getElementById(\"tagset\").open=true"); pg.fill("[data-k=tag_reserved]", "Vlog, Vlogger, Daily Vlog, Motivasyon, Disiplin, Furkan Kara"); pg.locator("#tagset").screenshot(path="/tmp/tagset_ui.png"); pg.locator(".clip").first.screenshot(path="/tmp/copy_ui.png"); b.close()
    # --- new video: everything old is gone, files stay
    for n, col in (("/tmp/vlog_src2.mp4", "red"),):
        if not os.path.exists(n): subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"color=c={col}:s=320x180:d=3", "-pix_fmt", "yuv420p", n], check=True)
    ghost = project.open_project("/tmp/vlog_src3.mp4") if os.path.exists("/tmp/vlog_src3.mp4") else None
    if ghost:
        gout = config.out_dir_for(safe_name(ghost["name"])); gout.mkdir(parents=True, exist_ok=True); shutil.copy(tiny, gout / "01 - eski.mp4")
        ghost["clips"] = [{"id": 1, "start": 0, "end": 2, "title": "ESKI KLIP", "reason": "", "score": 5, "include": True, "text_override": None,
                           "versions": [{"file": "01 - eski.mp4", "ver": 1, "note": ""}]}]; ghost["next_id"] = 2; project.save(ghost)
    c, pl = post("/api/plan", {"per_day": 1}); before = pl.get("text", "")
    check("(setup) the plan lists old clips before switching", "ESKI KLIP" in before or not ghost, before[:200])
    c, r = post("/api/open", {"path": "/tmp/vlog_src2.mp4"})
    check("opening another video: nothing of the old video is left", c == 200 and r["project"]["clips"] == [] and r["project"]["outputs"] == [], str(r)[:200])
    c, pl = post("/api/plan", {"per_day": 1}); txt = pl.get("text", "")
    check("upload plan has nothing from old videos", "ESKI KLIP" not in txt and "kahvaltı" not in txt.lower(), txt[:300])
    pj = json.load(open(config.DATA / proj["id"] / "project.json", encoding="utf-8"))
    check("old video's clips emptied in the tool", pj["clips"] == [])
    check("video files in the folders are NOT touched", len(list(out.glob("*.mp4"))) == 2 and (not ghost or (gout / "01 - eski.mp4").is_file()), list(out.glob("*.mp4")))
finally:
    srv.terminate()
print("ALL PASS" if not FAIL else f"FAILS: {FAIL}")
sys.exit(1 if FAIL else 0)
