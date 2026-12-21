import sys, os, json, time, subprocess, urllib.request, urllib.error, threading, re, shutil, tempfile
from http.server import BaseHTTPRequestHandler, HTTPServer
sys.path.insert(0, "/home/claude/KlipAtolyesi")

OUT = tempfile.mkdtemp(prefix="klip_out_")
HOME = tempfile.mkdtemp(prefix="klip_home_")
os.environ["KLIP_HOME"] = HOME
from app import project, config
SRC = "/tmp/test_src.mp4"

# ---- fake Gemini
CALLS = []
class G(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        d = json.dumps({"models": [{"name": "models/gemini-3.5-flash-lite", "supportedGenerationMethods": ["generateContent"]}]}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(d))); self.end_headers(); self.wfile.write(d)
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        prompt = body["contents"][0]["parts"][0]["text"]
        CALLS.append(prompt[:60])
        if "komut çözücü" in prompt or "ayar çözücü" in prompt:
            cmd = prompt.split("Kullanıcının komutu:")[-1]
            if "ayar çözücü" in prompt:
                out = {"understood": True, "summary": "Yüz uzak, altyazı yukarıda.", "closeness": "uzak", "caption_y": 50}
            elif "uzak" in cmd:
                out = {"understood": True, "summary": "Yüzü uzaklaştırıp sola aldım.", "closeness": "uzak", "move_x": -0.1,
                       "start_delta": 0.0, "text_fixes": [{"wrong": "güzel", "right": "harika"}], "caption_size": 90}
            else:
                out = {"understood": False, "summary": "Bu araçla kliplere müzik eklenemiyor."}
        elif "yanlış duyulmuş" in prompt:
            items = []
            for m in re.finditer(r"^\[(\d+)\] (.*)$", prompt, re.M):
                items.append({"id": int(m.group(1)), "text": m.group(2).replace("gösterecağim", "göstereceğim")})
            out = {"items": items}
        else:
            out = {"clips": [{"start": 0.2, "end": 6.0, "title": "Kahvaltı sofrası", "reason": "x", "score": 9},
                             {"start": 6.2, "end": 12.0, "title": "Simit ve peynir", "reason": "y", "score": 7}]}
        data = json.dumps({"candidates": [{"content": {"parts": [{"text": json.dumps(out)}]}}]}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
gs = HTTPServer(("127.0.0.1", 0), G); threading.Thread(target=gs.serve_forever, daemon=True).start()

settings = dict(config.DEFAULTS)
proj = project.open_project(SRC)
sents = ["Merhaba arkadaşlar bugün size çok güzel bir kahvaltı gösterecağim.",
         "İstanbul'da hava harika, gelin birlikte bakalım ne var sofrada?",
         "Peynir, zeytin, domates ve sıcacık simit hepsi burada işte!"]
segs, t = [], 0.2
for s_ in sents:
    words, st = [], t
    for w in s_.split():
        words.append({"w": w, "s": round(t, 3), "e": round(t + 0.30, 3)}); t += 0.36
    segs.append({"start": st, "end": round(t, 3), "text": s_, "words": words}); t += 0.4
project.save_transcript(proj, {"language": "tr", "model": "x", "segments": segs}, project.transcript_sig(settings))

PORT = 8765
env = dict(os.environ, KLIP_NO_BROWSER="1", PYTHONUTF8="1", KLIP_GEMINI_BASE=f"http://127.0.0.1:{gs.server_port}/v1beta/models")
srv = subprocess.Popen([sys.executable, "-m", "app.server"], cwd="/home/claude/KlipAtolyesi", env=env)
BASE = f"http://127.0.0.1:{PORT}"
for _ in range(40):
    try: urllib.request.urlopen(BASE + "/api/state", timeout=1); break
    except Exception: time.sleep(0.25)

def call(path, body=None, raw=False):
    h = {"X-Klip": "1", "Content-Type": "application/json"} if body is not None else {}
    req = urllib.request.Request(BASE + path, data=None if body is None else json.dumps(body).encode(), headers=h,
                                 method="GET" if body is None else "POST")
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            d = r.read(); return (r.status, d, dict(r.headers)) if raw else json.loads(d)
    except urllib.error.HTTPError as e:
        return (e.code, e.read(), {}) if raw else {"http": e.code, "body": e.read().decode()[:300]}
def wait(job):
    while True:
        j = call("/api/job/" + job)
        if j["state"] != "running": return j
        time.sleep(0.4)
FAIL = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name, extra)
    if not cond: FAIL.append(name)

try:
    st = call("/api/state")
    check("version 0.11.0", st["version"] == "0.11.0", st["version"])
    check("default model turbo", st["settings"]["whisper_model"] == "large-v3-turbo")
    check("out_default", bool(st["settings"].get("out_default")), st["settings"].get("out_default"))
    r = call("/api/settings", {"min_len": 4, "max_len": 9, "clip_count": 3, "closeness": "yakin", "allow_pad": False, "ai_fix_text": "true", "notes": "yüzüm uzak olsun", "out_dir": OUT})["settings"]
    check("settings bool/choice", r["closeness"] == "yakin" and r["allow_pad"] is False and r["ai_fix_text"] is True and r["notes"].startswith("yüz"))
    check("bad choice ignored", call("/api/settings", {"closeness": "dev"})["settings"]["closeness"] == "yakin")
    call("/api/settings", {"closeness": "orta", "allow_pad": True})
    check("settings file in user dir", os.path.isfile(os.path.join(HOME, "ayarlar.json")))
    call("/api/open", {"path": SRC})

    # --- without key: analysis works, no fix
    j = wait(call("/api/analyze", {})["job"]); check("analyze (no key)", j["state"] == "done", j.get("error"))
    p = call("/api/state")["project"]; n0 = len(p["clips"]); check("heuristic clips", n0 >= 1, n0)

    # --- with key: Gemini selection + text fix
    call("/api/settings", {"gemini_key": "FAKEKEY"})
    j = wait(call("/api/analyze", {})["job"]); check("analyze (gemini)", j["state"] == "done", j.get("error") or j["result"])
    p = call("/api/state")["project"]
    check("gemini clips", [c["title"] for c in p["clips"]][:2] == ["Kahvaltı sofrası", "Simit ve peynir"], [c["title"] for c in p["clips"]])
    c0 = p["clips"][0]
    check("text fixed by gemini", "göstereceğim" in (c0["text_override"] or "") , c0["text_override"])
    check("fix note", "düzeltildi" in j["result"]["notice"], j["result"]["notice"])

    # --- render
    ids = [c["id"] for c in p["clips"]]
    j = wait(call("/api/render", {"ids": ids})["job"]); check("render", j["state"] == "done", j.get("error"))
    p = call("/api/state")["project"]
    o = [x for x in p["outputs"] if x["clip_id"] == ids[0]]
    check("v1 output", len(o) == 1 and o[0]["ver"] == 1, [(x["name"], x["ver"]) for x in p["outputs"]])

    # --- revise: chips only
    j = wait(call("/api/revise", {"items": [{"clip_id": ids[0], "quick": ["uzaklastir", "sola", "alt_kucult"], "command": ""}]})["job"])
    check("revise chips job", j["state"] == "done", j.get("error"))
    res = j["result"]["results"][0]; print("   ", res)
    check("chips ok + v2", res["ok"] and res["ver"] == 2 and res["file"].endswith("v2.mp4"))
    p = call("/api/state")["project"]; c0 = [c for c in p["clips"] if c["id"] == ids[0]][0]
    check("ov saved", c0["ov"].get("closeness") == "uzak" and c0["ov"].get("shift_x", 0) > 0 and c0["ov"].get("caption_size") == 68, c0["ov"])
    outs = [x for x in p["outputs"] if x["clip_id"] == ids[0]]
    check("both versions listed", sorted(x["ver"] for x in outs) == [1, 2], [x["name"] for x in outs])
    check("other clip untouched", all(c.get("ov", {}) == {} for c in p["clips"] if c["id"] != ids[0]))
    st, data, hdr = call(outs[0]["url"], raw=True); check("v2 downloadable", st == 200 and len(data) > 20000, len(data))

    # --- revise multiple clips at once
    j = wait(call("/api/revise", {"items": [{"clip_id": i, "quick": ["yaklastir"], "command": ""} for i in ids]})["job"])
    check("multi revise", all(r["ok"] for r in j["result"]["results"]) and len(j["result"]["results"]) == len(ids), j["result"])

    # --- without key free text -> clear message
    call("/api/settings", {"gemini_key": ""})  # empty keeps key
    # reset clip
    r = call("/api/resetclip", {"id": ids[0]}); check("reset clip", [c for c in r["project"]["clips"] if c["id"] == ids[0]][0]["ov"] == {})

    # --- preview video
    j = wait(call("/api/previewvideo", {"ids": ids[:1]})["job"]); check("preview video job", j["state"] == "done", j.get("error"))
    url = list(j["result"]["files"].values())[0]
    st, data, hdr = call(url, raw=True); check("preview video served", st == 200 and len(data) > 5000, (st, len(data)))
    open("/tmp/pv_test.mp4", "wb").write(data)
    sz = subprocess.run(["ffprobe" if shutil.which("ffprobe") else "true"], capture_output=True)
    t0 = time.time(); j = wait(call("/api/previewvideo", {"ids": ids[:1]})["job"])
    check("preview cached (fast)", time.time() - t0 < 3, round(time.time() - t0, 1))

    # --- style gallery
    for sty in ("kalin", "minimal", "altin", "kapali"):
        st, data, hdr = call("/api/styleprev?style=" + sty, raw=True)
        check("styleprev " + sty, st == 200 and data[:2] == b"\xff\xd8" and len(data) > 3000, len(data))
        open(f"/tmp/sty_{sty}.jpg", "wb").write(data)
    st, data, _ = call("/api/styleprev?style=nope", raw=True); check("styleprev bad style 400", st == 400)

    # --- notes -> settings
    call("/api/settings", {"gemini_key": "FAKEKEY"})
    r = call("/api/notes2settings", {}); print("   ", r.get("summary"), r.get("changed"))
    check("notes2settings", r.get("settings", {}).get("closeness") == "uzak", r.get("settings", {}).get("closeness"))
    check("hash: no secrets in state", "FAKEKEY" not in json.dumps(call("/api/state")))
finally:
    srv.terminate(); srv.wait(timeout=10); gs.shutdown()
    shutil.rmtree(HOME, ignore_errors=True); shutil.rmtree(OUT, ignore_errors=True)
print("FAILED:" if FAIL else "ALL PASS", FAIL)
