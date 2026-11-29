"""Windows tray app: runs the server in the background, global hotkey opens the search window.

    localsearch tray              # tray icon + hotkey (Ctrl+Shift+Space)
    localsearch autostart on|off  # start with Windows (current user, no admin)

Needs `uv sync --extra tray` (pystray). The hotkey and autostart are Windows-only; on other
systems the tray icon still works where pystray supports it.
"""
from __future__ import annotations

import logging
import os
import shutil
import socket
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path

from .config import Config

log = logging.getLogger(__name__)

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APP_NAME = "localsearch"
HOTKEY_ID = 0x4C53


# -- window ------------------------------------------------------------------------
def focus_existing_window() -> bool:
    """Bring an open localsearch window to the front (Windows). Its title is the page <title>."""
    if sys.platform != "win32":
        return False
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _):
        n = user32.GetWindowTextLengthW(hwnd)
        if n and user32.IsWindowVisible(hwnd):
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            if buf.value.startswith("localsearch"):
                found.append(hwnd)
                return False
        return True

    user32.EnumWindows(each, 0)
    if not found:
        return False
    hwnd = found[0]
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)          # SW_RESTORE
    # Windows only lets the foreground app steal focus; a fake Alt press unlocks it.
    user32.keybd_event(0x12, 0, 0, 0)
    user32.SetForegroundWindow(hwnd)
    user32.keybd_event(0x12, 0, 2, 0)
    return True


def open_window(url: str) -> None:
    """Focus the existing window, or open the UI as a frameless app window (Edge/Chrome --app)."""
    if focus_existing_window():
        return
    candidates = []
    if sys.platform == "win32":
        for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
            if base:
                candidates += [Path(base) / "Microsoft/Edge/Application/msedge.exe",
                               Path(base) / "Google/Chrome/Application/chrome.exe"]
    candidates += [Path(p) for p in (shutil.which("chromium"), shutil.which("google-chrome")) if p]
    for exe in candidates:
        if exe.is_file():
            # A separate profile dir gives the window its own size/position memory.
            profile = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "localsearch" / "window"
            subprocess.Popen([str(exe), f"--app={url}", f"--user-data-dir={profile}", "--window-size=1100,720"],
                             creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
            return
    webbrowser.open(url)


def already_running(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


# -- autostart (HKCU Run key, no admin needed) -------------------------------------------
def autostart_command(config: str | None) -> str:
    exe = Path(sys.executable)
    pyw = exe.with_name("pythonw.exe")      # no console window at login
    cmd = f'"{pyw if pyw.is_file() else exe}" -m localsearch'
    if config:
        cmd += f' --config "{Path(config).resolve()}"'
    return cmd + " tray --quiet"


def autostart_enabled() -> bool:
    if sys.platform != "win32":
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, APP_NAME)
            return True
    except FileNotFoundError:
        return False


def set_autostart(enabled: bool, config: str | None = None) -> None:
    if sys.platform != "win32":
        raise RuntimeError("autostart is only implemented for Windows")
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if enabled:
            winreg.SetValueEx(k, APP_NAME, 0, winreg.REG_SZ, autostart_command(config))
        else:
            try:
                winreg.DeleteValue(k, APP_NAME)
            except FileNotFoundError:
                pass


# -- global hotkey (Win32 RegisterHotKey on its own thread) -----------------------------
def start_hotkey(callback, modifiers=("ctrl", "shift"), key="space") -> threading.Thread | None:
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    MOD = {"alt": 0x1, "ctrl": 0x2, "shift": 0x4, "win": 0x8}
    VK = {"space": 0x20, **{chr(c): c for c in range(ord("A"), ord("Z") + 1)}}
    mods = sum(MOD[m] for m in modifiers) | 0x4000      # MOD_NOREPEAT
    vk = VK[key if key == "space" else key.upper()]
    user32 = ctypes.windll.user32

    def loop():
        if not user32.RegisterHotKey(None, HOTKEY_ID, mods, vk):
            log.warning("hotkey %s+%s is taken by another app", "+".join(modifiers), key)
            return
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == 0x0312 and msg.wParam == HOTKEY_ID:   # WM_HOTKEY
                try:
                    callback()
                except Exception:
                    log.exception("hotkey action failed")
        user32.UnregisterHotKey(None, HOTKEY_ID)

    t = threading.Thread(target=loop, name="hotkey", daemon=True)
    t.start()
    return t


# -- tray --------------------------------------------------------------------------
def icon_image(size: int = 64):
    from PIL import Image, ImageDraw
    im = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    w = max(4, size // 9)
    r = size * 0.30
    cx = cy = size * 0.42
    d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=(99, 102, 241, 255), width=w)
    d.line((cx + r * 0.7, cy + r * 0.7, size * 0.88, size * 0.88), fill=(99, 102, 241, 255), width=w + 1)
    return im


def run_tray(cfg: Config, config_arg: str | None, quiet: bool = False) -> int:
    url = f"http://127.0.0.1:{cfg.port}/"
    if already_running(cfg.port):
        open_window(url)        # second launch: just show the window
        return 0
    try:
        import pystray
    except ImportError:
        print("The tray needs pystray:  uv sync --extra tray", file=sys.stderr)
        return 1
    except Exception as e:      # e.g. Linux without a desktop session
        print(f"No system tray available here ({type(e).__name__}: {e}). Use `localsearch serve` instead.", file=sys.stderr)
        return 1
    import uvicorn

    from .api.app import create_app

    app = create_app(cfg)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=cfg.port, log_level="warning"))
    threading.Thread(target=server.run, name="server", daemon=True).start()

    def show(*_):
        open_window(url)

    def rescan(*_):
        app.state.service.request_full_scan()

    def toggle_autostart(*_):
        set_autostart(not autostart_enabled(), config_arg)

    def quit_(icon, *_):
        server.should_exit = True
        icon.stop()

    menu = pystray.Menu(
        pystray.MenuItem("Open search  (Ctrl+Shift+Space)", show, default=True),
        pystray.MenuItem("Rescan folders", rescan),
        pystray.MenuItem("Start with Windows", toggle_autostart, checked=lambda _: autostart_enabled(),
                         visible=sys.platform == "win32"),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Quit", quit_),
    )
    icon = pystray.Icon(APP_NAME, icon_image(), "localsearch", menu)
    start_hotkey(show)
    if not quiet:
        threading.Timer(1.5, show).start()
    icon.run()
    return 0
