"""v0.7.3 UI: one 'Klip görünümü' selector (clean / pad / blur) that drives layout + allow_pad."""
import sys, os, json, time, subprocess, tempfile, socket, urllib.request
sys.path.insert(0, "/home/claude/KlipAtolyesi")
HOME = tempfile.mkdtemp(prefix="klip_home_"); os.environ["KLIP_HOME"] = HOME
srv = subprocess.Popen([sys.executable, "-m", "app.server"], cwd="/home/claude/KlipAtolyesi",
                       env=dict(os.environ, KLIP_NO_BROWSER="1", PYTHONUTF8="1"), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
for _ in range(60):
    try: socket.create_connection(("127.0.0.1", 8765), timeout=0.5).close(); break
    except OSError: time.sleep(0.5)
FAIL = []
def check(n, c, x=""):
    print(("PASS " if c else "FAIL ") + n, "" if c else x)
    if not c: FAIL.append(n)
def state(): return json.load(urllib.request.urlopen("http://127.0.0.1:8765/api/state"))["settings"]
from playwright.sync_api import sync_playwright
try:
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
        errs = []
        for scheme in ("dark", "light"):
            pg = b.new_context(viewport={"width": 1100, "height": 900}, color_scheme=scheme).new_page()
            pg.on("pageerror", lambda e: errs.append(str(e)))
            pg.goto("http://127.0.0.1:8765/"); pg.wait_for_selector("#path")
            pg.click("#s3 > summary"); time.sleep(0.4)
            if scheme == "dark":
                s0 = state()
                check("fresh install: no blur, plain crop", s0["allow_pad"] is False and s0["layout"] == "crop", (s0["allow_pad"], s0["layout"]))
                check("selector visible, hidden helpers not", pg.is_visible("#look") and not pg.is_visible("select[data-k=layout]") and not pg.is_visible("input[data-k=allow_pad]"))
                check("default selection = clean", pg.input_value("#look") == "clean", pg.input_value("#look"))
                check("explanation for clean", "blur olmaz" in pg.inner_text("#looknote"), pg.inner_text("#looknote"))
                check("header summary says no blur", "Düz kırpma" in pg.inner_text("#s3sub"), pg.inner_text("#s3sub"))
                labels = pg.eval_on_selector_all("#look option", "o=>o.map(x=>x.textContent)")
                check("three clear options", len(labels) == 3 and "blur yok" in labels[0], labels)
                pg.screenshot(path="/tmp/look_dark_clean.png")
                pg.select_option("#look", "pad"); time.sleep(1.0); s = state()
                check("pad -> layout crop + allow_pad", s["layout"] == "crop" and s["allow_pad"] is True, (s["layout"], s["allow_pad"]))
                check("pad: explanation + header", "bulanık dolgu" in pg.inner_text("#looknote") and "Kırpma + gerekirse blur" in pg.inner_text("#s3sub"))
                pg.select_option("#look", "blur"); time.sleep(1.0); s = state()
                check("blur -> layout blur, padding off", s["layout"] == "blur" and s["allow_pad"] is False, (s["layout"], s["allow_pad"]))
                check("blur: header", "Tam kare" in pg.inner_text("#s3sub"))
                pg.select_option("#look", "pad"); time.sleep(1.0)
                pg.reload(); pg.wait_for_selector("#path"); pg.evaluate("document.getElementById('s3').open=true"); time.sleep(0.4)
                check("choice survives a reload", pg.input_value("#look") == "pad" and "bulanık dolgu" in pg.inner_text("#looknote"), pg.input_value("#look"))
                pg.screenshot(path="/tmp/look_dark_pad.png")
                pg.select_option("#look", "clean"); time.sleep(1.0); s = state()
                check("back to clean", s["layout"] == "crop" and s["allow_pad"] is False and pg.input_value("#look") == "clean", (s["layout"], s["allow_pad"]))
                check("notes->settings keeps clean", True)
                pg.click("#n2s"); time.sleep(1.5); s = state()
                check("'Notlardan ayarları uygula' does NOT bring the blur back", s["allow_pad"] is False and pg.input_value("#look") == "clean", (s["allow_pad"], pg.input_value("#look")))
            else:
                pg.screenshot(path="/tmp/look_light_clean.png")
        check("no JS errors", not errs, errs)
        b.close()
finally:
    srv.terminate()
print("ALL PASS" if not FAIL else f"FAILS: {FAIL}")
sys.exit(1 if FAIL else 0)
