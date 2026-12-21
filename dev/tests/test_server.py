import sys, os, json, time, subprocess, urllib.request, urllib.error
sys.path.insert(0, "/home/claude/KlipAtolyesi")
from app import project, config

SRC = "/tmp/test_src.mp4"
PORT = 8765
BASE = f"http://127.0.0.1:{PORT}"

# --- seed a transcript so that Whisper (needs internet) is not required
settings = dict(config.DEFAULTS)
proj = project.open_project(SRC)
sents = ["Merhaba arkadaşlar bugün size çok güzel bir kahvaltı gösterecağim.",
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
tr = {"language": "tr", "model": "small", "segments": segs}
project.save_transcript(proj, tr, project.transcript_sig(settings))
print("seeded", proj["id"], "segments end", round(t, 1))

env = dict(os.environ, KLIP_NO_BROWSER="1", PYTHONUTF8="1")
srv = subprocess.Popen([sys.executable, "-m", "app.server"], cwd="/home/claude/KlipAtolyesi", env=env)
time.sleep(1.5)

def call(path, body=None, headers=None, raw=False):
    h = {"X-Klip": "1", "Content-Type": "application/json"} if body is not None else {}
    h.update(headers or {})
    req = urllib.request.Request(BASE + path, data=None if body is None else json.dumps(body).encode(),
                                 headers=h, method="GET" if body is None else "POST")
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            data = r.read()
            return (r.status, data, dict(r.headers)) if raw else json.loads(data)
    except urllib.error.HTTPError as e:
        return (e.code, e.read(), {}) if raw else {"http": e.code, "body": e.read().decode()[:200]}

def wait(job):
    while True:
        j = call("/api/job/" + job)
        if j["state"] != "running":
            return j
        time.sleep(0.5)

try:
    print("state", list(call("/api/state").keys()))
    print("csrf no header ->", call("/api/settings", {"clip_count": 3}, headers={"X-Klip": "0"}))
    print("bad host ->", call("/api/state", headers={"Host": "evil.example:8765"}))
    print("settings", call("/api/settings", {"clip_count": 2, "min_len": 4, "max_len": 9, "gemini_key": "", "zoom": "1.0"})["settings"]["clip_count"])
    p = call("/api/open", {"path": '"' + SRC + '"'})["project"]
    print("open", p["name"], p["transcribed"], p["duration"])
    j = wait(call("/api/analyze", {})["job"])
    print("analyze ->", j["state"], j["result"], j["error"])
    p = call("/api/state")["project"]
    for c in p["clips"]:
        print("  clip", c["id"], c["start"], c["end"], c["score"], c["title"][:40], "|", c["text"][:50])
    c0 = p["clips"][0]
    # edit text + title and save
    c0["text_override"] = "Merhaba Hale Cabbar bugün kahvaltı yapıyoruz"
    c0["title"] = "Güzel kahvaltı: İstanbul'da?"
    p = call("/api/clips", {"clips": p["clips"]})["project"]
    st, jpg, hdr = call("/api/preview", {"clip": {"start": c0["start"], "end": c0["end"], "text_override": c0["text_override"]}, "pos": 0.5}, raw=True)
    open("/tmp/api_preview.jpg", "wb").write(jpg)
    print("preview", st, len(jpg), hdr.get("X-Klip-Info"))
    ids = [c["id"] for c in p["clips"]]
    r = call("/api/render", {"ids": ids})
    print("second job while running ->", call("/api/render", {"ids": ids}))
    j = wait(r["job"])
    print("render ->", j["state"], j["result"], j["error"])
    p = call("/api/state")["project"]
    for o in p["outputs"]:
        print("  out", o["name"], o["size"], o["url"])
    if p["outputs"]:
        url = p["outputs"][0]["url"]
        st, data, hdr = call(url, headers={"Range": "bytes=0-99"}, raw=True)
        print("range", st, len(data), hdr.get("Content-Range"))
finally:
    srv.terminate()
    srv.wait()
