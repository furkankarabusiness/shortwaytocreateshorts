import sys, os, time, subprocess, socket, shutil
ROOT = "/home/claude/KlipAtolyesi"
shutil.rmtree(ROOT + "/veri", ignore_errors=True)
os.environ["NO_PROXY"] = "127.0.0.1,localhost"
web = subprocess.Popen([sys.executable, "-m", "http.server", "9099", "--bind", "127.0.0.1", "--directory", "/tmp"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
srv = subprocess.Popen([sys.executable, "-m", "app.server"], cwd=ROOT, env=dict(os.environ, KLIP_NO_BROWSER="1", PYTHONUTF8="1"), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
for _ in range(60):
    try: socket.create_connection(("127.0.0.1", 8765), timeout=0.5).close(); break
    except OSError: time.sleep(0.5)
from playwright.sync_api import sync_playwright
try:
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
        pg = b.new_page(viewport={"width": 1100, "height": 900}); errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.goto("http://127.0.0.1:8765/"); pg.wait_for_selector("#path")
        print("placeholder:", pg.get_attribute("#path", "placeholder"), "| button:", pg.inner_text("#openbtn"))
        pg.fill("#path", "http://127.0.0.1:9099/test_src.mp4"); pg.click("#openbtn")
        pg.wait_for_function("document.querySelector('#info').innerText.includes('indirildi')", timeout=30000)
        print("info:", pg.inner_text("#info")); print("path box:", pg.input_value("#path"))
        print("analyze disabled:", pg.is_disabled("#analyze"), "| JS errors:", errs)
        pg.fill("#path", "http://127.0.0.1:1/x.mp4"); pg.click("#openbtn")
        pg.wait_for_selector("#msg.err, #msg:has-text('İnternete')", timeout=20000)
        print("error msg:", pg.inner_text("#msg"))
        pg.screenshot(path="/tmp/ui3.png"); b.close()
finally:
    srv.terminate(); web.terminate()
