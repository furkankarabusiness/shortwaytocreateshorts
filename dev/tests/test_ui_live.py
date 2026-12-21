"""v0.9.1 UI: live caption preview (gallery boxes, big box, per-clip card with face-follow crop)."""
import sys, os, json, time, subprocess, tempfile, socket, urllib.request
sys.path.insert(0, "/home/claude/KlipAtolyesi")
HOME = tempfile.mkdtemp(prefix="klip_home_"); os.environ["KLIP_HOME"] = HOME
OUTBASE = tempfile.mkdtemp(prefix="klip_out_")
from app import project, config
SRC = "/tmp/vlog_src.mp4"
config.save_settings({"out_dir": OUTBASE})
proj = project.open_project(SRC)
sents = ["Bugün size çok güzel bir kahvaltı sofrası hazırladım.", "İstanbul'da simit aldım, simit çok taze.", "Sonra çay demledim, çay çok güzel oldu.",
         "Kahvaltı sofrası tamam, simit ve çay hazır."]
segs, t = [], 0.2
for s_ in sents:
    ws, st = [], t
    for w in s_.split(): ws.append({"w": w, "s": round(t, 3), "e": round(t + 0.30, 3)}); t += 0.36
    segs.append({"start": st, "end": round(t, 3), "text": s_, "words": ws}); t += 0.4
project.save_transcript(proj, {"language": "tr", "model": "x", "segments": segs}, project.transcript_sig(config.load_settings()))
proj["clips"] = [{"id": 1, "start": 0.2, "end": 6.0, "title": "kahvaltı", "description": "", "reason": "", "score": 7, "include": True,
                  "text_override": None, "versions": []}]
proj["next_id"] = 2; project.save(proj)
srv = subprocess.Popen([sys.executable, "-m", "app.server"], cwd="/home/claude/KlipAtolyesi",
                       env=dict(os.environ, KLIP_NO_BROWSER="1", PYTHONUTF8="1", KLIP_TAGS_OFFLINE="1"), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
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
def get(path):
    return json.load(urllib.request.urlopen("http://127.0.0.1:8765" + path))
from playwright.sync_api import sync_playwright
try:
    c, r = post("/api/open", {"path": SRC}); check("project opens", c == 200 and len(r["project"]["clips"]) == 1, (c, str(r)[:150]))
    # --- server side
    lw = get("/api/livewords"); check("livewords: clip speech, times start at 0", not lw["sample"] and lw["words"][0]["s"] == 0 and len(lw["words"]) >= 8, str(lw)[:200])
    c, r = post("/api/clipwords", {"clip": {"id": 1, "start": 0.2, "end": 6.0, "text_override": "merhaba dünya nasılsınız bugün"}})
    check("clipwords follows the edited text", c == 200 and [w["w"] for w in r["words"]][:2] == ["merhaba", "dünya"], str(r)[:200])
    c, r = post("/api/clipwords", {"clip": {"id": 1, "start": 1, "end": 1.5}}); check("clipwords rejects a too short clip", c >= 400, (c, r))
    t0 = time.time(); c, r = post("/api/cropplan", {"clip": {"id": 1, "start": 0.2, "end": 6.0}}); dt = time.time() - t0
    check("cropplan returns a per-frame camera path", c == 200 and r["kind"] == "crop" and len(r["xs"]) == len(r["ys"]) >= 150 and r["cw"] > 0 and r["W"] > 0, (c, str(r)[:200]))
    print("  cropplan took %.1fs, found=%s, note=%s" % (dt, r.get("found"), r.get("note")))
    t0 = time.time(); post("/api/cropplan", {"clip": {"id": 1, "start": 0.2, "end": 6.0}}); check("second plan request is cached (fast)", time.time() - t0 < 1.0, time.time() - t0)
    st = get("/api/state"); check("state carries the caption style table", "kalin" in st["cap_styles"] and st["cap_styles"]["kalin"]["upper"] is True)
    for f in ["Poppins-Bold.ttf", "Montserrat-Variable.ttf", "Outfit-Bold.ttf"]:
        resp = urllib.request.urlopen("http://127.0.0.1:8765/fonts/" + f); check("font served: " + f, resp.status == 200 and len(resp.read()) > 20000)
    try: urllib.request.urlopen("http://127.0.0.1:8765/fonts/..%2Fserver.py"); bad = False
    except urllib.error.HTTPError as e: bad = e.code == 404
    check("font route refuses other files", bad)
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox", "--autoplay-policy=no-user-gesture-required"])
        pg = b.new_page(viewport={"width": 1200, "height": 1300}); errs = []; reqs = []
        pg.on("pageerror", lambda e: errs.append(str(e))); pg.on("request", lambda rq: reqs.append(rq.url))
        pg.goto("http://127.0.0.1:8765/"); pg.wait_for_selector("#path")
        pg.evaluate("[...document.querySelectorAll('details')].forEach(d=>d.open=true)")
        pg.wait_for_function("document.querySelectorAll('.sty .live').length==8", timeout=20000)
        check("gallery has 8 live boxes (no pictures)", pg.locator(".sty .live").count() == 8 and pg.locator(".sty img").count() == 0)
        def poll(js, timeout=6.0, step=0.08):
            t_end = time.time() + timeout
            while time.time() < t_end:
                v = pg.evaluate(js)
                if v: return v
                time.sleep(step)
            return None
        # captions appear in the boxes by themselves
        got = poll("(()=>{const o={};document.querySelectorAll('.sty .live').forEach(b=>{const c=b.querySelector('.cap'); if(c) o[b.dataset.style]=c.textContent}); return Object.keys(o).length>=6?o:null})()", 8)
        check("captions play in the small boxes", got is not None, got); print("  ", got)
        got = got or {}
        check("style rules: 'kalin' is UPPERCASE, 'altin' keeps normal case", (got.get("kalin") or "x").isupper() and (got.get("altin") or "X") != (got.get("altin") or "X").upper(), (got.get("kalin"), got.get("altin")))
        check("'kapali' (no captions) shows none", poll("document.querySelector('.sty .live[data-style=kapali] .cap')===null", 1) is not None)
        check("Turkish capital of 'İstanbul' keeps the dot", poll("[...document.querySelectorAll('.sty .live .cap')].some(c=>c.textContent.includes('İSTANBUL')||c.textContent.includes('İstanbul'))", 8) is not None)
        # --- instant reaction without the server
        pg.wait_for_selector("#livebig .cap", timeout=8000)
        def big():
            return poll("(()=>{const c=document.querySelector('#livebig .cap'); if(!c) return null; const r=c.getBoundingClientRect(), b=document.querySelector('#livebig').getBoundingClientRect(); return {fs:parseFloat(getComputedStyle(c).fontSize), cy:(r.top+r.height/2-b.top)/b.height, w:c.querySelectorAll('.w').length}})()", 4)
        def big_old(): return pg.evaluate("(()=>{const c=document.querySelector('#livebig .cap'); if(!c) return null; const r=c.getBoundingClientRect(), b=document.querySelector('#livebig').getBoundingClientRect(); return {fs:parseFloat(getComputedStyle(c).fontSize), cy:(r.top+r.height/2-b.top)/b.height, w:c.querySelectorAll('.w').length}})()")
        def setk(k, v): pg.evaluate("([k,v])=>{const e=document.querySelector('[data-k='+k+']'); e.value=v; e.dispatchEvent(new Event('input',{bubbles:true}))}", [k, str(v)])
        pg.evaluate("(()=>{const s=document.querySelector('[data-k=caption_style]'); s.value='kalin'; s.dispatchEvent(new Event('input',{bubbles:true}))})()"); time.sleep(0.5)
        setk("caption_words", 1); time.sleep(0.4)
        pg.wait_for_timeout(300); n_before = len(reqs); setk("caption_size", 70); time.sleep(0.5); a = poll("(()=>{const c=document.querySelector('#livebig .cap'); return c?parseFloat(getComputedStyle(c).fontSize):null})()", 3)
        setk("caption_size", 110); t0 = time.time()
        bb = poll("(()=>{const c=document.querySelector('#livebig .cap'); const f=c?parseFloat(getComputedStyle(c).fontSize):0; return f>85?f:null})()", 2.0, 0.02); dt = time.time() - t0
        if not bb: print("   DEBUG", [pg.evaluate("(()=>{const c=document.querySelector('#livebig .cap'); return c?[c.textContent,getComputedStyle(c).fontSize,document.querySelector('[data-k=caption_size]').value,document.querySelector('[data-k=caption_words]').value]:null})()") for _ in range(3)], pg.evaluate("document.querySelector('#livebig').getBoundingClientRect().width"), pg.evaluate("document.querySelector('#livebig').offsetParent!==null"))
        check("size slider: caption grows live (font bigger, < 0.5 s)", a and bb and bb > a and dt < 0.5, (a, bb, dt))
        pg.wait_for_timeout(900)
        new = [u for u in reqs[n_before:] if "/api/styleprev" in u or "/api/preview" in u]
        check("no picture requests while dragging the slider (nothing re-rendered on the server)", not new, new)
        setk("caption_size", 70); time.sleep(0.3); setk("caption_words", 3)
        setk("caption_y", 40); time.sleep(0.4); y1 = big()["cy"]; setk("caption_y", 80); time.sleep(0.4); y2 = big()["cy"]
        check("position slider moves the caption (40% -> 80%)", y1 is not None and abs(y1 - 0.40) < 0.05 and abs(y2 - 0.80) < 0.05, (y1, y2))
        setk("caption_words", 1); time.sleep(0.4); n1 = poll("(()=>{const c=document.querySelector('#livebig .cap'); return c?c.querySelectorAll('.w').length:null})()", 3)
        setk("caption_words", 4); n4 = poll("(()=>{const c=document.querySelector('#livebig .cap'); return c&&c.querySelectorAll('.w').length>=3?c.querySelectorAll('.w').length:null})()", 5)
        check("words-per-line changes the line live (1 word -> 3-4 words)", n1 == 1 and n4 and n4 >= 3, (n1, n4))
        setk("caption_words", 3)
        # highlight colour + box style
        pg.evaluate("(()=>{const s=document.querySelector('[data-k=caption_style]'); s.value='vurgulu'; s.dispatchEvent(new Event('input',{bubbles:true}))})()")
        setk("caption_hi_color", "#ff0000"); time.sleep(0.5)
        col = poll("(()=>{const w=[...document.querySelectorAll('#livebig .cap .w')].map(x=>getComputedStyle(x).color); return w.includes('rgb(255, 0, 0)')?w:null})()", 4)
        check("highlight colour: spoken word turns the chosen colour at once", col is not None, col)
        pg.evaluate("(()=>{const s=document.querySelector('[data-k=caption_style]'); s.value='kutulu'; s.dispatchEvent(new Event('input',{bubbles:true}))})()")
        bx = poll("(()=>{const w=document.querySelector('#livebig .cap .w.bx'); if(!w) return null; const cs=getComputedStyle(w,'::before'); return {bg:cs.backgroundColor, rad:cs.borderTopLeftRadius}})()", 4)
        if not bx: print("   DEBUG2", pg.evaluate("[document.querySelector('[data-k=caption_style]').value, document.querySelector('#livebig .cap')&&document.querySelector('#livebig .cap').innerHTML.slice(0,400), document.querySelectorAll('.live').length, performance.now()]"))
        check("box style: rounded box in the highlight colour behind the spoken word", bx and bx["bg"] == "rgb(255, 0, 0)" and float(bx["rad"].replace("px", "")) > 5, bx)
        # click on a gallery box selects the style
        pg.locator(".sty[data-style=altin]").click(); time.sleep(0.3)
        check("clicking a box picks the style (+ preset size)", pg.evaluate("document.querySelector('[data-k=caption_style]').value") == "altin" and pg.evaluate("document.querySelector('[data-k=caption_size]').value") == "56")
        check("selected box is marked", pg.evaluate("document.querySelector('.sty[data-style=altin]').classList.contains('sel')"))
        # --- clip card
        pg.evaluate("document.querySelector('#clips .clip').open=true")
        pg.wait_for_selector(".clip .clive canvas", timeout=8000)
        box = pg.locator(".clip .clive").first; box.scroll_into_view_if_needed()
        ok = poll("(()=>{const b=document.querySelector('.clive'); return b&&b._v&&b._v.readyState>=2&&b._v.currentTime>0?true:null})()", 20)
        check("clip card plays the real video segment", ok is not None)
        tag = poll("(()=>{const b=document.querySelector('.clive .livetag b'); return b&&/yüz|Yüz|Canlı \\(/.test(b.textContent)&&!/hesaplan/.test(b.textContent)?b.textContent:null})()", 60)
        check("face-follow plan arrives and the tag says so", tag is not None, pg.evaluate("document.querySelector('.clive .livetag b').textContent")); print("   tag:", tag)
        check("plan is the crop path", pg.evaluate("(()=>{const p=document.querySelector('.clive')._plan; return !!p&&p.kind==='crop'&&p.xs.length>100})()"))
        def snap(): return pg.evaluate("(()=>{const c=document.querySelector('.clive canvas'); const d=c.getContext('2d').getImageData(0,0,c.width,c.height).data; let s=0,n=0; for(let i=0;i<d.length;i+=97){s+=d[i]+d[i+1]*3+d[i+2]*7;n++} return [Math.round(s/n*100), d[0]+d[1]+d[2]]})()")
        s1 = snap(); time.sleep(0.9); s2 = snap(); time.sleep(0.9); s3 = snap()
        check("canvas shows moving video (not a still/black)", len({s1[0], s2[0], s3[0]}) >= 2 and s1[0] > 500, (s1, s2, s3))
        cap = poll("(()=>{const c=document.querySelector('.clive .cap'); return c?c.textContent:null})()", 8)
        check("captions play on the clip card too (clip's own words, style from the settings)", cap is not None, cap)
        # edit the text -> new words appear
        ta = pg.locator(".clip .txt").first; ta.fill("zebra aslan fil kaplan zürafa"); 
        got = poll("(()=>{const c=document.querySelector('.clive .cap'); return c&&/zebra|aslan|fil|kaplan|z.rafa/i.test(c.textContent)?c.textContent:null})()", 12)
        check("editing the caption text changes the live caption", got is not None, got)
        # size slider affects the clip card as well
        setk("caption_size", 120); fs = poll("(()=>{const c=document.querySelector('.clive .cap'); if(!c) return null; const f=parseFloat(getComputedStyle(c).fontSize); return f>=100?f:null})()", 6)
        check("the same slider resizes the caption in the clip card too", fs is not None, fs)
        # replan on zoom change
        pg.wait_for_timeout(200); np0 = len([u for u in reqs if "/api/cropplan" in u]); setk("zoom", 1.3); pg.wait_for_timeout(3500)
        np1 = len([u for u in reqs if "/api/cropplan" in u]); check("changing zoom asks for a new camera path", np1 > np0, (np0, np1))
        pg.evaluate("document.querySelector('[data-k=zoom]').value=1.0; document.querySelector('[data-k=zoom]').dispatchEvent(new Event('input',{bubbles:true}))")
        # fast preview still works, click returns to live
        pg.locator(".pvbtn").first.click(); pg.wait_for_selector(".pvbox img", timeout=60000)
        check("'Hızlı kare' still makes the exact frame", pg.locator(".pvbox img").count() == 1)
        pg.locator(".pvbox img").click(); pg.wait_for_selector(".pvbox .clive", timeout=3000)
        check("clicking the frame returns to the live box", pg.locator(".pvbox .clive").count() == 1)
        # closing the card releases the video
        pg.wait_for_function("document.querySelectorAll('.clive video').length==1", timeout=20000)
        pg.evaluate("document.querySelector('#clips .clip').open=false"); time.sleep(0.6)
        check("closing the clip stops its video (saves CPU)", pg.evaluate("document.querySelectorAll('.clive video').length")==0)
        # speed: frames per second with everything live
        pg.evaluate("document.querySelector('#clips .clip').open=true"); time.sleep(2.0)
        fps = pg.evaluate("new Promise(r=>{let n=0,t0=performance.now();function f(){n++; if(performance.now()-t0>2000) r(n/2); else requestAnimationFrame(f)} requestAnimationFrame(f)})")
        print("   page frame rate while 10 live boxes run: %.0f fps (software rendering, no GPU)" % fps)
        check("page stays responsive (>= 12 fps even without a GPU)", fps >= 12, fps)
        check("no JS errors", not errs, errs)
        pg.screenshot(path="/tmp/live_ui.png", full_page=False)
        pg.locator(".livewrap").scroll_into_view_if_needed(); pg.screenshot(path="/tmp/live_settings.png", full_page=False)
        b.close()
finally:
    srv.terminate()
print("ALL PASS" if not FAIL else f"FAILS: {FAIL}")
sys.exit(1 if FAIL else 0)
