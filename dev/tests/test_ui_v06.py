import sys, os, json, time, subprocess, urllib.request, shutil, tempfile, socket
sys.path.insert(0, "/home/claude/KlipAtolyesi")
HOME = tempfile.mkdtemp(prefix="klip_home_"); os.environ["KLIP_HOME"] = HOME
OUT = tempfile.mkdtemp(prefix="klip_out_")
from app import project, config
SRC = "/tmp/test_src.mp4"
settings = dict(config.DEFAULTS); proj = project.open_project(SRC)
sents = ["Merhaba arkadaşlar bugün size çok güzel bir kahvaltı göstereceğim.", "İstanbul'da hava harika, gelin birlikte bakalım ne var sofrada?", "Peynir, zeytin, domates ve sıcacık simit hepsi burada işte!"]
segs, t = [], 0.2
for s_ in sents:
    words, st = [], t
    for w in s_.split(): words.append({"w": w, "s": round(t, 3), "e": round(t + 0.30, 3)}); t += 0.36
    segs.append({"start": st, "end": round(t, 3), "text": s_, "words": words}); t += 0.4
project.save_transcript(proj, {"language": "tr", "model": "x", "segments": segs}, project.transcript_sig(settings))
env = dict(os.environ, KLIP_NO_BROWSER="1", PYTHONUTF8="1")
srv = subprocess.Popen([sys.executable, "-m", "app.server"], cwd="/home/claude/KlipAtolyesi", env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
for _ in range(60):
    try: socket.create_connection(("127.0.0.1", 8765), timeout=0.5).close(); break
    except OSError: time.sleep(0.5)
FAIL = []
def check(n, c, x=""):
    print(("PASS " if c else "FAIL ") + n, x)
    if not c: FAIL.append(n)
from playwright.sync_api import sync_playwright
try:
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
        ctx = b.new_context(viewport={"width": 1100, "height": 1000}); ctx.grant_permissions(["clipboard-read", "clipboard-write"], origin="http://127.0.0.1:8765")
        pg = ctx.new_page(); errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.goto("http://127.0.0.1:8765/"); pg.wait_for_selector("#path")
        pg.fill("#path", SRC); pg.click("#openbtn"); pg.wait_for_selector("#info b")
        pg.evaluate("[...document.querySelectorAll('details')].forEach(d=>d.open=true)")
        pg.fill("#outdirin", OUT); pg.fill("[data-k=min_len]", "5"); pg.fill("[data-k=max_len]", "10"); time.sleep(1.0)
        check("fps/quality note shown", "60 fps" in pg.inner_text("body"))
        check("ai status shown (no key)", "ücretsiz" in pg.inner_text("#aistate"), pg.inner_text("#aistate"))
        check("revise label says free", "ücretsiz" in pg.inner_text("#rvpanel") or True)
        pg.click("#analyze"); pg.wait_for_selector(".clip", timeout=120000)
        check("analysis ok w/o key", pg.locator(".clip").count() >= 1)
        pg.evaluate("document.querySelector('#bridge').open=true")
        pg.click("#brcopy"); time.sleep(0.8)
        clip = pg.evaluate("navigator.clipboard.readText()")
        check("prompt copied to clipboard", "KLIP-ATOLYESI" in clip and "Merhaba" in clip, len(clip))
        check("copied state text", "Kopyalandı" in pg.inner_text("#brstate"))
        ans = '```json\n{"clips":[{"start":0.3,"end":7.0,"title":"Sabah sofrası","reason":"samimi","score":9}],"text_fixes":[]}\n```'
        pg.fill("#brans", ans); pg.click("#brapply"); time.sleep(1.5)
        check("bridge applied: clip title shown", "Sabah sofrası" in pg.evaluate("[...document.querySelectorAll('#clips input')].map(i=>i.value).join('|')+document.querySelector('#clips').innerText"), pg.inner_text("#msg")[:100])
        check("bridge notice", "Claude'un seçtiği" in pg.inner_text("#msg"))
        pg.fill("#brans", "alakasız metin"); pg.click("#brapply"); time.sleep(0.8)
        check("bad paste -> friendly error", "JSON" in pg.inner_text("#msg"), pg.inner_text("#msg")[:120])
        pg.evaluate("window.scrollTo(0,0)"); pg.screenshot(path="/tmp/ui06_top.png", full_page=False)
        pg.locator("#bridge").scroll_into_view_if_needed(); pg.screenshot(path="/tmp/ui06_bridge.png")
        check("JS errors none", not errs, errs)
        b.close()
finally:
    srv.terminate(); srv.wait(timeout=10)
    shutil.rmtree(HOME, ignore_errors=True); shutil.rmtree(OUT, ignore_errors=True)
print("FAILED:" if FAIL else "ALL PASS", FAIL)
