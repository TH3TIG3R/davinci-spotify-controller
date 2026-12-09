# -*- coding: utf-8 -*-
"""
Resolve Spotify Controller  (Windows)
=====================================
A small always-on-top music controller for editing in DaVinci Resolve.

* Controls the Spotify desktop app: play/pause, next/previous, app volume, mute.
* Automatically pauses (or lowers) Spotify while the Resolve timeline is playing,
  and resumes when playback stops.
* Global hotkeys (Ctrl+Alt+...) work while Resolve has focus.

Playback detection (combined in "Auto" mode):
  1. Resolve scripting API  - DaVinci Resolve Studio, with
     Preferences > System > General > "External scripting using" = Local.
  2. Resolve audio output   - any edition. Watches the Windows audio meter of
     Resolve.exe, so it reacts as soon as the timeline makes sound.

Requires: Python 3.8+ (64-bit). Optional but recommended: pip install pycaw comtypes
(volume control + audio detection). Without them, play/pause/next still work.
"""

import ctypes
import ctypes.wintypes as wt
import importlib.machinery
import importlib.util
import json
import os
import queue
import re
import sys
import threading
import time
import traceback

import tkinter as tk
from tkinter import ttk

try:
    import comtypes
    from pycaw.pycaw import AudioUtilities, IAudioMeterInformation
    HAVE_PYCAW = True
except Exception:  # pragma: no cover - depends on the user's machine
    HAVE_PYCAW = False

APP_NAME = "Resolve Spotify Controller"
APP_ID = "ResolveSpotifyController"
DATA_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), APP_ID)
SETTINGS_PATH = os.path.join(DATA_DIR, "settings.json")
LOG_PATH = os.path.join(DATA_DIR, "log.txt")

DEFAULTS = {
    "auto_pause": True,        # react when the timeline plays
    "auto_resume": True,       # resume music when playback stops
    "action": "pause",         # "pause" or "duck"
    "duck_level": 15,          # % of your volume while ducked
    "resume_delay": 1.0,       # seconds of silence/stop before resuming
    "detection": "auto",       # "auto" | "api" | "audio"
    "audio_threshold": 0.005,  # Resolve output peak (0..1) that counts as playing
    "always_on_top": True,
    "hotkeys": True,
    "rtl_fix": False,          # visually reorder Hebrew titles if Tk shows them reversed
    "show_settings": False,
    "window_pos": None,
    "controller_volume": None, # Spotify volume (0..1) applied while the controller runs
}

_settings_lock = threading.Lock()


# --------------------------------------------------------------------------- utils
def log(msg):
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg.rstrip() + "\n")
    except Exception:
        pass


def load_settings():
    s = dict(DEFAULTS)
    try:
        with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            s.update({k: v for k, v in data.items() if k in DEFAULTS})
    except FileNotFoundError:
        pass
    except Exception:
        log("settings load failed:\n" + traceback.format_exc())
    return s


def save_settings(s):
    with _settings_lock:
        try:
            os.makedirs(DATA_DIR, exist_ok=True)
            tmp = SETTINGS_PATH + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(s, f, indent=2, ensure_ascii=False)
            os.replace(tmp, SETTINGS_PATH)
        except Exception:
            log("settings save failed:\n" + traceback.format_exc())


def clamp01(x):
    return max(0.0, min(1.0, float(x)))


HEBREW = re.compile(r"[\u0590-\u05FF]")
LTR_RUN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9 .,'&:+\-]*[A-Za-z0-9])?")
MIRROR = str.maketrans("()[]{}<>", ")(][}{><")


def visual_rtl(text):
    """Cheap logical->visual reorder for Tk builds that draw Hebrew backwards."""
    if not HEBREW.search(text):
        return text
    r = text[::-1].translate(MIRROR)
    return LTR_RUN.sub(lambda m: m.group(0)[::-1], r)


def clip(text, n):
    return text if len(text) <= n else text[: n - 1] + "\u2026"


def parse_spotify_title(title):
    """Spotify's main window title is 'Artist - Song' while playing and
    'Spotify', 'Spotify Free' or 'Spotify Premium' while paused."""
    t = (title or "").strip()
    low = t.lower()
    if not t or low in ("spotify", "spotify free", "spotify premium") or (
        low.startswith("spotify ") and " - " not in t
    ):
        return False, "", ""
    if " - " in t:
        artist, song = t.split(" - ", 1)
        return True, song.strip(), artist.strip()
    return True, t, ""  # e.g. "Advertisement"


# --------------------------------------------------------------------------- win32
IS_WIN = sys.platform == "win32"
if IS_WIN:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    WM_APPCOMMAND = 0x0319
    WM_HOTKEY = 0x0312
    WM_QUIT = 0x0012
    APPCMD = {"playpause": 14, "next": 11, "prev": 12}

    EnumWindowsProc = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    user32.EnumWindows.argtypes = [EnumWindowsProc, wt.LPARAM]
    user32.EnumWindows.restype = wt.BOOL
    user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
    user32.GetWindowThreadProcessId.restype = wt.DWORD
    user32.GetWindowTextLengthW.argtypes = [wt.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    user32.GetClassNameW.restype = ctypes.c_int
    user32.IsWindowVisible.argtypes = [wt.HWND]
    user32.IsWindowVisible.restype = wt.BOOL
    user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    user32.PostMessageW.restype = wt.BOOL
    user32.RegisterHotKey.argtypes = [wt.HWND, ctypes.c_int, wt.UINT, wt.UINT]
    user32.RegisterHotKey.restype = wt.BOOL
    user32.UnregisterHotKey.argtypes = [wt.HWND, ctypes.c_int]
    user32.UnregisterHotKey.restype = wt.BOOL
    user32.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
    user32.GetMessageW.restype = ctypes.c_int
    user32.PostThreadMessageW.argtypes = [wt.DWORD, wt.UINT, wt.WPARAM, wt.LPARAM]
    user32.PostThreadMessageW.restype = wt.BOOL
    user32.FindWindowW.argtypes = [wt.LPCWSTR, wt.LPCWSTR]
    user32.FindWindowW.restype = wt.HWND
    user32.SetForegroundWindow.argtypes = [wt.HWND]
    user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
    user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    user32.GetSystemMetrics.restype = ctypes.c_int

    kernel32.GetCurrentThreadId.restype = wt.DWORD
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.LPCWSTR]
    kernel32.CreateMutexW.restype = wt.HANDLE
    kernel32.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
    kernel32.CreateToolhelp32Snapshot.restype = wt.HANDLE
    kernel32.CloseHandle.argtypes = [wt.HANDLE]
    kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    kernel32.OpenProcess.restype = wt.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR,
                                                    ctypes.POINTER(wt.DWORD)]
    kernel32.QueryFullProcessImageNameW.restype = wt.BOOL

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wt.DWORD),
            ("cntUsage", wt.DWORD),
            ("th32ProcessID", wt.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wt.DWORD),
            ("cntThreads", wt.DWORD),
            ("th32ParentProcessID", wt.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wt.DWORD),
            ("szExeFile", ctypes.c_wchar * 260),
        ]

    kernel32.Process32FirstW.argtypes = [wt.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    kernel32.Process32FirstW.restype = wt.BOOL
    kernel32.Process32NextW.argtypes = [wt.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    kernel32.Process32NextW.restype = wt.BOOL

INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value


def list_processes():
    """{lowercase exe name: [pid, ...]} for all running processes."""
    out = {}
    snap = kernel32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    if not snap or snap == INVALID_HANDLE_VALUE:
        return out
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        ok = kernel32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            out.setdefault(entry.szExeFile.lower(), []).append(int(entry.th32ProcessID))
            ok = kernel32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snap)
    return out


def process_path(pid):
    h = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        size = wt.DWORD(1024)
        buf = ctypes.create_unicode_buffer(size.value)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return buf.value
    finally:
        kernel32.CloseHandle(h)
    return None


def find_main_window(pids):
    """(hwnd, title) of the Chromium-style top window that belongs to pids."""
    found = []

    def _cb(hwnd, _lparam):
        pid = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value in pids:
            n = user32.GetWindowTextLengthW(hwnd)
            if n > 0:
                cls = ctypes.create_unicode_buffer(256)
                user32.GetClassNameW(hwnd, cls, 256)
                if cls.value.startswith("Chrome_WidgetWin"):
                    buf = ctypes.create_unicode_buffer(n + 1)
                    user32.GetWindowTextW(hwnd, buf, n + 1)
                    found.append((hwnd, buf.value, bool(user32.IsWindowVisible(hwnd))))
        return True

    cb = EnumWindowsProc(_cb)
    user32.EnumWindows(cb, 0)
    if not found:
        return None, ""
    found.sort(key=lambda w: not w[2])  # visible windows first
    return found[0][0], found[0][1]


# --------------------------------------------------------------------------- spotify
class Spotify:
    """Talks to the Spotify desktop app through its main window."""

    def __init__(self):
        self.pids = set()
        self.hwnd = None
        self.playing = False
        self.song = ""
        self.artist = ""
        self._expect = None
        self._expect_until = 0.0

    def update(self, pids):
        self.pids = pids
        if not pids:
            self.hwnd, self.playing, self.song, self.artist = None, False, "", ""
            return
        self.hwnd, title = find_main_window(pids)
        playing, song, artist = parse_spotify_title(title)
        if song:
            self.song, self.artist = song, artist
        # The title updates a moment after a command; trust our command until then.
        if self._expect is not None and time.monotonic() < self._expect_until:
            if playing == self._expect:
                self._expect = None
            else:
                playing = self._expect
        self.playing = playing

    def command(self, name):
        if not self.hwnd:
            return False
        user32.PostMessageW(self.hwnd, WM_APPCOMMAND, 0, APPCMD[name] << 16)
        if name == "playpause":
            self.playing = not self.playing
            self._expect = self.playing
            self._expect_until = time.monotonic() + 1.2
        return True


# --------------------------------------------------------------------------- audio
class AudioSessions:
    """Per-app volume for Spotify and the output meter of Resolve (Windows mixer)."""

    def __init__(self):
        self.ok = HAVE_PYCAW
        self.spotify = []   # ISimpleAudioVolume
        self.spotify_pids = set()
        self.resolve = []   # IAudioMeterInformation

    def rescan(self, sp_pids, rs_pids):
        if not self.ok:
            return
        sp, rs, sp_pids = [], [], set()
        try:
            sessions = AudioUtilities.GetAllSessions()
        except Exception:
            log("GetAllSessions failed:\n" + traceback.format_exc())
            return
        for s in sessions:
            try:
                pid = getattr(s, "ProcessId", None)
                if pid is None:
                    pid = s._ctl.GetProcessId()
                if pid in sp_pids:
                    v = s.SimpleAudioVolume
                    if v is not None:
                        sp.append(v)
                        sp_pids.add(pid)
                elif pid in rs_pids:
                    rs.append(s._ctl.QueryInterface(IAudioMeterInformation))
            except Exception:
                continue
        self.spotify, self.resolve, self.spotify_pids = sp, rs, sp_pids

    def has_spotify(self):
        return bool(self.spotify)

    def get_volume(self):
        for v in self.spotify:
            try:
                return float(v.GetMasterVolume()), bool(v.GetMute())
            except Exception:
                continue
        return None, False

    def set_volume(self, x):
        for v in self.spotify:
            try:
                v.SetMasterVolume(clamp01(x), None)
            except Exception:
                pass

    def set_mute(self, m):
        for v in self.spotify:
            try:
                v.SetMute(1 if m else 0, None)
            except Exception:
                pass

    def resolve_peak(self):
        peak = 0.0
        for m in self.resolve:
            try:
                peak = max(peak, float(m.GetPeakValue()))
            except Exception:
                pass
        return peak


def reset_spotify_volume(audio=None):
    """Give Spotify back to Windows at 100% and unmuted."""
    if not HAVE_PYCAW:
        return
    try:
        if audio is None:
            comtypes.CoInitialize()
            audio = AudioSessions()
            audio.rescan(set(list_processes().get("spotify.exe", [])), set())
        audio.set_volume(1.0)
        audio.set_mute(False)
    except Exception:
        log("volume reset failed:\n" + traceback.format_exc())


def guard_main():
    """Child process: waits until the controller exits for any reason (closed,
    crashed, killed) and then puts Spotify's volume back to 100%."""
    try:
        sys.stdin.read()
    except Exception:
        pass
    reset_spotify_volume()


def start_volume_guard():
    import subprocess
    try:
        return subprocess.Popen([console_python(), os.path.abspath(__file__), "--volume-guard"],
                                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, creationflags=0x08000000)
    except Exception:
        log("could not start volume guard:\n" + traceback.format_exc())
        return None


# --------------------------------------------------------------------------- resolve api
def load_fusionscript(resolve_exe):
    candidates = [os.environ.get("RESOLVE_SCRIPT_LIB")]
    if resolve_exe:
        candidates.append(os.path.join(os.path.dirname(resolve_exe), "fusionscript.dll"))
    candidates.append(r"C:\Program Files\Blackmagic Design\DaVinci Resolve\fusionscript.dll")
    for path in candidates:
        if not path or not os.path.isfile(path):
            continue
        try:
            try:
                os.add_dll_directory(os.path.dirname(path))
            except Exception:
                pass
            loader = importlib.machinery.ExtensionFileLoader("fusionscript", path)
            spec = importlib.util.spec_from_loader("fusionscript", loader)
            module = importlib.util.module_from_spec(spec)
            loader.exec_module(module)
            return module
        except Exception:
            log("fusionscript load failed (%s):\n%s" % (path, traceback.format_exc()))
    return None


def watcher_main(resolve_exe):
    """Child process: talks to Resolve's scripting API and reports on stdout.
    Runs in its own process so a crash inside fusionscript.dll can't take the
    controller window down with it."""
    import faulthandler
    faulthandler.enable()  # native crash details go to stderr -> log.txt
    out = sys.stdout

    def emit(line):
        try:
            out.write(line + "\n")
            out.flush()
        except Exception:
            os._exit(0)

    def parent_watch():  # parent closes our stdin when it exits
        try:
            sys.stdin.read()
        finally:
            os._exit(0)

    threading.Thread(target=parent_watch, daemon=True).start()

    module = load_fusionscript(resolve_exe or None)
    if module is None:
        emit("S nolib")
        time.sleep(3600)
        return
    resolve, timeline, tl_time = None, None, 0.0
    last_tc, changes, last_change, playing, status = None, 0, 0.0, None, None

    def set_status(st):
        nonlocal status
        if st != status:
            status = st
            emit("S " + st)

    while True:
        now = time.monotonic()
        if resolve is None:
            set_status("connecting")
            try:
                resolve = module.scriptapp("Resolve")
            except Exception:
                resolve = None
            if not resolve:
                resolve = None
                set_status("unavailable")
                time.sleep(10)
                continue
            timeline, tl_time, last_tc, changes = None, 0.0, None, 0
            set_status("connected")
        try:
            if timeline is None or now - tl_time > 2.0:
                pm = resolve.GetProjectManager()
                if pm is None:
                    raise RuntimeError("no project manager")
                project = pm.GetCurrentProject()
                timeline = project.GetCurrentTimeline() if project else None
                tl_time = now
            tc = timeline.GetCurrentTimecode() if timeline else None
        except Exception:
            sys.stderr.write("Resolve API poll failed:\n" + traceback.format_exc())
            resolve, timeline = None, None
            set_status("unavailable")
            time.sleep(10)
            continue
        if tc != last_tc:
            if last_tc is not None and tc:
                changes += 1
                last_change = now
            last_tc = tc
        elif now - last_change > 0.4:
            changes = 0
        # A few consecutive moves = playback (a single click/jump is ignored).
        now_playing = changes >= 3
        if now_playing != playing:
            playing = now_playing
            emit("P 1" if playing else "P 0")
        time.sleep(0.1)


def console_python():
    exe = sys.executable
    if os.path.basename(exe).lower() == "pythonw.exe":
        cand = os.path.join(os.path.dirname(exe), "python.exe")
        if os.path.isfile(cand):
            return cand
    return exe


class ResolveWatcher(threading.Thread):
    """Runs watcher_main() in a child process and relays what it reports.
    If the child crashes it is restarted; after repeated crashes the API is
    given up for this session and detection falls back to Resolve's audio."""

    MAX_CRASHES = 3

    def __init__(self, stop_event):
        super().__init__(daemon=True, name="ResolveWatcher")
        self.stop_event = stop_event
        self.enabled = True
        self.resolve_running = False
        self.resolve_exe = None
        self.status = "waiting"   # waiting|connecting|connected|unavailable|nolib|crashed|off
        self.playing = False
        self.proc = None

    def _spawn(self):
        import subprocess
        errlog = open(LOG_PATH, "a", encoding="utf-8")
        try:
            return subprocess.Popen(
                [console_python(), os.path.abspath(__file__), "--resolve-watcher",
                 self.resolve_exe or ""],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errlog,
                creationflags=0x08000000,  # CREATE_NO_WINDOW
                text=True, encoding="utf-8", bufsize=1)
        finally:
            errlog.close()

    def _read(self, proc):
        try:
            for line in proc.stdout:
                kind, _, val = line.strip().partition(" ")
                if proc is not self.proc:
                    break
                if kind == "S":
                    self.status = val
                    if val != "connected":
                        self.playing = False
                    else:
                        log("Connected to Resolve scripting API")
                elif kind == "P":
                    self.playing = val == "1"
        except Exception:
            pass

    def _kill(self):
        proc, self.proc = self.proc, None
        if proc:
            try:
                proc.kill()
            except Exception:
                pass
        self.playing = False

    def run(self):
        crashes, next_start, started_at = 0, 0.0, 0.0
        try:
            while not self.stop_event.is_set():
                now = time.monotonic()
                if not self.enabled or not self.resolve_running:
                    self._kill()
                    self.status = "off" if not self.enabled else "waiting"
                    self.stop_event.wait(0.5)
                    continue
                if self.proc is None:
                    if crashes >= self.MAX_CRASHES:
                        self.status = "crashed"
                    elif now >= next_start:
                        self.status = "connecting"
                        try:
                            self.proc = self._spawn()
                            started_at = now
                            threading.Thread(target=self._read, args=(self.proc,),
                                             daemon=True).start()
                        except Exception:
                            log("could not start Resolve watcher:\n" + traceback.format_exc())
                            crashes += 1
                            next_start = now + 10
                    self.stop_event.wait(0.5)
                    continue
                code = self.proc.poll()
                if code is not None:
                    self.proc = None
                    self.playing = False
                    if now - started_at > 300:
                        crashes = 0
                    crashes += 1
                    log("Resolve watcher exited (code %s), crash %d/%d"
                        % (code, crashes, self.MAX_CRASHES))
                    self.status = "crashed" if crashes >= self.MAX_CRASHES else "unavailable"
                    next_start = now + 5
                self.stop_event.wait(0.3)
        finally:
            self._kill()


# --------------------------------------------------------------------------- hotkeys
MOD_ALT, MOD_CONTROL, MOD_NOREPEAT = 0x1, 0x2, 0x4000
HOTKEYS = [
    # (virtual key, no-repeat, action, label)
    (0x50, True, "playpause", "Ctrl+Alt+P       play / pause"),
    (0x27, True, "next", "Ctrl+Alt+Right   next track"),
    (0x25, True, "prev", "Ctrl+Alt+Left    previous track"),
    (0x26, False, "volup", "Ctrl+Alt+Up      volume up"),
    (0x28, False, "voldown", "Ctrl+Alt+Down    volume down"),
    (0x30, True, "mute", "Ctrl+Alt+0       mute"),
]


class HotkeyThread(threading.Thread):
    def __init__(self, callback):
        super().__init__(daemon=True, name="Hotkeys")
        self.callback = callback
        self.tid = None
        self.failed = []
        self.ready = threading.Event()

    def run(self):
        self.tid = kernel32.GetCurrentThreadId()
        registered = []
        for i, (vk, norepeat, _action, label) in enumerate(HOTKEYS, start=1):
            mods = MOD_CONTROL | MOD_ALT | (MOD_NOREPEAT if norepeat else 0)
            if user32.RegisterHotKey(None, i, mods, vk):
                registered.append(i)
            else:
                self.failed.append(label.split()[0])
        self.ready.set()
        msg = wt.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_HOTKEY:
                idx = int(msg.wParam) - 1
                if 0 <= idx < len(HOTKEYS):
                    try:
                        self.callback(HOTKEYS[idx][2])
                    except Exception:
                        log(traceback.format_exc())
        for i in registered:
            user32.UnregisterHotKey(None, i)

    def stop(self):
        self.ready.wait(1.0)
        if self.tid:
            user32.PostThreadMessageW(self.tid, WM_QUIT, 0, 0)


# --------------------------------------------------------------------------- engine
class Engine(threading.Thread):
    """Owns Spotify / audio / detection state. All COM work happens on this thread."""

    TICK = 0.1

    def __init__(self, settings):
        super().__init__(daemon=True, name="Engine")
        self.settings = settings
        self.cmds = queue.Queue()
        self.stop_event = threading.Event()
        self._state = {}
        self._lock = threading.Lock()

        self.spotify = Spotify()
        self.audio = AudioSessions()
        self.watcher = ResolveWatcher(self.stop_event)

        self.sp_pids, self.rs_pids, self.resolve_exe = set(), set(), None
        self.last_scan = -10.0
        self.tl_active = False
        self.last_raw = 0.0
        self.paused_by_us = False
        self.last_auto_cmd = 0.0
        self.ducked = False
        self.user_volume = None
        self.audio_above_since = None
        self.audio_last_above = 0.0
        self.peak = 0.0
        self.applied_pids = set()
        self.settings_dirty = False
        self.last_save = 0.0

    # -- public (any thread)
    def send(self, *cmd):
        self.cmds.put(cmd)

    def stop(self):
        self.stop_event.set()

    def state(self):
        with self._lock:
            return dict(self._state)

    # -- thread
    def run(self):
        if HAVE_PYCAW:
            try:
                comtypes.CoInitialize()
            except Exception:
                log("CoInitialize failed:\n" + traceback.format_exc())
                self.audio.ok = False
        self.watcher.start()
        while not self.stop_event.is_set():
            try:
                self.tick()
            except Exception:
                log("tick failed:\n" + traceback.format_exc())
                self.stop_event.wait(0.5)
            self.stop_event.wait(self.TICK)
        reset_spotify_volume(self.audio)
        if self.settings_dirty:
            save_settings(self.settings)

    def tick(self):
        now = time.monotonic()
        s = self.settings

        if now - self.last_scan > 2.0:
            self.last_scan = now
            procs = list_processes()
            self.sp_pids = set(procs.get("spotify.exe", []))
            self.rs_pids = set(procs.get("resolve.exe", []))
            if self.rs_pids and not self.resolve_exe:
                self.resolve_exe = process_path(next(iter(self.rs_pids)))
            elif not self.rs_pids:
                self.resolve_exe = None
            self.audio.rescan(self.sp_pids, self.rs_pids)
            new_pids = self.audio.spotify_pids - self.applied_pids
            self.applied_pids = set(self.audio.spotify_pids)
            vol = s.get("controller_volume")
            if new_pids and vol is not None:
                if self.ducked:
                    self.user_volume = vol
                    vol = vol * float(s.get("duck_level", 15)) / 100.0
                self.audio.set_volume(vol)
            if self.settings_dirty and now - self.last_save > 1.0:
                self.settings_dirty = False
                self.last_save = now
                save_settings(s)

        self.spotify.update(self.sp_pids)

        while True:
            try:
                cmd = self.cmds.get_nowait()
            except queue.Empty:
                break
            try:
                self.handle(cmd)
            except Exception:
                log("command %r failed:\n%s" % (cmd, traceback.format_exc()))

        # --- detection
        mode = s.get("detection", "auto")
        self.watcher.enabled = mode in ("auto", "api")
        self.watcher.resolve_running = bool(self.rs_pids)
        self.watcher.resolve_exe = self.resolve_exe
        api_playing = self.watcher.playing if self.watcher.status == "connected" else False

        audio_playing = False
        self.peak = 0.0
        if self.audio.ok and self.rs_pids and mode in ("auto", "audio"):
            self.peak = self.audio.resolve_peak()
            if self.peak > float(s.get("audio_threshold", 0.005)):
                if self.audio_above_since is None:
                    self.audio_above_since = now
                self.audio_last_above = now
            elif now - self.audio_last_above > 0.4:
                self.audio_above_since = None
            audio_playing = (self.audio_above_since is not None
                             and now - self.audio_above_since >= 0.2)
        else:
            self.audio_above_since = None

        self.automation(bool(api_playing or audio_playing), now)
        self.publish()

    def automation(self, raw, now):
        if raw:
            self.last_raw = now
            if not self.tl_active:
                self.tl_active = True
                self.on_timeline_start(now)
        elif self.tl_active and now - self.last_raw >= float(self.settings.get("resume_delay", 1.0)):
            self.tl_active = False
            self.on_timeline_stop()
        # If the user starts the music again by hand, it's theirs now.
        if self.paused_by_us and self.spotify.playing and now - self.last_auto_cmd > 2.0:
            self.paused_by_us = False

    def on_timeline_start(self, now):
        s = self.settings
        if not s.get("auto_pause", True) or not self.spotify.playing:
            return
        if s.get("action") == "duck":
            vol, _ = self.audio.get_volume()
            if vol is not None and not self.ducked:
                self.user_volume = vol
                self.ducked = True
                self.audio.set_volume(vol * float(s.get("duck_level", 15)) / 100.0)
        elif self.spotify.command("playpause"):
            self.paused_by_us = True
            self.last_auto_cmd = now

    def on_timeline_stop(self):
        if self.ducked:
            self.restore_duck()
        if self.paused_by_us:
            self.paused_by_us = False
            if self.settings.get("auto_resume", True) and not self.spotify.playing:
                self.spotify.command("playpause")

    def restore_duck(self):
        if self.user_volume is not None:
            self.audio.set_volume(self.user_volume)
        self.ducked = False
        self.user_volume = None

    def handle(self, cmd):
        name = cmd[0]
        if name == "playpause":
            if not self.sp_pids:
                os.startfile("spotify:")  # open Spotify
                return
            self.spotify.command("playpause")
            self.paused_by_us = False
        elif name in ("next", "prev"):
            self.spotify.command(name)
        elif name in ("volume", "volup", "voldown"):
            if name == "volume":
                target = clamp01(cmd[1])
            else:
                cur = self.user_volume if self.ducked else self.audio.get_volume()[0]
                if cur is None:
                    return
                target = clamp01(cur + (0.05 if name == "volup" else -0.05))
            self.settings["controller_volume"] = target
            self.settings_dirty = True
            if self.ducked:
                self.user_volume = target
                self.audio.set_volume(target * float(self.settings.get("duck_level", 15)) / 100.0)
            else:
                self.audio.set_volume(target)
            self.audio.set_mute(False)
        elif name == "mute":
            _, muted = self.audio.get_volume()
            self.audio.set_mute(not muted)
        elif name == "settings":
            if self.ducked and self.settings.get("action") != "duck":
                self.restore_duck()

    def publish(self):
        vol, muted = self.audio.get_volume()
        if self.ducked and self.user_volume is not None:
            vol = self.user_volume
        st = {
            "spotify_running": bool(self.sp_pids),
            "spotify_window": bool(self.spotify.hwnd),
            "playing": self.spotify.playing,
            "song": self.spotify.song,
            "artist": self.spotify.artist,
            "volume": vol,
            "muted": muted,
            "audio_ok": self.audio.ok,
            "resolve_running": bool(self.rs_pids),
            "resolve_audio_seen": bool(self.audio.resolve),
            "api_status": self.watcher.status,
            "timeline_active": self.tl_active,
            "paused_by_us": self.paused_by_us,
            "ducked": self.ducked,
            "peak": self.peak,
        }
        with self._lock:
            self._state = st


# --------------------------------------------------------------------------- autostart
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def pythonw_exe():
    exe = sys.executable
    if os.path.basename(exe).lower() == "python.exe":
        cand = os.path.join(os.path.dirname(exe), "pythonw.exe")
        if os.path.isfile(cand):
            return cand
    return exe


def get_autostart():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, APP_ID)
            return True
    except Exception:
        return False


def set_autostart(enable):
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            if enable:
                cmd = '"%s" "%s"' % (pythonw_exe(), os.path.abspath(__file__))
                winreg.SetValueEx(k, APP_ID, 0, winreg.REG_SZ, cmd)
            else:
                try:
                    winreg.DeleteValue(k, APP_ID)
                except FileNotFoundError:
                    pass
    except Exception:
        log("autostart failed:\n" + traceback.format_exc())


# --------------------------------------------------------------------------- UI
BG = "#1b1b20"
PANEL = "#26262e"
FG = "#ececef"
DIM = "#8c8c97"
ACCENT = "#1DB954"
AMBER = "#e0a526"
RED = "#e5484d"
UI_FONT = "Segoe UI"
SYM_FONT = "Segoe UI Symbol"

DETECTION_LABELS = {
    "auto": "Auto (API + audio)",
    "api": "Resolve scripting API only",
    "audio": "Resolve audio output only",
}


class App:
    def __init__(self, root, engine, settings):
        self.root, self.engine, self.s = root, engine, settings
        self.vol_hold_until = 0.0
        self.hotkeys = None

        root.title(APP_NAME)
        root.configure(bg=BG)
        root.resizable(False, False)
        root.attributes("-topmost", bool(settings["always_on_top"]))
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        self._style()
        self._build()
        self._place_window()
        self.set_hotkeys(bool(settings["hotkeys"]))
        self.refresh()

    # ---------------- look
    def _style(self):
        st = ttk.Style(self.root)
        st.theme_use("clam")
        st.configure(".", background=BG, foreground=FG, font=(UI_FONT, 9),
                     fieldbackground=PANEL, bordercolor=PANEL, lightcolor=PANEL, darkcolor=PANEL)
        for w in ("TCheckbutton", "TRadiobutton"):
            st.configure(w, background=BG, foreground=FG, indicatorbackground=PANEL,
                         indicatorforeground=FG, focuscolor=BG)
            st.map(w, background=[("active", BG)],
                   indicatorbackground=[("selected", ACCENT), ("!selected", PANEL)],
                   foreground=[("disabled", DIM)])
        st.configure("Vol.Horizontal.TScale", troughcolor=PANEL, background=ACCENT,
                     bordercolor=BG, lightcolor=ACCENT, darkcolor=ACCENT, gripcount=0)
        st.map("Vol.Horizontal.TScale", background=[("disabled", DIM)])
        st.configure("TCombobox", arrowcolor=FG, foreground=FG, background=PANEL)
        st.map("TCombobox", fieldbackground=[("readonly", PANEL)], foreground=[("readonly", FG)],
               selectbackground=[("readonly", PANEL)], selectforeground=[("readonly", FG)])
        st.configure("TSpinbox", arrowcolor=FG, foreground=FG, background=PANEL)
        st.configure("TSeparator", background=PANEL)
        self.root.option_add("*TCombobox*Listbox.background", PANEL)
        self.root.option_add("*TCombobox*Listbox.foreground", FG)
        self.root.option_add("*TCombobox*Listbox.selectBackground", ACCENT)

    def _btn(self, parent, text, cmd, size=14, fg=FG, font=SYM_FONT, width=3):
        return tk.Button(parent, text=text, command=cmd, font=(font, size), fg=fg, bg=BG,
                         activebackground=PANEL, activeforeground=ACCENT, bd=0, relief="flat",
                         highlightthickness=0, cursor="hand2", width=width)

    # ---------------- layout
    def _build(self):
        pad = {"padx": 12}
        top = tk.Frame(self.root, bg=BG)
        top.pack(fill="x", pady=(10, 0), **pad)
        tk.Label(top, text="\u266b", font=(SYM_FONT, 16), fg=ACCENT, bg=BG).pack(side="left", padx=(0, 8))
        txt = tk.Frame(top, bg=BG)
        txt.pack(side="left", fill="x", expand=True)
        self.song_lbl = tk.Label(txt, text="", font=(UI_FONT, 11, "bold"), fg=FG, bg=BG, anchor="w", width=30)
        self.song_lbl.pack(fill="x")
        self.artist_lbl = tk.Label(txt, text="", font=(UI_FONT, 9), fg=DIM, bg=BG, anchor="w")
        self.artist_lbl.pack(fill="x")

        ctl = tk.Frame(self.root, bg=BG)
        ctl.pack(fill="x", pady=(6, 0), **pad)
        self._btn(ctl, "\u23ee", lambda: self.engine.send("prev")).pack(side="left")
        self.play_btn = self._btn(ctl, "\u25b6", lambda: self.engine.send("playpause"), size=18, fg=ACCENT)
        self.play_btn.pack(side="left", padx=4)
        self._btn(ctl, "\u23ed", lambda: self.engine.send("next")).pack(side="left")
        self.mute_btn = self._btn(ctl, "MUTE", lambda: self.engine.send("mute"), size=8,
                                  font=UI_FONT, fg=DIM, width=6)
        self.mute_btn.pack(side="right")

        vol = tk.Frame(self.root, bg=BG)
        vol.pack(fill="x", pady=(4, 0), **pad)
        tk.Label(vol, text="Volume", fg=DIM, bg=BG, font=(UI_FONT, 9)).pack(side="left")
        self.vol_var = tk.DoubleVar(value=0)
        self.vol_scale = ttk.Scale(vol, from_=0, to=100, variable=self.vol_var,
                                   style="Vol.Horizontal.TScale", command=self.on_volume, length=190)
        self.vol_scale.pack(side="left", padx=8, fill="x", expand=True)
        self.vol_scale.bind("<MouseWheel>", self.on_wheel)
        self.vol_lbl = tk.Label(vol, text="--", fg=FG, bg=BG, width=4, font=(UI_FONT, 9))
        self.vol_lbl.pack(side="right")

        status = tk.Frame(self.root, bg=PANEL)
        status.pack(fill="x", pady=(10, 0), padx=12)
        self.resolve_lbl = tk.Label(status, text="", fg=DIM, bg=PANEL, anchor="w", font=(UI_FONT, 9))
        self.resolve_lbl.pack(fill="x", padx=8, pady=(6, 0))
        self.tl_lbl = tk.Label(status, text="", fg=DIM, bg=PANEL, anchor="w", font=(UI_FONT, 9))
        self.tl_lbl.pack(fill="x", padx=8, pady=(0, 6))

        bar = tk.Frame(self.root, bg=BG)
        bar.pack(fill="x", pady=(4, 6), **pad)
        self.auto_var = tk.BooleanVar(value=bool(self.s["auto_pause"]))
        ttk.Checkbutton(bar, text="Auto-pause on timeline play", variable=self.auto_var,
                        command=self.on_settings).pack(side="left")
        self.gear_btn = self._btn(bar, "\u2699", self.toggle_settings, size=11, fg=DIM, width=2)
        self.gear_btn.pack(side="right")

        # ---- settings panel
        self.panel = tk.Frame(self.root, bg=BG)
        p = self.panel
        ttk.Separator(p).pack(fill="x", padx=12, pady=(0, 6))

        self.resume_var = tk.BooleanVar(value=bool(self.s["auto_resume"]))
        ttk.Checkbutton(p, text="Resume music when playback stops", variable=self.resume_var,
                        command=self.on_settings).pack(anchor="w", **pad)

        row = tk.Frame(p, bg=BG)
        row.pack(fill="x", pady=(4, 0), **pad)
        tk.Label(row, text="While the timeline plays:", fg=DIM, bg=BG).pack(side="left")
        self.action_var = tk.StringVar(value=self.s["action"])
        row2 = tk.Frame(p, bg=BG)
        row2.pack(fill="x", **pad)
        ttk.Radiobutton(row2, text="Pause", value="pause", variable=self.action_var,
                        command=self.on_settings).pack(side="left")
        ttk.Radiobutton(row2, text="Lower volume to", value="duck", variable=self.action_var,
                        command=self.on_settings).pack(side="left", padx=(10, 4))
        self.duck_var = tk.StringVar(value=str(self.s["duck_level"]))
        ttk.Spinbox(row2, from_=0, to=90, increment=5, width=4, textvariable=self.duck_var,
                    command=self.on_settings).pack(side="left")
        tk.Label(row2, text="%", fg=DIM, bg=BG).pack(side="left")
        self.duck_var.trace_add("write", lambda *_: self.on_settings())

        row3 = tk.Frame(p, bg=BG)
        row3.pack(fill="x", pady=(6, 0), **pad)
        tk.Label(row3, text="Resume after (sec)", fg=DIM, bg=BG).pack(side="left")
        self.delay_var = tk.StringVar(value=str(self.s["resume_delay"]))
        ttk.Spinbox(row3, from_=0.2, to=10, increment=0.2, width=5, format="%.1f",
                    textvariable=self.delay_var, command=self.on_settings).pack(side="left", padx=6)
        self.delay_var.trace_add("write", lambda *_: self.on_settings())

        row4 = tk.Frame(p, bg=BG)
        row4.pack(fill="x", pady=(6, 0), **pad)
        tk.Label(row4, text="Detect playback via", fg=DIM, bg=BG).pack(side="left")
        self.det_var = tk.StringVar(value=DETECTION_LABELS.get(self.s["detection"], DETECTION_LABELS["auto"]))
        det = ttk.Combobox(row4, state="readonly", width=24, textvariable=self.det_var,
                           values=list(DETECTION_LABELS.values()))
        det.pack(side="left", padx=6)
        det.bind("<<ComboboxSelected>>", lambda e: self.on_settings())

        self.top_var = tk.BooleanVar(value=bool(self.s["always_on_top"]))
        ttk.Checkbutton(p, text="Always on top", variable=self.top_var,
                        command=self.on_settings).pack(anchor="w", pady=(6, 0), **pad)
        self.hk_var = tk.BooleanVar(value=bool(self.s["hotkeys"]))
        ttk.Checkbutton(p, text="Global hotkeys (Ctrl+Alt+...)", variable=self.hk_var,
                        command=self.on_settings).pack(anchor="w", **pad)
        self.rtl_var = tk.BooleanVar(value=bool(self.s["rtl_fix"]))
        ttk.Checkbutton(p, text="Hebrew titles look reversed? Fix them", variable=self.rtl_var,
                        command=self.on_settings).pack(anchor="w", **pad)
        self.start_var = tk.BooleanVar(value=get_autostart())
        ttk.Checkbutton(p, text="Start with Windows", variable=self.start_var,
                        command=lambda: set_autostart(self.start_var.get())).pack(anchor="w", **pad)

        self.hk_lbl = tk.Label(p, text="\n".join(h[3] for h in HOTKEYS), fg=DIM, bg=BG,
                               justify="left", font=("Consolas", 8), anchor="w")
        self.hk_lbl.pack(fill="x", pady=(6, 10), **pad)

        if self.s.get("show_settings"):
            self.panel.pack(fill="x")

    def _place_window(self):
        pos = self.s.get("window_pos")
        if isinstance(pos, list) and len(pos) == 2:
            x, y = int(pos[0]), int(pos[1])
            vx, vy = user32.GetSystemMetrics(76), user32.GetSystemMetrics(77)
            vw, vh = user32.GetSystemMetrics(78), user32.GetSystemMetrics(79)
            if vx - 50 <= x <= vx + vw - 100 and vy - 10 <= y <= vy + vh - 100:
                self.root.geometry("+%d+%d" % (x, y))

    # ---------------- events
    def toggle_settings(self):
        if self.panel.winfo_ismapped():
            self.panel.pack_forget()
            self.s["show_settings"] = False
        else:
            self.panel.pack(fill="x")
            self.s["show_settings"] = True
        save_settings(self.s)

    def on_settings(self):
        s = self.s
        s["auto_pause"] = bool(self.auto_var.get())
        s["auto_resume"] = bool(self.resume_var.get())
        s["action"] = self.action_var.get()
        try:
            s["duck_level"] = max(0, min(90, int(float(self.duck_var.get()))))
        except ValueError:
            pass
        try:
            s["resume_delay"] = max(0.2, min(10.0, round(float(self.delay_var.get()), 1)))
        except ValueError:
            pass
        label = self.det_var.get()
        s["detection"] = next((k for k, v in DETECTION_LABELS.items() if v == label), "auto")
        s["always_on_top"] = bool(self.top_var.get())
        self.root.attributes("-topmost", s["always_on_top"])
        if bool(self.hk_var.get()) != s["hotkeys"]:
            s["hotkeys"] = bool(self.hk_var.get())
            self.set_hotkeys(s["hotkeys"])
        s["rtl_fix"] = bool(self.rtl_var.get())
        save_settings(s)
        self.engine.send("settings")

    def on_volume(self, value):
        self.vol_hold_until = time.monotonic() + 0.8
        v = float(value)
        self.vol_lbl.config(text="%d%%" % round(v))
        self.engine.send("volume", v / 100.0)

    def on_wheel(self, event):
        v = max(0.0, min(100.0, self.vol_var.get() + (2 if event.delta > 0 else -2)))
        self.vol_var.set(v)
        self.on_volume(v)

    def set_hotkeys(self, enable):
        if self.hotkeys:
            self.hotkeys.stop()
            self.hotkeys = None
        if enable:
            self.hotkeys = HotkeyThread(self.on_hotkey)
            self.hotkeys.start()
            self.hotkeys.ready.wait(1.0)
            if self.hotkeys.failed:
                log("hotkeys already in use: %s" % ", ".join(self.hotkeys.failed))
        lines = []
        for h in HOTKEYS:
            taken = enable and self.hotkeys and h[3].split()[0] in self.hotkeys.failed
            lines.append(h[3] + ("   (taken by another app)" if taken else ""))
        self.hk_lbl.config(text="\n".join(lines))

    def on_hotkey(self, action):
        self.engine.send(action)

    def on_close(self):
        try:
            self.s["window_pos"] = [self.root.winfo_x(), self.root.winfo_y()]
            save_settings(self.s)
        except Exception:
            pass
        if self.hotkeys:
            self.hotkeys.stop()
        self.engine.stop()
        self.engine.join(1.5)
        self.root.destroy()

    # ---------------- refresh
    def _text(self, s, n):
        s = clip(s, n)
        return visual_rtl(s) if self.s.get("rtl_fix") else s

    def refresh(self):
        st = self.engine.state()
        if st:
            self._render(st)
        self.root.after(200, self.refresh)

    def _render(self, st):
        if not st["spotify_running"]:
            song, artist = "Spotify is not running", "Press \u25b6 to open it"
        elif st["song"]:
            song, artist = st["song"], st["artist"] or ""
            if not st["playing"]:
                artist = (artist + "  \u00b7  paused") if artist else "paused"
        else:
            song, artist = "Spotify", "playing" if st["playing"] else "paused"
        self.song_lbl.config(text=self._text(song, 32))
        self.artist_lbl.config(text=self._text(artist, 44))
        self.play_btn.config(text="\u23f8" if st["playing"] else "\u25b6")

        vol = st["volume"]
        if vol is None:
            self.vol_scale.state(["disabled"])
            self.vol_lbl.config(text="--")
        else:
            self.vol_scale.state(["!disabled"])
            if time.monotonic() > self.vol_hold_until:
                self.vol_var.set(round(vol * 100))
                self.vol_lbl.config(text="%d%%" % round(vol * 100))
        self.mute_btn.config(text="MUTED" if st["muted"] else "MUTE", fg=RED if st["muted"] else DIM)

        mode = self.s.get("detection", "auto")
        api = st["api_status"]
        audio_on = st["audio_ok"] and mode in ("auto", "audio")
        if not st["resolve_running"]:
            txt, col = "\u25cb  Resolve is not running", DIM
        elif api == "connected":
            txt, col = "\u25cf  Resolve: connected via scripting API", ACCENT
        elif audio_on:
            extra = "" if st["resolve_audio_seen"] else " (waiting for sound)"
            if api == "crashed":
                extra += " \u00b7 API off"
            txt, col = "\u25cf  Resolve: listening to its audio output" + extra, ACCENT
        elif api in ("connecting", "waiting"):
            txt, col = "\u25cf  Resolve: connecting\u2026", AMBER
        else:
            txt, col = "\u25cf  Resolve: no playback detection (see README)", RED
        if not st["audio_ok"]:
            txt += "  \u00b7  install pycaw for volume"
        self.resolve_lbl.config(text=txt, fg=col)

        if st["timeline_active"]:
            if st["ducked"]:
                t = "\u25b6  Timeline playing \u2014 music lowered"
            elif st["paused_by_us"]:
                t = "\u25b6  Timeline playing \u2014 music paused"
            else:
                t = "\u25b6  Timeline playing"
            self.tl_lbl.config(text=t, fg=AMBER)
        else:
            self.tl_lbl.config(text="\u25a0  Timeline stopped", fg=DIM)


# --------------------------------------------------------------------------- main
def main():
    if not IS_WIN:
        print("This tool runs on Windows only.")
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass

    # one instance only: bring the existing window forward instead
    kernel32.CreateMutexW(None, False, "Local\\" + APP_ID)
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        hwnd = user32.FindWindowW(None, APP_NAME)
        if hwnd:
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            user32.SetForegroundWindow(hwnd)
        return

    try:
        if os.path.getsize(LOG_PATH) > 1_000_000:
            os.remove(LOG_PATH)
    except OSError:
        pass
    log("start (python %s, pycaw=%s)" % (sys.version.split()[0], HAVE_PYCAW))

    try:
        import faulthandler
        global _fault_file
        _fault_file = open(LOG_PATH, "a", encoding="utf-8")
        faulthandler.enable(_fault_file)
    except Exception:
        pass

    global _volume_guard
    _volume_guard = start_volume_guard()  # its stdin closes when we exit

    settings = load_settings()
    engine = Engine(settings)
    engine.start()
    root = tk.Tk()
    App(root, engine, settings)
    root.mainloop()


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "--resolve-watcher":
        watcher_main(sys.argv[2] if len(sys.argv) > 2 else "")
        sys.exit(0)
    if len(sys.argv) >= 2 and sys.argv[1] == "--volume-guard":
        guard_main()
        sys.exit(0)
    try:
        main()
    except Exception:
        log("fatal:\n" + traceback.format_exc())
        raise
