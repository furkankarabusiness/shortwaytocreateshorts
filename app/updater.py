"""Self-update from the project's public GitHub repository (no git needed)."""
import io
import os
import re
import subprocess
import sys
import threading
import urllib.request
import zipfile
from pathlib import Path

from . import __version__, config, media
from .common import Cancelled

UA = {"User-Agent": "KlipAtolyesi-updater"}
# files/folders that are never touched by an update (user data, environment)
PROTECTED_TOP = {"veri", "Klipler", ".venv", "ayarlar.json", ".git", ".github"}
NEVER_OVERWRITE = {"baslat.bat"}          # may be running right now; cmd reads .bat files while they run
ALLOWED_TOP_FILES = {"requirements.txt", "OKU-BENI.txt", "kur.bat", "guncelle.bat", "baslat.bat"}

_CACHE = {"info": None}
_LOCK = threading.Lock()


def repo():
    return os.environ.get("KLIP_UPDATE_REPO") or getattr(config, "UPDATE_REPO", "")


def version_url():
    return (os.environ.get("KLIP_UPDATE_VERSION_URL")
            or f"https://raw.githubusercontent.com/{repo()}/main/app/__init__.py")


def zip_url():
    return (os.environ.get("KLIP_UPDATE_ZIP_URL")
            or f"https://codeload.github.com/{repo()}/zip/refs/heads/main")


def enabled():
    return bool(repo()) or bool(os.environ.get("KLIP_UPDATE_VERSION_URL"))


def _vt(v):
    return tuple(int(x) for x in re.findall(r"\d+", v or "0")[:4]) or (0,)


def _get(url, timeout=20):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def check(force=False):
    """-> {enabled, current, latest, available, error}. Never raises."""
    with _LOCK:
        if _CACHE["info"] and not force:
            return _CACHE["info"]
    info = {"enabled": enabled(), "current": __version__, "latest": None, "available": False, "error": None}
    if info["enabled"]:
        try:
            txt = _get(version_url(), timeout=8).decode("utf-8", "replace")
            m = re.search(r'__version__\s*=\s*["\']([^"\']+)["\']', txt)
            if not m:
                raise ValueError("sürüm bilgisi okunamadı")
            info["latest"] = m.group(1)
            info["available"] = _vt(m.group(1)) > _vt(__version__)
        except Exception as e:
            info["error"] = "Sürüm denetlenemedi (internet yok olabilir)."
            print("[guncelleme] denetim hatasi:", e)
    with _LOCK:
        _CACHE["info"] = info
    return info


def check_async():
    threading.Thread(target=check, kwargs={"force": True}, daemon=True).start()


def _safe_rel(name):
    """zip entry (without the top folder) -> relative Path, or None when it must be skipped."""
    parts = [p for p in name.replace("\\", "/").split("/") if p]
    if not parts or any(p in ("..", ".") or ":" in p for p in parts):
        return None
    top = parts[0]
    if top in PROTECTED_TOP or top.startswith("."):
        return None
    if len(parts) == 1:
        return Path(top) if top in ALLOWED_TOP_FILES else None
    if top != "app" or "__pycache__" in parts:
        return None
    return Path(*parts)


def apply(progress, cancel):
    """Download the repo zip and copy new files over this folder. -> result dict."""
    if not enabled():
        raise RuntimeError("Güncelleme adresi ayarlanmamış.")
    root = config.ROOT
    progress("Yeni sürüm indiriliyor...", 0.1)
    try:
        data = _get(zip_url(), timeout=60)
    except Exception as e:
        raise RuntimeError(f"Yeni sürüm indirilemedi ({e.__class__.__name__}). İnternetini kontrol edip tekrar dene.")
    if cancel():
        raise Cancelled()
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise RuntimeError("İndirilen dosya geçerli bir güncelleme paketi değil.")
    names = [n for n in z.namelist() if not n.endswith("/")]
    prefix = names[0].split("/", 1)[0] + "/" if names and "/" in names[0] else ""
    if not any(n[len(prefix):] == "app/__init__.py" for n in names):
        raise RuntimeError("Güncelleme paketinde program dosyaları bulunamadı.")

    req_old = (root / "requirements.txt").read_bytes() if (root / "requirements.txt").exists() else b""
    changed, req_new = 0, req_old
    progress("Dosyalar yazılıyor...", 0.5)
    for n in names:
        rel = _safe_rel(n[len(prefix):] if n.startswith(prefix) else n)
        if rel is None or (len(rel.parts) == 1 and rel.name in NEVER_OVERWRITE and (root / rel).exists()):
            continue
        new = z.read(n)
        dst = root / rel
        if rel.name == "requirements.txt" and len(rel.parts) == 1:
            req_new = new
        if dst.is_file() and dst.read_bytes() == new:
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_name(dst.name + ".yeni")
        tmp.write_bytes(new)
        os.replace(tmp, dst)
        changed += 1

    pip_note = None
    if req_new != req_old:
        progress("Gerekli paketler güncelleniyor (birkaç dakika sürebilir)...", 0.7)
        r = media.run([sys.executable, "-m", "pip", "install", "-r", str(root / "requirements.txt")],
                      stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if r.returncode != 0:
            tail = (r.stdout or b"").decode("utf-8", "replace").strip().splitlines()[-3:]
            raise RuntimeError("Dosyalar güncellendi ama paketler kurulamadı: " + " | ".join(tail)[:300]
                               + "  — kur.bat dosyasına çift tıklayıp tekrar dene.")
        pip_note = "Yeni paketler kuruldu."
    with _LOCK:
        _CACHE["info"] = None
    return {"changed": changed, "note": pip_note, "restart": changed > 0}


def restart_process(delay=1.2):
    """Start a fresh copy of the server (it waits for the port to free up) and exit this one."""
    env = dict(os.environ, KLIP_WAIT=str(delay), KLIP_NO_BROWSER="1", PYTHONUTF8="1")
    subprocess.Popen([sys.executable, "-m", "app.server"], cwd=str(config.ROOT), env=env)
    threading.Timer(0.6, lambda: os._exit(0)).start()
