import sys, os, json, time, shutil, subprocess, socket, urllib.request, urllib.error, zipfile
SRC = "/home/claude/KlipAtolyesi"; INST = "/tmp/inst/KlipAtolyesi"; WEB = "/tmp/fakeweb"
shutil.rmtree("/tmp/inst", ignore_errors=True); shutil.rmtree(WEB, ignore_errors=True)
shutil.copytree(SRC, INST, ignore=shutil.ignore_patterns("__pycache__", "veri", "Klipler"))
os.makedirs(WEB)
# "remote repo": version 0.12.0, new file, changed requirements, plus malicious paths that must be skipped
with zipfile.ZipFile(WEB + "/repo.zip", "w") as z:
    for d, _, fs in os.walk(SRC):
        for f in fs:
            p = os.path.join(d, f); rel = os.path.relpath(p, SRC)
            if "__pycache__" in rel or rel.startswith(("veri", "Klipler")) or f == "ayarlar.json": continue
            data = open(p, "rb").read()
            if rel == "app/__init__.py": data = data.replace(b"0.12.0", b"9.9.9")
            if rel == "requirements.txt": data += b"# deneme\n"
            if rel == "baslat.bat": data += b"REM degisti\r\n"
            z.writestr("klip-main/" + rel, data)
    z.writestr("klip-main/app/yeni_modul.py", "X = 1\n")
    z.writestr("klip-main/app/../../evil.txt", "kotu")
    z.writestr("klip-main/veri/oyun.txt", "kotu")
    z.writestr("klip-main/ayarlar.json", '{"gemini_key": "ezildi"}')
    z.writestr("klip-main/.github/x.yml", "x")
    z.writestr("klip-main/rastgele.txt", "x")
os.makedirs(WEB + "/raw/app"); open(WEB + "/raw/app/__init__.py", "w").write('__version__ = "9.9.9"\n')
os.makedirs(INST + "/veri"); open(INST + "/ayarlar.json", "w").write('{"gemini_key": "benim-anahtar"}')
open(INST + "/veri/video.txt", "w").write("benim verim")
bat_before = open(INST + "/baslat.bat", "rb").read()

env = dict(os.environ, NO_PROXY="127.0.0.1", KLIP_NO_BROWSER="1", KLIP_NO_UPDATE="1", PYTHONUTF8="1",
           KLIP_UPDATE_VERSION_URL="http://127.0.0.1:9098/raw/app/__init__.py",
           KLIP_UPDATE_ZIP_URL="http://127.0.0.1:9098/repo.zip")
web = subprocess.Popen([sys.executable, "-m", "http.server", "9098", "--bind", "127.0.0.1", "--directory", WEB],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
srv = subprocess.Popen([sys.executable, "-m", "app.server"], cwd=INST, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
def up(t=30):
    for _ in range(int(t * 2)):
        try: socket.create_connection(("127.0.0.1", 8765), timeout=0.5).close(); return True
        except OSError: time.sleep(0.5)
    return False
def call(path, body=None):
    req = urllib.request.Request("http://127.0.0.1:8765" + path, data=None if body is None else json.dumps(body).encode(),
        headers={"X-Klip": "1", "Content-Type": "application/json"} if body is not None else {}, method="GET" if body is None else "POST")
    try:
        with urllib.request.urlopen(req, timeout=120) as r: return json.loads(r.read())
    except urllib.error.HTTPError as e: return {"HTTP": e.code, "body": e.read().decode()[:200]}
def mine():
    out = []
    for pid in os.listdir("/proc"):
        if pid.isdigit():
            try:
                if os.readlink(f"/proc/{pid}/cwd") == INST and b"app.server" in open(f"/proc/{pid}/cmdline", "rb").read(): out.append(int(pid))
            except OSError: pass
    return out
try:
    print("server up:", up())
    time.sleep(1.5)
    st = call("/api/state"); print("1 state version/update:", st["version"], st["update"])
    r = call("/api/update", {}); j = None
    for _ in range(240):
        j = call("/api/job/" + r["job"])
        if j["state"] != "running": break
        time.sleep(0.5)
    print("2 update job:", j["state"], j.get("error"), j.get("result"))
    print("3 new version file:", open(INST + "/app/__init__.py").read().strip().splitlines()[-1],
          "| new module:", os.path.exists(INST + "/app/yeni_modul.py"))
    print("4 protected ok:", open(INST + "/ayarlar.json").read() == '{"gemini_key": "benim-anahtar"}',
          open(INST + "/veri/video.txt").read() == "benim verim", not os.path.exists(INST + "/veri/oyun.txt"))
    print("5 traversal skipped:", not os.path.exists("/tmp/inst/evil.txt"), not os.path.exists(INST + "/evil.txt"),
          not os.path.exists(INST + "/rastgele.txt"), not os.path.exists(INST + "/.github"))
    print("6 baslat.bat untouched:", open(INST + "/baslat.bat", "rb").read() == bat_before,
          "| leftovers:", [f for f in os.listdir(INST + "/app") if f.endswith(".yeni")])
    print("7 restart:", call("/api/restart", {}))
    time.sleep(1.0); ok = up(20); time.sleep(1.5)
    st2 = call("/api/state"); print("8 after restart up:", ok, "version:", st2.get("version"), "update:", st2.get("update", {}).get("available"))
    print("9 server pids:", mine())
finally:
    for pid in mine():
        try: os.kill(pid, 15)
        except OSError: pass
    srv.terminate(); web.terminate()
