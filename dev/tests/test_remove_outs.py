"""v0.8.2: 'Seçilenleri araçtan sil' only removes from the tool's list (files stay on disk) +
opening another video clears the previous video's clips from the tool (files stay) + no overwrite on re-render."""
import sys, os, json, time, subprocess, tempfile, socket, shutil, urllib.request, pathlib
sys.path.insert(0, "/home/claude/KlipAtolyesi")
HOME = tempfile.mkdtemp(prefix="klip_home_"); os.environ["KLIP_HOME"] = HOME
OUTBASE = tempfile.mkdtemp(prefix="klip_out_")
from app import project, config, render
from app.common import safe_name
from app import server as S_
SRC = "/tmp/vlog_src.mp4"; SRC2 = "/tmp/vlog_src2.mp4"; SRC3 = "/tmp/vlog_src3.mp4"
for n, col in ((SRC2, "red"), (SRC3, "blue")):
    if not os.path.exists(n):
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"color=c={col}:s=320x180:d=2:r=25", "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono",
                        "-shortest", "-pix_fmt", "yuv420p", n], check=True)
config.save_settings({"out_dir": OUTBASE})
proj = project.open_project(SRC)
out = config.out_dir_for(safe_name(proj["name"])); out.mkdir(parents=True, exist_ok=True)
tiny = "/tmp/tiny_out.mp4"
if not os.path.exists(tiny):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=black:s=64x112:d=1", "-pix_fmt", "yuv420p", tiny], check=True)
titles = ["Kahvalti", "Simit", "Cay", "Final"]
proj["clips"] = []; proj.pop("hidden_outs", None)
for i, t in enumerate(titles, 1):
    c = {"id": i, "start": i, "end": i + 5, "title": t, "reason": "", "score": 7, "include": True, "text_override": None, "versions": []}
    for ver in (1, 2):
        name = f"{i:02d} - {t}" + (f" v{ver}" if ver > 1 else "") + ".mp4"
        shutil.copy(tiny, out / name); c["versions"].append({"file": name, "ver": ver, "note": "x"})
    proj["clips"].append(c)
proj["next_id"] = 5
project.save(proj)
(out / "baska program.mp4").write_bytes(open(tiny, "rb").read())
FAIL = []
def check(n, c, x=""):
    print(("PASS " if c else "FAIL ") + n, "" if c else x)
    if not c: FAIL.append(n)
def files(): return sorted(os.listdir(out))
ALL9 = files(); check("setup: 8 clip files + 1 stray", len(ALL9) == 9, ALL9)

# ---- unit: remove_outputs never touches disk, hides the names
r = S_.remove_outputs(proj, {2})
check("remove_outputs reports 2 versions removed", r == {"removed": 2}, r)
check("files of clip 2 are STILL on disk", files() == ALL9, files())
check("clip 2 has no versions, hidden list has its 2 files", next(c for c in proj["clips"] if c["id"] == 2)["versions"] == [] and sorted(proj["hidden_outs"]) == ["02 - Simit v2.mp4", "02 - Simit.mp4"], proj.get("hidden_outs"))
names = [o["name"] for o in S_._outputs(proj)]
check("hidden files do not come back as 'other videos'", not any(n.startswith("02 -") for n in names) and "baska program.mp4" in names, names)

# ---- unit: re-render never overwrites a file still on disk
class J:  
    cancelled = staticmethod(lambda: False)
made = []
orig = render.render_clip
def fake_render(proj_, c_, eff, words, path, prog, cancelled): pathlib.Path(path).write_bytes(b"NEW"); made.append(pathlib.Path(path).name)
render.render_clip = fake_render
try:
    c2 = next(c for c in proj["clips"] if c["id"] == 2)
    name, ver = S_._render_version(J, proj, c2, config.load_settings(), out, "x", lambda *a: None)
finally:
    render.render_clip = orig
check("re-render skips names that still exist on disk (v3)", name == "02 - Simit v3.mp4" and ver == 3, (name, ver))
check("old kept files not overwritten", (out / "02 - Simit.mp4").read_bytes() != b"NEW" and (out / "02 - Simit v2.mp4").read_bytes() != b"NEW")
os.remove(out / name); c2["versions"] = []; project.save(proj)
S_.remove_outputs(proj, {2}); proj["hidden_outs"] = sorted(set(proj["hidden_outs"]))

# ---- server + UI
srv = subprocess.Popen([sys.executable, "-m", "app.server"], cwd="/home/claude/KlipAtolyesi",
                       env=dict(os.environ, KLIP_NO_BROWSER="1", PYTHONUTF8="1"), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
for _ in range(60):
    try: socket.create_connection(("127.0.0.1", 8765), timeout=0.5).close(); break
    except OSError: time.sleep(0.5)
def post(path, body):
    r = urllib.request.Request("http://127.0.0.1:8765" + path, json.dumps(body).encode(), {"Content-Type": "application/json", "X-Klip": "1"})
    try: return 200, json.load(urllib.request.urlopen(r))
    except urllib.error.HTTPError as e: return e.code, json.loads(e.read() or b"{}")
from playwright.sync_api import sync_playwright
try:
    c, r = post("/api/open", {"path": SRC}); check("opens project", c == 200 and len(r["project"]["clips"]) == 4, (c, str(r)[:150]))
    check("same video re-opened: nothing cleared", r.get("cleared") == 0, r.get("cleared"))
    c, r = post("/api/removeouts", {"clip_ids": []}); check("empty selection refused", c == 400, (c, r))
    c, r = post("/api/removeouts", {"clip_ids": ["x", None]}); check("garbage ids refused", c == 400, (c, r))
    check("bad calls touched nothing", files() == ALL9, files())
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
        pg = b.new_page(viewport={"width": 1100, "height": 1000}); errs = []; dialogs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.goto("http://127.0.0.1:8765/"); pg.wait_for_selector("#path")
        pg.evaluate("[...document.querySelectorAll('details')].forEach(d=>d.open=true)"); time.sleep(1.0)
        cards = pg.locator(".ocard[data-cid]:not([data-cid=''])")
        check("3 clips with videos + 1 stray listed (clip 2 is already off the list)", cards.count() == 3 and pg.locator(".ocard").count() == 4, (cards.count(), pg.locator(".ocard").count()))
        check("button says it removes from the tool", "araçtan" in pg.inner_text("#rvdel").lower(), pg.inner_text("#rvdel"))
        pg.locator(".rvsel").nth(0).check(); pg.locator(".rvsel").nth(1).check()
        def decline(d): dialogs.append(d.message); d.dismiss()
        pg.once("dialog", decline); pg.click("#rvdel"); time.sleep(0.6)
        check("confirm text says files are NOT deleted", dialogs and "SİLİNMEZ" in dialogs[0] and "geri alınamaz" not in dialogs[0].lower(), dialogs)
        check("declined: still 3 cards", pg.locator(".ocard[data-cid]:not([data-cid=''])").count() == 3)
        def accept(d): dialogs.append(d.message); d.accept()
        pg.once("dialog", accept); pg.click("#rvdel"); time.sleep(1.5)
        check("ACCEPTED: files on disk all still there", files() == ALL9, files())
        check("UI list down to 1 clip + stray", pg.locator(".ocard[data-cid]:not([data-cid=''])").count() == 1, pg.locator(".ocard").count())
        check("toast says files stay in the folder", "klasöründe duruyor" in pg.inner_text("#msg"), pg.inner_text("#msg"))
        # ---- open another video through the UI: previous clips are cleared from the tool
        pg.fill("#path", SRC2); pg.click("#openbtn"); pg.wait_for_function("document.getElementById('msg').innerText.includes('temizlendi')", timeout=90000); pg.wait_for_timeout(1500)
        check("opening another video: toast tells previous clips were cleared (files stay)", "temizlendi" in pg.inner_text("#msg") and "duruyor" in pg.inner_text("#msg"), pg.inner_text("#msg"))
        check("files still all on disk after clearing", files() == ALL9, files())
        saved = json.load(open(project.proj_dir(proj) / "project.json", encoding="utf-8"))
        check("old project: clips emptied, all file names hidden", saved["clips"] == [] and set(ALL9) <= set(saved.get("hidden_outs", [])), (len(saved["clips"]), saved.get("hidden_outs")))
        check("new project is empty and fresh", pg.locator(".ocard").count() == 0, pg.locator(".ocard").count())
        # re-open the first video: nothing comes back, nothing deleted
        pg.fill("#path", SRC); pg.click("#openbtn"); time.sleep(1.2)
        check("re-opened old video: clips stay cleared, no stray files re-listed", pg.locator(".ocard").count() == 0, pg.locator(".ocard").count())
        check("still nothing deleted", files() == ALL9, files())
        # ---- setting off: previous clips stay
        st = json.load(urllib.request.urlopen("http://127.0.0.1:8765/api/state"))
        check("setting exists and defaults to on", st["settings"].get("auto_clear_old") is True, st["settings"].get("auto_clear_old"))
        check("checkbox in settings UI", pg.locator('input[data-k="auto_clear_old"]').count() == 1)
        post("/api/settings", {**st["settings"], "auto_clear_old": False})
        # give SRC2 a clip so we can see it survive
        c, r = post("/api/open", {"path": SRC2}); p2 = project.open_project(SRC2)
        p2["clips"] = [{"id": 1, "start": 0, "end": 1, "title": "Kalsin", "reason": "", "score": 5, "include": True, "text_override": None, "versions": []}]; p2["next_id"] = 2; project.save(p2)
        c, r = post("/api/open", {"path": SRC3}); check("setting off: nothing cleared", r.get("cleared") == 0, r.get("cleared"))
        saved2 = json.load(open(project.proj_dir(p2) / "project.json", encoding="utf-8"))
        check("setting off: previous video keeps its clips", len(saved2["clips"]) == 1, saved2["clips"])
        post("/api/settings", {**st["settings"], "auto_clear_old": True})
        pg.screenshot(path="/tmp/remove_outs.png")
        check("no JS errors", not errs, errs)
        b.close()
finally:
    srv.terminate()
print("ALL PASS" if not FAIL else f"FAILS: {FAIL}")
sys.exit(1 if FAIL else 0)
