import os, sys, time, subprocess, shutil
from playwright.sync_api import sync_playwright

root = "/home/claude/KlipAtolyesi"
for d in ("veri", "Klipler"):
    shutil.rmtree(os.path.join(root, d), ignore_errors=True)
if os.path.exists(os.path.join(root, "ayarlar.json")):
    os.remove(os.path.join(root, "ayarlar.json"))

# seed transcript like test_server.py does
sys.path.insert(0, root)
from app import project, config
exec(open("/home/claude/test_server.py").read().split("env = dict")[0].split("# --- seed")[1].join(["# seed\n", ""]) if False else "")
settings = dict(config.DEFAULTS)
proj = project.open_project("/tmp/test_src.mp4")
sents = ["Merhaba arkadaşlar bugün size çok güzel bir kahvaltı göstereceğim.",
         "İstanbul'da hava harika, gelin birlikte bakalım ne var sofrada?",
         "Peynir, zeytin, domates ve sıcacık simit hepsi burada işte!"]
segs, t = [], 0.2
for s in sents:
    words, st = [], t
    for w in s.split():
        words.append({"w": w, "s": round(t, 3), "e": round(t + 0.30, 3)})
        t += 0.36
    segs.append({"start": st, "end": round(t, 3), "text": s, "words": words})
    t += 0.4
project.save_transcript(proj, {"language": "tr", "model": "small", "segments": segs},
                        project.transcript_sig(settings))

env = dict(os.environ, KLIP_NO_BROWSER="1", PYTHONUTF8="1")
srv = subprocess.Popen([sys.executable, "-m", "app.server"], cwd=root, env=env)
time.sleep(1.5)
errs = []
try:
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"], headless=True)
        pg = b.new_page(viewport={"width": 1100, "height": 1300})
        pg.on("console", lambda m: errs.append("console:" + m.text) if m.type == "error" else None)
        pg.on("pageerror", lambda e: errs.append("pageerror:" + str(e)))
        pg.goto("http://127.0.0.1:8765/")
        pg.screenshot(path="/tmp/ui0.png")
        pg.fill("#path", "/tmp/test_src.mp4")
        pg.click("#openbtn")
        pg.wait_for_selector("#info b", timeout=20000)
        pg.fill('[data-k=min_len]', "4"); pg.fill('[data-k=max_len]', "9"); pg.fill('[data-k=clip_count]', "2")
        pg.click("#analyze")
        pg.wait_for_selector(".clip", timeout=60000)
        pg.click(".pvbtn")
        pg.wait_for_selector(".pvbox img", timeout=60000)
        time.sleep(0.5)
        pg.screenshot(path="/tmp/ui1.png", full_page=True)
        pg.click("#renderbtn")
        pg.wait_for_selector("#outs video", timeout=180000)
        time.sleep(0.5)
        pg.screenshot(path="/tmp/ui2.png", full_page=True)
        print("clips in DOM:", pg.locator(".clip").count(), "| outputs:", pg.locator("#outs video").count())
        b.close()
finally:
    srv.terminate(); srv.wait()
print("JS errors:", errs)
