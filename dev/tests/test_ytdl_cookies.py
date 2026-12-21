"""Bot-check fallback in ytdl.download with a fake yt_dlp (no network)."""
import os, sys, types, tempfile, pathlib
os.environ["KLIP_HOME"] = tempfile.mkdtemp(prefix="kh_yt_")
sys.path.insert(0, "/home/claude/KlipAtolyesi")

CALLS = []
BEHAVE = {}
class DC(Exception): pass
class FakeYDL:
    def __init__(self, opts): self.o = opts
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def _key(self):
        if "cookiesfrombrowser" in self.o: return self.o["cookiesfrombrowser"][0]
        if "cookiefile" in self.o: return "file"
        return "none"
    def extract_info(self, url, download=False):
        k = self._key(); CALLS.append(k)
        r = BEHAVE.get(k, "bot" if k == "none" else "nocookies")
        if r == "ok": return {"id": "abc123", "title": "Test video", "webpage_url": url}
        if r == "bot": raise Exception("ERROR: [youtube] abc: Sign in to confirm you’re not a bot. Use --cookies-from-browser")
        if r == "nocookies": raise Exception(f"could not find {k} cookies database in /x")
        if r == "dpapi": raise Exception("Failed to decrypt with DPAPI. See https://github.com/yt-dlp/yt-dlp/issues/10927")
        if r == "private": raise Exception("ERROR: Private video. Sign in if you've been granted access")
    def download(self, urls):
        f = pathlib.Path(self.o["outtmpl"].replace("%(ext)s", "mp4")); f.parent.mkdir(parents=True, exist_ok=True); f.write_bytes(b"x" * 10)
yd = types.ModuleType("yt_dlp"); yd.YoutubeDL = FakeYDL
ut = types.ModuleType("yt_dlp.utils"); ut.DownloadCancelled = DC; yd.utils = ut
sys.modules["yt_dlp"] = yd; sys.modules["yt_dlp.utils"] = ut
from app import ytdl, config, media

fails = []
def ok(n, c, extra=""):
    print(("PASS " if c else "FAIL ") + n, "" if c else extra)
    if not c: fails.append(n)
def run(settings, behave, reset=True):
    CALLS.clear(); BEHAVE.clear(); BEHAVE.update(behave)
    if reset: ytdl._REMEMBER.clear()
    msgs = []
    try:
        p = ytdl.download("https://youtu.be/abc", lambda m, f=0: msgs.append(m), lambda: False, settings)
        return p, None, msgs
    except Exception as e:
        return None, str(e), msgs

# 1 works without cookies
p, err, m = run({"yt_cookies": "auto"}, {"none": "ok"})
ok("no bot check -> no cookie attempts", p and CALLS == ["none"], CALLS)
# 2 bot -> firefox missing, edge DPAPI, chrome ok
p, err, m = run({"yt_cookies": "auto"}, {"none": "bot", "chrome": "dpapi", "edge": "dpapi", "firefox": "ok"})
ok("auto: Chrome first, falls through to firefox", p and CALLS == ["none", "chrome", "edge", "firefox"], (CALLS, err))
ok("progress says which browser is tried", any("Edge" in x for x in m), m)
# 3 remembered source starts first next time
p, err, m = run({"yt_cookies": "auto"}, {"none": "bot", "firefox": "ok"}, reset=False)
ok("remembered cookie source used first", p and CALLS == ["firefox"], CALLS)
# 4 everything fails -> friendly message
p, err, m = run({"yt_cookies": "auto"}, {"none": "bot"})
ok("all fail -> friendly Turkish error, no Firefox push", err and "Firefox" not in err.split("denenen")[-1].split(")")[-1] and "YouTube Studio" in err and "cookies.txt" in err and "Traceback" not in err, err)
ok("tried all four browsers", CALLS == ["none", "chrome", "edge", "firefox", "brave"], CALLS)
# 5 off -> no cookie attempts
p, err, m = run({"yt_cookies": "off"}, {"none": "bot", "firefox": "ok"})
ok("off: never touches cookies", err and CALLS == ["none"] and "Otomatik" in err, (CALLS, err))
# 6 a specific browser
p, err, m = run({"yt_cookies": "chrome"}, {"none": "bot", "chrome": "ok"})
ok("only chrome", p and CALLS == ["none", "chrome"], CALLS)
# 7 cookies.txt first
cf = pathlib.Path(tempfile.mkdtemp()) / "cookies.txt"; cf.write_text("# Netscape")
p, err, m = run({"yt_cookies": "auto", "yt_cookie_file": str(cf)}, {"none": "bot", "file": "ok"})
ok("cookies.txt tried before browsers", p and CALLS == ["none", "file"], CALLS)
# 7b a cookies.txt dropped into the app's data folder is found by itself (no setting needed)
(config.DATA / "cookies.txt").write_text("# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t0\tSID\tabc\n")
p, err, m = run({"yt_cookies": "auto"}, {"none": "bot", "file": "ok"})
ok("cookies.txt in data folder auto-found", p and CALLS == ["none", "file"], (CALLS, err))
p, err, m = run({"yt_cookies": "off"}, {"none": "bot", "file": "ok"})
ok("off ignores found cookies.txt", err and CALLS == ["none"], CALLS)
(config.DATA / "cookies.txt").unlink()
# 8 non-bot error is not retried with cookies
p, err, m = run({"yt_cookies": "auto"}, {"none": "private"})
ok("private video: no cookie attempts + friendly", err and CALLS == ["none"] and "gizli" in err, (CALLS, err))
# 9 settings validation in server
from app import server
c = server._clean_settings({"yt_cookies": "firefox", "yt_cookie_file": ' "C:\\a\\cookies.txt" '})
ok("settings accepted", c == {"yt_cookies": "firefox", "yt_cookie_file": "C:\\a\\cookies.txt"}, c)
ok("bad choice ignored", "yt_cookies" not in server._clean_settings({"yt_cookies": "evil"}))
ok("defaults present", config.DEFAULTS["yt_cookies"] == "auto")
ok("data_dir exposed to the UI", config.public_settings({}).get("data_dir") == str(config.DATA))
print("ALL PASS" if not fails else f"FAILS: {fails}")
sys.exit(1 if fails else 0)
