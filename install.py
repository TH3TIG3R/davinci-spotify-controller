# -*- coding: utf-8 -*-
"""Installs Resolve Spotify Controller for the current Windows user.

  python install.py              install / update
  python install.py --uninstall  remove everything it installed
"""
import os
import shutil
import subprocess
import sys

APP_ID = "ResolveSpotifyController"
MENU_NAME = "Spotify Music Controller"
HERE = os.path.dirname(os.path.abspath(__file__))
APPDATA = os.environ["APPDATA"]
DEST = os.path.join(APPDATA, APP_ID)
APP = os.path.join(DEST, "spotify_controller.pyw")
RESOLVE_SCRIPTS = os.path.join(APPDATA, "Blackmagic Design", "DaVinci Resolve", "Support",
                               "Fusion", "Scripts", "Utility")
LAUNCHER = os.path.join(RESOLVE_SCRIPTS, MENU_NAME + ".py")

LAUNCHER_CODE = '''# Opens the Spotify Music Controller window (installed by install.bat).
import subprocess
PYTHONW = r"{pythonw}"
APP = r"{app}"
subprocess.Popen([PYTHONW, APP], close_fds=True,
                 creationflags=0x00000008 | 0x00000200)  # detached
'''


def pythonw():
    cand = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    return cand if os.path.isfile(cand) else sys.executable


def powershell(script):
    return subprocess.call(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                            "-Command", script])


def ps_quote(s):
    return "'" + s.replace("'", "''") + "'"


def desktop_shortcut(create):
    lnk = "[Environment]::GetFolderPath('Desktop') + '\\%s.lnk'" % MENU_NAME
    if create:
        powershell(
            "$s=(New-Object -ComObject WScript.Shell).CreateShortcut(%s);"
            "$s.TargetPath=%s;$s.Arguments=%s;$s.WorkingDirectory=%s;"
            "$s.Description='Spotify controller for DaVinci Resolve';$s.Save()"
            % (lnk, ps_quote(pythonw()), ps_quote('"%s"' % APP), ps_quote(DEST)))
    else:
        powershell("$p=%s; if (Test-Path $p) { Remove-Item $p }" % lnk)


def install():
    if sys.version_info < (3, 8):
        print("Python 3.8 or newer is needed (found %s)." % sys.version.split()[0])
        return 1
    print("[1/4] Installing Python packages: pycaw, comtypes, psutil ...")
    rc = subprocess.call([sys.executable, "-m", "pip", "install", "--upgrade",
                          "--disable-pip-version-check", "pycaw", "comtypes", "psutil"])
    if rc != 0:
        print("  ! pip failed. Play/pause still works; volume control and audio detection need pycaw.")

    print("[2/4] Copying the app to", DEST)
    os.makedirs(DEST, exist_ok=True)
    shutil.copy2(os.path.join(HERE, "spotify_controller.pyw"), APP)

    print("[3/4] Adding it to DaVinci Resolve: Workspace > Scripts >", MENU_NAME)
    os.makedirs(RESOLVE_SCRIPTS, exist_ok=True)
    with open(LAUNCHER, "w", encoding="utf-8") as f:
        f.write(LAUNCHER_CODE.format(pythonw=pythonw(), app=APP))

    print("[4/4] Creating a desktop shortcut")
    desktop_shortcut(True)

    print("\nDone. Starting the controller ...")
    subprocess.Popen([pythonw(), APP], close_fds=True, creationflags=0x00000008 | 0x00000200)
    return 0


def uninstall():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Run", 0,
                            winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, APP_ID)
    except Exception:
        pass
    for path in (LAUNCHER,):
        if os.path.exists(path):
            os.remove(path)
    desktop_shortcut(False)
    shutil.rmtree(DEST, ignore_errors=True)
    print("Removed. (Close the controller window if it is still open.)")
    return 0


if __name__ == "__main__":
    sys.exit(uninstall() if "--uninstall" in sys.argv else install())
