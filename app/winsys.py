"""Windows-only helpers: desktop icon, weekly task, staying awake, launching without a console window.
Everything is a no-op (or a clear message) on other systems."""
import os
import subprocess
import sys
from pathlib import Path

from . import config

NO_WINDOW = 0x08000000
TASK = "KlipAtolyesi-Otomatik"
ICON = Path(__file__).resolve().parent / "web" / "klip.ico"
LINK_NAME = "Klip Atolyesi"                      # plain letters: WScript.Shell is unreliable with Turkish ones


def is_windows():
    return os.name == "nt"


def pythonw():
    p = Path(sys.executable)
    w = p.with_name("pythonw.exe")
    return str(w if w.exists() else p)


def quiet_console():
    """Started from the desktop icon (pythonw): there is no console. Send prints to a log file and keep
    ffmpeg/pip/powershell children from flashing black windows."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    try:
        config.DATA.mkdir(parents=True, exist_ok=True)
        p = config.DATA / "arac.log"
        mode = "w" if p.exists() and p.stat().st_size > 1_000_000 else "a"
        f = open(p, mode, encoding="utf-8", buffering=1)
    except OSError:
        f = open(os.devnull, "w")
    sys.stdout = sys.stderr = f
    if is_windows() and not getattr(subprocess.Popen, "_klip_quiet", False):
        init = subprocess.Popen.__init__

        def quiet_init(self, *a, **k):
            k["creationflags"] = k.get("creationflags", 0) | NO_WINDOW
            init(self, *a, **k)

        subprocess.Popen.__init__ = quiet_init
        subprocess.Popen._klip_quiet = True


def powershell(script, env=None, timeout=60):
    r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
                        "$ErrorActionPreference='Stop'; " + script],
                       env=dict(os.environ, **(env or {})), capture_output=True, timeout=timeout,
                       creationflags=NO_WINDOW if is_windows() else 0)
    if r.returncode != 0:
        msg = (r.stderr or r.stdout or b"").decode("utf-8", "replace").strip().splitlines()
        raise RuntimeError("Windows işlemi yapılamadı: " + " ".join(msg[:3])[:300])
    return (r.stdout or b"").decode("utf-8", "replace").strip()


# ------------------------------------------------------------------ desktop icon
SHORTCUT_PS = ("$w=New-Object -ComObject WScript.Shell; "
               "$p=Join-Path ([Environment]::GetFolderPath('Desktop')) ($env:KLIP_NAME + '.lnk'); "
               "$l=$w.CreateShortcut($p); $l.TargetPath=$env:KLIP_PY; $l.Arguments='-X utf8 -m app.server'; "
               "$l.WorkingDirectory=$env:KLIP_DIR; $l.IconLocation=$env:KLIP_ICO; $l.Description='Klip Atolyesi'; $l.Save()")


def make_shortcut(force=False):
    """A double-click icon on the desktop. Made once on its own (marker file); `force` makes it again."""
    if not is_windows():
        if force:
            raise RuntimeError("Masaüstü ikonu yalnızca Windows'ta yapılır.")
        return False
    marker = config.DATA / "kisayol.txt"
    if marker.exists() and not force:
        return False
    powershell(SHORTCUT_PS, {"KLIP_NAME": LINK_NAME, "KLIP_PY": pythonw(), "KLIP_DIR": str(config.ROOT),
                             "KLIP_ICO": str(ICON)})
    config.DATA.mkdir(parents=True, exist_ok=True)
    marker.write_text("ok", encoding="utf-8")
    return True


# ------------------------------------------------------------------ scheduled task
TASK_PS = ("$a=New-ScheduledTaskAction -Execute $env:KLIP_PY -Argument '-X utf8 -m app.auto' -WorkingDirectory $env:KLIP_DIR; "
           "$t=New-ScheduledTaskTrigger -Daily -At $env:KLIP_TIME; "
           "$s=New-ScheduledTaskSettingsSet -StartWhenAvailable -WakeToRun -AllowStartIfOnBatteries "
           "-DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 20) -MultipleInstances IgnoreNew; "
           "Register-ScheduledTask -TaskName $env:KLIP_TASK -Action $a -Trigger $t -Settings $s -Force | Out-Null")


def register_task(time_text):
    """Wakes every day at `time_text`; app.auto itself decides whether there is work (the weekly set starts on Sunday,
    and continues the next days only if it could not be finished)."""
    if not is_windows():
        raise RuntimeError("Otomatik zamanlama yalnızca Windows'ta kurulur.")
    powershell(TASK_PS, {"KLIP_PY": pythonw(), "KLIP_DIR": str(config.ROOT), "KLIP_TIME": time_text, "KLIP_TASK": TASK})


def unregister_task():
    if not is_windows():
        raise RuntimeError("Otomatik zamanlama yalnızca Windows'ta kurulur.")
    powershell("if (Get-ScheduledTask -TaskName $env:KLIP_TASK -ErrorAction SilentlyContinue) "
               "{ Unregister-ScheduledTask -TaskName $env:KLIP_TASK -Confirm:$false }", {"KLIP_TASK": TASK})


def keep_awake(on):
    """A weekly set takes hours: do not let the computer fall asleep in the middle of it."""
    if not is_windows():
        return
    try:
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | (0x00000001 if on else 0))
    except Exception:
        pass
