import sys, os, json, time, subprocess, urllib.request, threading, re, shutil, tempfile, socket
from http.server import BaseHTTPRequestHandler, HTTPServer
sys.path.insert(0, "/home/claude/KlipAtolyesi")
HOME = tempfile.mkdtemp(prefix="klip_home_"); os.environ["KLIP_HOME"] = HOME
OUT = tempfile.mkdtemp(prefix="klip_out_")
from app import project, config
SRC = "/tmp/test_src.mp4"
class G(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"]))); prompt = body["contents"][0]["parts"][0]["text"]
        if "komut çözücü" in prompt:
            out = {"understood": True, "summary": "Yüzü uzaklaştırdım.", "closeness": "uzak"}
        elif "ayar çözücü" in prompt:
            out = {"understood": True, "summary": "Altyazı yukarı alındı.", "caption_y": 48}
        elif "yanlış duyulmuş" in prompt:
            out = {"items": [{"id": int(m.group(1)), "text": m.group(2)} for m in re.finditer(r"^\[(\d+)\] (.*)$", prompt, re.M)]}
        else:
            out = {"clips": [{"start": 0.2, "end": 6.0, "title": "Kahvaltı sofrası", "reason": "x", "score": 9},
                             {"start": 6.2, "end": 12.0, "title": "Simit ve peynir", "reason": "y", "score": 7}]}
        d = json.dumps({"candidates": [{"content": {"parts": [{"text": json.dumps(out)}]}}]}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(d))); self.end_headers(); self.wfile.write(d)
gs = HTTPServer(("127.0.0.1", 0), G); threading.Thread(target=gs.serve_forever, daemon=True).start()
settings = dict(config.DEFAULTS); proj = project.open_project(SRC)
sents = ["Merhaba arkadaşlar bugün size çok güzel bir kahvaltı göstereceğim.", "İstanbul'da hava harika, gelin birlikte bakalım ne var sofrada?", "Peynir, zeytin, domates ve sıcacık simit hepsi burada işte!"]
segs, t = [], 0.2
for s_ in sents:
    words, st = [], t
    for w in s_.split(): words.append({"w": w, "s": round(t, 3), "e": round(t + 0.30, 3)}); t += 0.36
    segs.append({"start": st, "end": round(t, 3), "text": s_, "words": words}); t += 0.4
project.save_transcript(proj, {"language": "tr", "model": "x", "segments": segs}, project.transcript_sig(settings))
env = dict(os.environ, KLIP_NO_BROWSER="1", PYTHONUTF8="1", KLIP_GEMINI_BASE=f"http://127.0.0.1:{gs.server_port}/v1beta/models")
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
        b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox", "--autoplay-policy=no-user-gesture-required"])
        pg = b.new_page(viewport={"width": 1100, "height": 1000}); errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.on("dialog", lambda d: d.dismiss())
        pg.goto("http://127.0.0.1:8765/"); pg.wait_for_selector("#path"); pg.evaluate("[...document.querySelectorAll('details')].forEach(d=>d.open=true)")
        pg.wait_for_function("document.querySelectorAll('#gal .live').length==8 && true", timeout=30000)
        check("gallery 8 images loaded", True)
        pg.fill("#path", SRC); pg.click("#openbtn"); pg.wait_for_selector("#info b")
        pg.wait_for_function("true", timeout=30000)
        check("project opened", "test_src" in pg.inner_text("#info"))
        pg.click(".sty[data-style=altin]"); time.sleep(0.3)
        check("style card click -> select+preset", pg.input_value("[data-k=caption_style]") == "altin" and pg.input_value("[data-k=caption_size]") == "56" and "sel" in pg.get_attribute(".sty[data-style=altin]", "class"))
        pg.click(".sty[data-style=kalin]"); time.sleep(0.2)
        pg.select_option("[data-k=closeness]", "uzak"); pg.select_option("#look", "clean"); pg.select_option("#look", "pad")
        pg.fill("[data-k=notes]", "Yüzüm uzak olsun, altyazı biraz yukarıda dursun"); 
        pg.open = None
        pg.evaluate("[...document.querySelectorAll('details')].forEach(d=>d.open=true)")
        pg.fill("#outdirin", OUT); pg.fill("#gkey", "FAKEKEY"); pg.fill("[data-k=min_len]", "5"); pg.fill("[data-k=max_len]", "10"); pg.fill("[data-k=clip_count]", "3"); time.sleep(1.2)
        s = json.load(urllib.request.urlopen("http://127.0.0.1:8765/api/state"))["settings"]
        check("settings saved from UI", s["closeness"] == "uzak" and s["allow_pad"] is True and s["has_key"] and s["notes"].startswith("Yüzüm") and s["caption_style"] == "kalin", (s["closeness"], s["allow_pad"], s["caption_style"]))
        pg.click("#n2s"); pg.wait_for_selector("#msg .notice"); time.sleep(0.5)
        check("notes->settings (free, no key limit)", "Notlarına göre" in pg.inner_text("#msg") and pg.input_value("[data-k=caption_y]") == "60", pg.inner_text("#msg"))
        pg.click("#analyze")
        try: pg.wait_for_selector(".clip", timeout=40000)
        except Exception:
            print("MSG:", pg.inner_text("#msg"), "| JOB:", pg.inner_text("#jobtext"), "| errs:", errs); raise
        check("2 clips", pg.locator(".clip").count() == 2)
        pg.screenshot(path="/tmp/ui_clips.png", full_page=True)
        pg.locator(".clip").first.locator(".pvvbtn").click()
        pg.wait_for_selector(".clip video.pvmain", timeout=120000)
        pg.wait_for_function("document.querySelector('.clip video.pvmain').readyState>=1", timeout=20000)
        check("preview video shown", True)
        pg.locator(".clip").first.locator(".pvbtn").click(); pg.wait_for_selector(".clip img.pvmain", timeout=60000)
        check("quick still shown", True)
        pg.click("#pvall"); pg.wait_for_function("document.querySelectorAll('.clip video.pvmain').length==2", timeout=120000)
        check("preview all", True)
        pg.click("#renderbtn"); pg.wait_for_selector(".ocard", timeout=180000)
        check("2 output cards", pg.locator(".ocard").count() == 2, (pg.locator(".ocard").count(), pg.inner_text("#outs")[:200]))
        pg.locator(".ocard").first.locator(".rvsel").check()
        check("count label", "1 video" in pg.inner_text("#rvcount"))
        pg.click(".tg[data-tag=uzaklastir]"); pg.click(".tg[data-tag=sola]")
        pg.fill("#rvcmd", "yüzüm çok yakın, uzak olsun")
        pg.click("#rvgo"); pg.wait_for_selector(".res.ok", timeout=180000)
        msg = pg.inner_text("#rvres"); print("   ", msg)
        pg.wait_for_function("document.querySelector('.ocard .vtag')!==null", timeout=20000)
        check("v2 shown + old versions", "v2" in pg.inner_text(".ocard") and "Eski sürümler" in pg.inner_text(".ocard"), pg.inner_text(".ocard")[:120])
        pg.locator(".ocard").nth(1).scroll_into_view_if_needed()
        pg.locator("#outcard").screenshot(path="/tmp/ui_outs.png")
        pg.evaluate("window.scrollTo(0, 0)"); pg.screenshot(path="/tmp/ui_top.png", full_page=False)
        check("JS errors none", not errs, errs)
        # revise with nothing selected -> friendly error
        pg.evaluate("document.querySelectorAll('.rvsel').forEach(c=>{if(c.checked)c.click()})"); pg.click("#rvgo"); time.sleep(0.5)
        check("friendly error when none selected", "işaretle" in pg.inner_text("#msg"), pg.inner_text("#msg"))
        b.close()
finally:
    srv.terminate(); gs.shutdown(); shutil.rmtree(HOME, ignore_errors=True); shutil.rmtree(OUT, ignore_errors=True)
print("FAILED:" if FAIL else "ALL PASS", FAIL)
