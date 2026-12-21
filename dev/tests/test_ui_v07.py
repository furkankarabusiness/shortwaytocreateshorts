import sys, os, json, time, subprocess, shutil, tempfile, socket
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
srv = subprocess.Popen([sys.executable, "-m", "app.server"], cwd="/home/claude/KlipAtolyesi", env=dict(os.environ, KLIP_NO_BROWSER="1", PYTHONUTF8="1"), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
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
        pg = b.new_context(viewport={"width": 1100, "height": 700}).new_page(); errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.goto("http://127.0.0.1:8765/"); pg.wait_for_selector("#path")
        op = lambda i: pg.evaluate(f"document.getElementById('{i}').open")
        check("defaults: video+clips open, settings+details closed", op("s1") and op("s4") and not op("s2") and not op("s3"))
        check("no render button before clips", not pg.is_visible("#renderbtn"))
        pg.click("#s2 > summary"); check("click header opens section", op("s2"))
        pg.click("#s2 > summary"); check("click header closes section", not op("s2"))
        pg.click("[data-go=s3]"); time.sleep(0.5); check("nav opens + jumps", op("s3") and pg.evaluate("document.getElementById('s3').getBoundingClientRect().top") < 200)
        pg.click("#s3 > summary")
        pg.fill("#path", SRC); pg.click("#openbtn"); pg.wait_for_selector("#info b")
        check("summary shows video", "test_src" in pg.inner_text("#s1sub"), pg.inner_text("#s1sub"))
        pg.evaluate("document.getElementById('s2').open=true"); pg.fill("#outdirin", OUT) if pg.is_visible("#outdirin") else None
        pg.evaluate("document.getElementById('s2').querySelector('details.sub:nth-of-type(2)').open=true"); pg.fill("#outdirin", OUT); pg.fill("[data-k=min_len]", "5"); pg.fill("[data-k=max_len]", "10"); time.sleep(1)
        check("settings summary updates", "5 ile 10 sn" in pg.inner_text("#s2sub"), pg.inner_text("#s2sub"))
        pg.click("#s2 > summary")
        pg.click("#analyze"); pg.wait_for_selector(".clip", timeout=120000); time.sleep(1.2)
        check("clips section summary", "klip bulundu" in pg.inner_text("#s4sub"), pg.inner_text("#s4sub"))
        check("first clip open by default", pg.evaluate("document.querySelector('.clip').open"))
        c = pg.locator(".clip").first
        c.locator(".ttl").click(); check("clicking title does not collapse", pg.evaluate("document.querySelector('.clip').open"))
        c.locator("summary .n2").click(); check("clicking row collapses", not pg.evaluate("document.querySelector('.clip').open"))
        c.locator("summary .n2").click(); check("clicking row expands", pg.evaluate("document.querySelector('.clip').open"))
        c.locator(".inc").click(); check("checkbox toggles selection w/o collapsing", pg.evaluate("document.querySelector('.clip').open") and "0 klip seçili" in pg.inner_text("#selcount") and pg.is_disabled("#renderbtn"), pg.inner_text("#selcount"))
        pg.click("#selall"); check("select all", "klip seçili" in pg.inner_text("#selcount") and not pg.is_disabled("#renderbtn"), pg.inner_text("#selcount"))
        pg.click("#selnone"); check("select none", "0 klip seçili" in pg.inner_text("#selcount"))
        pg.click("#selall")
        pg.click("#toggleall"); n_open = pg.evaluate("[...document.querySelectorAll('.clip')].filter(c=>c.open).length"); n = pg.locator(".clip").count()
        pg.click("#toggleall"); n_open2 = pg.evaluate("[...document.querySelectorAll('.clip')].filter(c=>c.open).length")
        check("toggle all open/close", (n_open == n and n_open2 == 0) or (n_open == 0 and n_open2 == n), (n_open, n_open2, n))
        pg.evaluate("window.scrollTo(0, document.body.scrollHeight)"); time.sleep(0.4)
        bb = pg.evaluate("(()=>{const r=document.getElementById('renderbtn').getBoundingClientRect();return [r.top,r.bottom,innerHeight]})()")
        check("render button visible at page bottom (sticky top bar)", pg.is_visible("#renderbtn") and 0 <= bb[0] < bb[2] and bb[1] <= bb[2], bb)
        pg.click("#renderbtn"); pg.wait_for_selector(".ocard", timeout=180000); time.sleep(1.5)
        check("outputs section opens", op("outcard") and pg.is_visible("#nav5"))
        check("outputs summary", "video dosyası" in pg.inner_text("#s5sub"), pg.inner_text("#s5sub"))
        pg.click(".rvsel"); check("select output for revise", "1 video seçili" in pg.inner_text("#rvcount"), pg.inner_text("#rvcount"))
        pg.fill("#rvcmd", "Yüzüm çok uzak. Klibi genel olarak yakınlaştırabilirsin."); pg.click("#rvgo")
        pg.wait_for_selector(".res.ok", timeout=180000)
        check("revise result shown", "yak" in pg.inner_text("#rvres").lower(), pg.inner_text("#rvres")[:80])
        pg.click("#msg .x") if pg.is_visible("#msg .x") else None
        pg.reload(); pg.wait_for_selector("#path")
        check("collapsed state remembered", not op("s2") and op("s4"))
        pg.click("#s4 > summary"); time.sleep(0.4); pg.reload(); pg.wait_for_selector("#path"); check("closed section stays closed after reload", not op("s4"))
        check("JS errors none", not errs, errs)
        b.close()
finally:
    srv.terminate(); srv.wait(timeout=10); shutil.rmtree(HOME, ignore_errors=True); shutil.rmtree(OUT, ignore_errors=True)
print("FAILED:" if FAIL else "ALL PASS", FAIL)
