import sys, os, time, subprocess, socket, shutil
ROOT = "/home/claude/KlipAtolyesi"
shutil.rmtree(ROOT + "/veri", ignore_errors=True)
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
        pg.evaluate("[...document.querySelectorAll('details')].forEach(d=>d.open=true)")
        print("default style:", pg.input_value("[data-k=caption_style]"), pg.input_value("[data-k=caption_size]"), pg.input_value("[data-k=caption_y]"))
        for st in ["altin", "minimal", "kalin_sari"]:
            pg.select_option("[data-k=caption_style]", st); time.sleep(0.2)
            print(st, "->", pg.input_value("[data-k=caption_size]"), pg.input_value("[data-k=caption_y]"), pg.input_value("[data-k=caption_words]"), "| labels:", pg.inner_text("#sv"), pg.inner_text("#yv"))
        time.sleep(1.2)
        import json, urllib.request
        s = json.load(urllib.request.urlopen("http://127.0.0.1:8765/api/state"))["settings"]
        print("saved:", s["caption_style"], s["caption_size"], s["caption_y"], s["caption_words"])
        print("version label:", pg.inner_text("#ver"), "| JS errors:", errs)
        b.close()
finally:
    srv.terminate()
