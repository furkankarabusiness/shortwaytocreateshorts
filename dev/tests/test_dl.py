import sys, os, json, time, subprocess, urllib.request, urllib.error, shutil
ROOT = "/home/claude/KlipAtolyesi"
shutil.rmtree(ROOT + "/veri", ignore_errors=True)
os.environ["NO_PROXY"] = "127.0.0.1,localhost"; os.environ["no_proxy"] = "127.0.0.1,localhost"
BASE = "http://127.0.0.1:8765"
web = subprocess.Popen([sys.executable, "-m", "http.server", "9099", "--bind", "127.0.0.1", "--directory", "/tmp"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
env = dict(os.environ, KLIP_NO_BROWSER="1", PYTHONUTF8="1")
srv = subprocess.Popen([sys.executable, "-m", "app.server"], cwd=ROOT, env=env)
import socket
for _ in range(60):
    try:
        socket.create_connection(("127.0.0.1", 8765), timeout=0.5).close(); break
    except OSError:
        time.sleep(0.5)
def call(path, body=None):
    req = urllib.request.Request(BASE + path, data=None if body is None else json.dumps(body).encode(),
        headers={"X-Klip": "1", "Content-Type": "application/json"} if body is not None else {},
        method="GET" if body is None else "POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as r: return json.loads(r.read())
    except urllib.error.HTTPError as e: return {"HTTP": e.code, "body": e.read().decode()[:200]}
def run_job(body, path="/api/download"):
    r = call(path, body)
    if "job" not in r: return r
    last = None
    for _ in range(120):
        j = call("/api/job/" + r["job"])
        if j["stage"] != last: print("   stage:", j["stage"], j["pct"]); last = j["stage"]
        if j["state"] != "running": return j
        time.sleep(0.5)
    return {"timeout": True}
try:
    print("1 non-url ->", call("/api/download", {"url": "C:\\a\\b.mp4"}))
    print("2 /api/open with url ->", call("/api/open", {"path": "https://youtu.be/abc"}))
    j = run_job({"url": "http://127.0.0.1:9099/test_src.mp4"})
    print("3 download ->", j["state"], j.get("error"), (j.get("result") or {}).get("project", {}).get("name"),
          (j.get("result") or {}).get("project", {}).get("path"))
    j2 = run_job({"url": "http://127.0.0.1:9099/test_src.mp4"})
    print("4 again (cache) ->", j2["state"], j2.get("stage"))
    st = call("/api/state"); print("5 state project ->", st["project"]["name"], st["project"]["duration"], st["project"]["width"])
    j3 = run_job({"url": "http://127.0.0.1:9099/yok.mp4"})
    print("6 404 ->", j3["state"], j3.get("error"))
    j4 = run_job({"url": "http://127.0.0.1:1/x.mp4"})
    print("7 conn refused ->", j4["state"], j4.get("error"))
finally:
    srv.terminate(); web.terminate()
