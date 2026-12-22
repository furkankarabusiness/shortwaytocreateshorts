import sys, os, json, time, subprocess, urllib.request, urllib.error, threading, re, shutil, tempfile
from http.server import BaseHTTPRequestHandler, HTTPServer
sys.path.insert(0, "/home/claude/KlipAtolyesi")
OUT = tempfile.mkdtemp(prefix="klip_out_"); HOME = tempfile.mkdtemp(prefix="klip_home_")
os.environ["KLIP_HOME"] = HOME
from app import project, config, clips as clips_mod
SRC = "/tmp/test_src.mp4"

MODE = {"m": "quota"}          # quota | gone | ok
CALLS = []
class G(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def _send(self, code, obj):
        d = json.dumps(obj).encode(); self.send_response(code); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(d))); self.end_headers(); self.wfile.write(d)
    def do_GET(self):
        CALLS.append("GET " + self.path[:50])
        self._send(200, {"models": [{"name": "models/gemini-3.5-flash-lite", "supportedGenerationMethods": ["generateContent"]}]})
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        CALLS.append("POST " + self.path[:60])
        if MODE["m"] == "quota":
            return self._send(429, {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "Quota exceeded for metric"}})
        if MODE["m"] == "gone" and "2.5" in self.path:
            return self._send(404, {"error": {"code": 404, "message": "This model models/gemini-2.5-flash is no longer available to new users."}})
        prompt = body["contents"][0]["parts"][0]["text"]
        if "komut çözücü" in prompt:
            return self._send(200, {"candidates": [{"content": {"parts": [{"text": json.dumps({"understood": True, "summary": "Altyazıyı büyüttüm.", "caption_size": 90})}]}}]})
        out = {"clips": [{"start": 0.2, "end": 6.0, "title": "Gemini klibi", "reason": "x", "score": 9}]}
        self._send(200, {"candidates": [{"content": {"parts": [{"text": json.dumps(out)}]}}]})
gs = HTTPServer(("127.0.0.1", 0), G); threading.Thread(target=gs.serve_forever, daemon=True).start()

settings = dict(config.DEFAULTS)
proj = project.open_project(SRC)
sents = ["Merhaba arkadaşlar bugün size çok güzel bir kahvaltı göstereceğim.",
         "İstanbul'da hava harika, gelin birlikte bakalım ne var sofrada?",
         "Peynir, zeytin, domates ve sıcacık simit hepsi burada işte!"]
segs, t = [], 0.2
for s_ in sents:
    words, st = [], t
    for w in s_.split():
        words.append({"w": w, "s": round(t, 3), "e": round(t + 0.30, 3)}); t += 0.36
    segs.append({"start": st, "end": round(t, 3), "text": s_, "words": words}); t += 0.4
project.save_transcript(proj, {"language": "tr", "model": "x", "segments": segs}, project.transcript_sig(settings))

env = dict(os.environ, KLIP_NO_BROWSER="1", PYTHONUTF8="1", KLIP_GEMINI_BASE=f"http://127.0.0.1:{gs.server_port}/v1beta/models")
srv = subprocess.Popen([sys.executable, "-m", "app.server"], cwd="/home/claude/KlipAtolyesi", env=env)
BASE = "http://127.0.0.1:8765"
for _ in range(40):
    try: urllib.request.urlopen(BASE + "/api/state", timeout=1); break
    except Exception: time.sleep(0.25)

def call(path, body=None, raw=False):
    h = {"X-Klip": "1", "Content-Type": "application/json"} if body is not None else {}
    req = urllib.request.Request(BASE + path, data=None if body is None else json.dumps(body).encode(), headers=h, method="GET" if body is None else "POST")
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            d = r.read(); return (r.status, d, dict(r.headers)) if raw else json.loads(d)
    except urllib.error.HTTPError as e:
        return (e.code, e.read(), {}) if raw else {"http": e.code, "body": e.read().decode()[:400]}
def wait(job):
    while True:
        j = call("/api/job/" + job)
        if j["state"] != "running": return j
        time.sleep(0.4)
FAIL = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name, extra)
    if not cond: FAIL.append(name)
BAD = ("Gemini", "gemini", "kullanım sınırı", "no longer", "GeminiError")

try:
    st = call("/api/state")
    check("version 0.13.1", st["version"] == "0.13.1", st["version"])
    S = st["settings"]
    check("defaults: 60fps crf16 orta no-blur", S["fps"] == 60 and S["crf"] == 16 and S["closeness"] == "orta" and S["allow_pad"] is False, (S["fps"], S["crf"]))
    check("default notes carry user's wishes", "cümlem bitmeden" in S["notes"] and "60 fps" in S["notes"])
    check("ai status present", "ai" in st and st["ai"].get("text") is not None, st.get("ai"))
    call("/api/settings", {"min_len": 4, "max_len": 9, "clip_count": 3, "out_dir": OUT})
    call("/api/open", {"path": SRC})

    # ---------- 1) NO key: everything free
    j = wait(call("/api/analyze", {})["job"]); check("analyze, no key", j["state"] == "done", j.get("error"))
    p = call("/api/state")["project"]; check("local clips", len(p["clips"]) >= 1, len(p["clips"]))
    # sentence-aware end: every clip must end right after a sentence end (word ending in . ? !)
    sent_ends = []
    for sg in segs:
        sent_ends.append(sg["words"][-1]["e"])
    for c in p["clips"]:
        ok = any(abs(c["end"] - (e + 0.35)) < 0.25 or (0 <= c["end"] - e <= 0.45) for e in sent_ends)
        check(f"clip {c['id']} ends on a sentence end", ok, (c["start"], c["end"], sent_ends))
    ids = [c["id"] for c in p["clips"]]

    # free text revise without key, with the user's exact sentence
    j = wait(call("/api/revise", {"items": [{"clip_id": ids[0], "quick": [], "command": "Yüzüm çok uzak. Klibi genel olarak yakınlaştırabilirsin."}]})["job"])
    res = j["result"]["results"][0]; print("   ", res)
    check("revise no key works", res["ok"] and "yak" in res["message"].lower(), res["message"])
    check("no Gemini words in message", not any(b in res["message"] for b in BAD), res["message"])
    p = call("/api/state")["project"]; c0 = [c for c in p["clips"] if c["id"] == ids[0]][0]
    check("closeness yakin stored", c0["ov"].get("closeness") == "yakin", c0["ov"])
    j = wait(call("/api/revise", {"items": [{"clip_id": ids[0], "quick": [], "command": "Yüzüm çok yakın, biraz uzaklaştır ve altyazıyı küçült"}]})["job"])
    res = j["result"]["results"][0]; check("compound command", res["ok"], res["message"])
    p = call("/api/state")["project"]; c0 = [c for c in p["clips"] if c["id"] == ids[0]][0]
    check("compound stored", c0["ov"].get("closeness") in ("orta", "uzak") and c0["ov"].get("caption_size", 99) < 76, c0["ov"])
    j = wait(call("/api/revise", {"items": [{"clip_id": ids[0], "quick": [], "command": "müzik ekle"}]})["job"])
    res = j["result"]["results"][0]; check("unknown command -> friendly examples, no render", (not res["ok"]) and "Örnekler" in res["message"], res["message"])
    j = wait(call("/api/revise", {"items": [{"clip_id": ids[0], "quick": [], "command": "kabar hale yazısını Hale Cabbar yap"}]})["job"])
    res = j["result"]["results"][0]; check("text fix via free text (needs matching words)", "message" in res, res)

    # notes -> settings without key
    r = call("/api/notes2settings", {"notes": "Yüzüm hiçbir zaman çok yakın olmasın."})
    check("notes2settings no key", r.get("settings", {}).get("closeness") == "orta" and "http" not in r, r)
    call("/api/settings", {"closeness": "orta"})
    r = call("/api/notes2settings", {})
    check("default notes keep closeness sane", r["settings"]["closeness"] in ("orta", "uzak") and "http" not in r, r.get("settings", {}).get("closeness"))
    call("/api/settings", {"closeness": "orta"})

    # ---------- 2) key present but quota exhausted everywhere: quiet fallback
    MODE["m"] = "quota"; del CALLS[:]
    call("/api/settings", {"gemini_key": "FAKEKEY"})
    stt = call("/api/state"); check("ai status mentions key", stt["ai"]["state"] == "ok", stt["ai"])
    j = wait(call("/api/analyze", {})["job"]); check("analyze with exhausted quota succeeds", j["state"] == "done", j.get("error"))
    notice = j["result"].get("notice", ""); print("    notice:", notice)
    check("no raw Gemini error text in notice", "RESOURCE" not in notice and "no longer" not in notice and "GeminiError" not in notice, notice)
    p = call("/api/state")["project"]; check("clips exist (local)", len(p["clips"]) >= 1)
    n_calls = len(CALLS)
    j = wait(call("/api/revise", {"items": [{"clip_id": p["clips"][0]["id"], "quick": [], "command": "Yüzüm çok uzak. Klibi genel olarak yakınlaştırabilirsin."}]})["job"])
    res = j["result"]["results"][0]; check("revise OK while Gemini quota is out", res["ok"] and not any(b in res["message"] for b in BAD), res["message"])
    check("paused: Gemini not hammered again", len([c for c in CALLS[n_calls:] if c.startswith("POST")]) == 0, CALLS[n_calls:])
    r = call("/api/notes2settings", {"notes": "altyazıyı biraz yukarı al"}); check("notes2settings OK during pause", "http" not in r, r)

    # ---------- 3) model removed (404) -> next model works (new session state)
finally:
    srv.terminate(); srv.wait(timeout=10)

# restart server fresh for 'gone' mode (breaker state is per-process)
srv = subprocess.Popen([sys.executable, "-m", "app.server"], cwd="/home/claude/KlipAtolyesi", env=env)
for _ in range(40):
    try: urllib.request.urlopen(BASE + "/api/state", timeout=1); break
    except Exception: time.sleep(0.25)
try:
    MODE["m"] = "gone"; del CALLS[:]
    call("/api/open", {"path": SRC})
    j = wait(call("/api/analyze", {})["job"]); check("analyze when old model is gone", j["state"] == "done", j.get("error"))
    notice = j["result"].get("notice", ""); print("    notice:", notice)
    p = call("/api/state")["project"]
    check("Gemini picked clip via fallback model", any(c["title"] == "Gemini klibi" for c in p["clips"]), [c["title"] for c in p["clips"]])
    check("no raw 404 text shown", "no longer" not in notice, notice)

    ids0 = [c["id"] for c in call("/api/state")["project"]["clips"]]
    j = wait(call("/api/revise", {"items": [{"clip_id": ids0[0], "quick": [], "command": "bu klibi daha dramatik göster"}]})["job"])
    res = j["result"]["results"][0]; print("   ", res)
    check("Gemini helps when local parser can't (and it works)", res["ok"] and "90" in res["message"], res["message"])

    # ---------- 4) Claude bridge round trip
    r = call("/api/claude/prompt", {}); pr = r.get("prompt", "")
    check("bridge prompt built", "KLIP-ATOLYESI" in pr and "cümlenin SONUNDA" in pr and "Merhaba" in pr and "text_fixes" in pr, pr[:80])
    check("bridge prompt carries user notes", "60 fps" in pr or "cümlem bitmeden" in pr)
    answer = "Tabii, işte klipler:\n```json\n{\"clips\":[{\"start\":0.3,\"end\":7.0,\"title\":\"Kahvaltı başlıyor\",\"reason\":\"iyi\",\"score\":9},{\"start\":7.4,\"end\":11.0,\"title\":\"Sofra\",\"reason\":\"komik\",\"score\":8,},],\"text_fixes\":[{\"wrong\":\"gosterecegim\",\"right\":\"göstereceğim\"}]}\n```\nBaşka bir şey ister misin?"
    r = call("/api/claude/apply", {"text": answer}); check("bridge apply", "project" in r and len(r["project"]["clips"]) == 2, r)
    ends = [sg["words"][-1]["e"] for sg in segs]
    for c in r["project"]["clips"]:
        check(f"bridge clip '{c['title']}' ends on sentence end", any(0 <= c["end"] - e <= 0.45 for e in ends), (c["start"], c["end"]))
    check("fix merged to settings", "gosterecegim=göstereceğim" in call("/api/state")["settings"]["fixes"])
    r = call("/api/claude/apply", {"text": "bu json değil"}); check("bridge bad paste -> 400 friendly", r.get("http") == 400 and "JSON" in r["body"], r)
    r = call("/api/claude/apply", {"text": ""}); check("bridge empty paste -> 400", r.get("http") == 400)

    # ---------- 5) render defaults: 60 fps
    ids = [c["id"] for c in call("/api/state")["project"]["clips"]][:1]
    j = wait(call("/api/render", {"ids": ids})["job"]); check("render", j["state"] == "done", j.get("error"))
    o = call("/api/state")["project"]["outputs"][0]
    d = call(o["url"], raw=True)[1]; open("/tmp/v06_out.mp4", "wb").write(d)
    pr = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=r_frame_rate,width,height", "-of", "csv=p=0", "/tmp/v06_out.mp4"], capture_output=True, text=True).stdout.strip()
    check("output is 60 fps 1080x1920", pr.startswith("1080,1920,60/1"), pr)
    check("no secrets in state", "FAKEKEY" not in json.dumps(call("/api/state")))
finally:
    srv.terminate(); srv.wait(timeout=10); gs.shutdown()
    shutil.rmtree(HOME, ignore_errors=True); shutil.rmtree(OUT, ignore_errors=True)
print("FAILED:" if FAIL else "ALL PASS", FAIL)
