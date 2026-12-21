"""v0.11.0: the app updates itself before opening; a second click opens the running one; a newer version replaces it."""
import sys, os, json, time, shutil, subprocess, socket, urllib.request, zipfile
SRC = "/home/claude/KlipAtolyesi"; INST = "/tmp/inst2/KlipAtolyesi"; WEB = "/tmp/fakeweb2"; HOME = "/tmp/inst2/home"
FAIL = []
def check(n, c, x=""):
    print(("PASS " if c else "FAIL ") + n, "" if c else x)
    if not c: FAIL.append(n)
shutil.rmtree("/tmp/inst2", ignore_errors=True); shutil.rmtree(WEB, ignore_errors=True)
shutil.copytree(SRC, INST, ignore=shutil.ignore_patterns("__pycache__", "veri", "Klipler")); os.makedirs(WEB + "/raw/app")

def publish(ver):
    with zipfile.ZipFile(WEB + "/repo.zip", "w") as z:
        for d, _, fs in os.walk(SRC + "/app"):
            for f in fs:
                if f.endswith(".pyc"): continue
                p = os.path.join(d, f); rel = os.path.relpath(p, SRC); data = open(p, "rb").read()
                if rel == "app/__init__.py": data = ('__version__ = "%s"\n' % ver).encode()
                z.writestr("klip-main/" + rel, data)
    open(WEB + "/raw/app/__init__.py", "w").write('__version__ = "%s"\n' % ver)

publish("9.0.0")
env = dict(os.environ, NO_PROXY="127.0.0.1", KLIP_NO_BROWSER="1", PYTHONUTF8="1", KLIP_HOME=HOME,
           KLIP_UPDATE_VERSION_URL="http://127.0.0.1:9099/raw/app/__init__.py", KLIP_UPDATE_ZIP_URL="http://127.0.0.1:9099/repo.zip")
env.pop("KLIP_NO_UPDATE", None); env.pop("KLIP_UPDATED", None)
web = subprocess.Popen([sys.executable, "-m", "http.server", "9099", "--bind", "127.0.0.1", "--directory", WEB], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
def start():
    return subprocess.Popen([sys.executable, "-m", "app.server"], cwd=INST, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
def ping():
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open("http://127.0.0.1:8765/api/ping", timeout=1) as r: return json.load(r)
    except Exception: return None
def wait_ver(v, t=40):
    for _ in range(t * 4):
        p = ping()
        if p and p["version"] == v: return True
        time.sleep(0.25)
    return False
procs = []
try:
    time.sleep(0.5); check("port 8765 is free before the test", ping() is None)
    procs.append(start())
    check("first start: updates itself BEFORE opening (no button needed)", wait_ver("9.0.0"), ping())
    p2 = start(); procs.append(p2)
    try: p2.wait(timeout=20); ended = True
    except subprocess.TimeoutExpired: ended = False
    check("second click: opens the running one and exits (no second server)", ended and ping()["version"] == "9.0.0")
    with socket.socket() as s: check("nothing on the next port", s.connect_ex(("127.0.0.1", 8766)) != 0)
    publish("9.1.0"); time.sleep(0.3)
    procs.append(start())
    check("click after a new release: old one closes, the new version opens on the same address", wait_ver("9.1.0"), ping())
    env2 = dict(env, KLIP_UPDATE_VERSION_URL="http://127.0.0.1:9/x")
    urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:8765/api/quit", b"{}", {"X-Klip": "1"}), timeout=5).read()
    time.sleep(1.5)
    check("'Aracı kapat' closes it", ping() is None, ping())
    env.update(env2); procs.append(start())
    check("no internet for the update check: still opens", wait_ver("9.1.0"), ping())
    urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:8765/api/quit", b"{}", {"X-Klip": "1"}), timeout=5).read()
finally:
    import signal
    for p in procs:
        try: os.killpg(p.pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError): pass
    web.kill()
print("ALL PASS" if not FAIL else f"FAILS: {FAIL}")
sys.exit(1 if FAIL else 0)
