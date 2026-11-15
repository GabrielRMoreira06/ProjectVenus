"""
WallpaperManager.py

Plays a video from the persistent WallpaperStore behind the desktop
icons, one mpv window per monitor, using Venus's existing
QApplication. start() picks a random one (only while the Wallpaper
Management toggle is on); play() switches to a specific one at runtime;
set_enabled() is what the toggle calls; release() frees a video's file
before it's deleted. Pauses per monitor while a maximized/fullscreen
window covers it.

The mpv players are created once and never terminated at runtime:
terminate() on the Qt thread deadlocks against mpv's embedded window
(and, since the window lives inside Explorer's WorkerW, hangs the
desktop with it). stop() just unloads the file and hides the windows;
play() shows them again. shutdown() terminates them, only at app quit.

Needs libmpv-2.dll (or mpv-2.dll) in Backend/ — pip install python-mpv pywin32
"""

import ctypes
import locale
import os
import random
import threading
import time
from ctypes import wintypes

from config import DATA_DIR
from ai.wallpaper.WallpaperStore import wallpaper_store

os.environ["PATH"] = str(DATA_DIR) + os.pathsep + os.environ["PATH"]

import mpv
import win32api
import win32con
import win32gui
from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QColor, QPalette
from PyQt6.QtWidgets import QWidget

CHECK_INTERVAL_MS = 1000
SHUTDOWN_TIMEOUT_SECONDS = 2
RECOVER_COOLDOWN_SECONDS = 10
DEBUG = False

IGNORE_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}

dwmapi = ctypes.windll.dwmapi
DWMWA_CLOAKED = 14


def _find_workerw():
    progman = win32gui.FindWindow("Progman", None)
    win32gui.SendMessageTimeout(progman, 0x052C, 0, 0, win32con.SMTO_NORMAL, 1000)

    found = []

    def callback(hwnd, _):
        if win32gui.FindWindowEx(hwnd, 0, "SHELLDLL_DefView", None):
            worker = win32gui.FindWindowEx(0, hwnd, "WorkerW", None)
            if worker:
                found.append(worker)

    win32gui.EnumWindows(callback, None)

    if found:
        return found[0]
    return win32gui.FindWindowEx(progman, 0, "WorkerW", None) or progman


def _list_monitors():
    return [(int(m), rect) for m, _, rect in win32api.EnumDisplayMonitors()]


def _is_cloaked(hwnd):
    cloaked = wintypes.DWORD(0)
    try:
        dwmapi.DwmGetWindowAttribute(
            wintypes.HWND(hwnd), DWMWA_CLOAKED,
            ctypes.byref(cloaked), ctypes.sizeof(cloaked),
        )
    except OSError:
        return False
    return cloaked.value != 0


def _get_covered_monitors(ignore_hwnds):
    covered = set()

    def callback(hwnd, _):
        try:
            if hwnd in ignore_hwnds:
                return
            if not win32gui.IsWindowVisible(hwnd) or win32gui.IsIconic(hwnd):
                return
            if win32gui.GetClassName(hwnd) in IGNORE_CLASSES:
                return
            if _is_cloaked(hwnd):
                return

            ex_style = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
            if ex_style & win32con.WS_EX_TOOLWINDOW:
                return

            is_maximized = win32gui.GetWindowPlacement(hwnd)[1] == win32con.SW_SHOWMAXIMIZED

            monitor = win32api.MonitorFromWindow(hwnd, win32con.MONITOR_DEFAULTTONEAREST)
            left, top, right, bottom = win32api.GetMonitorInfo(monitor)["Monitor"]
            x1, y1, x2, y2 = win32gui.GetWindowRect(hwnd)
            is_fullscreen = x1 <= left and y1 <= top and x2 >= right and y2 >= bottom

            if is_maximized or is_fullscreen:
                covered.add(int(monitor))
                if DEBUG:
                    print(f"[WallpaperManager] pause: {win32gui.GetClassName(hwnd)!r} "
                          f"- {win32gui.GetWindowText(hwnd)!r}")
        except Exception:
            pass

    win32gui.EnumWindows(callback, None)
    return covered


class _MonitorWallpaper:

    def __init__(self, hmonitor, rect, workerw):
        self.hmonitor = hmonitor
        self.rect = rect
        self.workerw = workerw

        self.container = QWidget()
        self.container.setWindowFlags(Qt.WindowType.FramelessWindowHint)
        self.container.setAttribute(Qt.WidgetAttribute.WA_NativeWindow, True)
        palette = self.container.palette()
        palette.setColor(QPalette.ColorRole.Window, QColor("black"))
        self.container.setPalette(palette)
        self.container.setAutoFillBackground(True)

        self.container.show()
        self.hwnd = int(self.container.winId())
        self._embed_into_desktop()

        self.video_path = None
        self._last_recover = 0.0
        self.player = self._create_player()

    def _create_player(self):
        # idle="yes": without it libmpv treats "stop" (and any failed or
        # finished playback) like "quit" and shuts the whole core down.
        return mpv.MPV(
            wid=str(self.hwnd),
            idle="yes",
            loop_file="inf",
            mute="yes",
            hwdec="auto-safe",
            vo="gpu",
            panscan=1.0,
            keepaspect="yes",
            osc="no",
            input_default_bindings="no",
            input_vo_keyboard="no",
            cursor_autohide="no",
            demuxer_max_bytes="32MiB",
            demuxer_max_back_bytes="8MiB",
            log_handler=print if DEBUG else None,
        )

    def _embed_into_desktop(self):
        win32gui.SetParent(self.hwnd, self.workerw)

        style = win32gui.GetWindowLong(self.hwnd, win32con.GWL_STYLE)
        style = (style & ~win32con.WS_POPUP) | win32con.WS_CHILD
        win32gui.SetWindowLong(self.hwnd, win32con.GWL_STYLE, style)

        left, top, right, bottom = self.rect
        x, y = win32gui.ScreenToClient(self.workerw, (left, top))
        win32gui.SetWindowPos(
            self.hwnd, 0, x, y, right - left, bottom - top,
            win32con.SWP_NOZORDER | win32con.SWP_NOACTIVATE
            | win32con.SWP_FRAMECHANGED | win32con.SWP_SHOWWINDOW,
        )

    def _play(self, video_path):
        self.player.pause = False
        self.player.play(video_path)

    def set_video(self, video_path):
        self.video_path = video_path
        self.container.show()

        try:
            self._play(video_path)
        except mpv.ShutdownError:
            self._last_recover = 0.0
            self._recover()

    def unload(self):
        self.video_path = None

        try:
            self.player.command("stop")
        except Exception:
            pass
        self.container.hide()

    def set_pause(self, should_pause):
        try:
            if bool(self.player.pause) != should_pause:
                self.player.pause = should_pause
        except mpv.ShutdownError:
            self._recover()

    def _recover(self):
        now = time.monotonic()

        if now - self._last_recover < RECOVER_COOLDOWN_SECONDS:
            return

        self._last_recover = now
        print("[WallpaperManager] mpv core shut down — recreating the player.")

        try:
            self.player = self._create_player()

            if self.video_path:
                self._play(self.video_path)
        except Exception:
            import traceback
            traceback.print_exc()

    def shutdown(self):
        try:
            win32gui.SetParent(self.hwnd, 0)
        except Exception:
            pass

        self.container.hide()

        def terminate():
            try:
                self.player.terminate()
            except Exception:
                pass

        thread = threading.Thread(target=terminate, daemon=True)
        thread.start()
        thread.join(SHUTDOWN_TIMEOUT_SECONDS)

        self.container.close()


class WallpaperManager:

    def __init__(self, store=wallpaper_store):
        self.store = store
        self.wallpapers = []
        self.own_hwnds = set()
        self.current_path = None
        self._timer = None

    def start(self):
        if not self.store.is_enabled():
            print("[WallpaperManager] Wallpaper management is off — skipping.")
            return

        candidates = [v for v in self.store.get_all() if os.path.isfile(v)]

        if not candidates:
            print("[WallpaperManager] No valid videos in the wallpaper list — skipping.")
            return

        self._launch(random.choice(candidates))

    def set_enabled(self, enabled):
        self.store.set_enabled(enabled)

        if not enabled:
            self.stop()
            return

        if self.current_path:
            return

        try:
            self.start()
        except Exception:
            import traceback
            traceback.print_exc()

    def play(self, video_path):
        if not self.store.is_enabled():
            print("[WallpaperManager] Wallpaper management is off — ignoring request.")
            return

        if not os.path.isfile(video_path):
            print(f"[WallpaperManager] File not found: '{video_path}'.")
            return

        self._launch(video_path)

    def release(self, video_path):
        """
        Call before deleting a video's file. If it's the one playing,
        switches to another library video, or stops if there's none,
        so mpv lets go of the file.
        """
        if not self.current_path or not self._same_file(self.current_path, video_path):
            return

        others = [v for v in self.store.get_all()
                  if not self._same_file(v, video_path) and os.path.isfile(v)]

        if others and self.store.is_enabled():
            self.play(random.choice(others))
        else:
            self.stop()

    @staticmethod
    def _same_file(a, b):
        if not a or not b:
            return False
        return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))

    def _launch(self, video_path):
        print(f"[WallpaperManager] Playing '{video_path}'.")

        # python-mpv requires LC_NUMERIC "C", and Qt can override it.
        locale.setlocale(locale.LC_NUMERIC, "C")

        if not self.wallpapers:
            workerw = _find_workerw()
            self.wallpapers = [
                _MonitorWallpaper(hmon, rect, workerw)
                for hmon, rect in _list_monitors()
            ]
            self.own_hwnds = {w.hwnd for w in self.wallpapers}

        for wallpaper in self.wallpapers:
            wallpaper.set_video(video_path)

        self.current_path = video_path

        if self._timer is None:
            self._timer = QTimer()
            self._timer.timeout.connect(self._check_monitors)
        self._timer.start(CHECK_INTERVAL_MS)

    def stop(self):
        if self._timer is not None:
            self._timer.stop()

        for wallpaper in self.wallpapers:
            wallpaper.unload()

        self.current_path = None

    def shutdown(self):
        """App quit only — the one place mpv players are terminated."""
        if self._timer is not None:
            self._timer.stop()

        for wallpaper in self.wallpapers:
            wallpaper.shutdown()

        self.wallpapers = []
        self.own_hwnds = set()
        self.current_path = None

    def _check_monitors(self):
        covered = _get_covered_monitors(self.own_hwnds)

        for wallpaper in self.wallpapers:
            wallpaper.set_pause(wallpaper.hmonitor in covered)


# Shared instance, same pattern as `preferences`/`mood` elsewhere —
# AppBootstrap starts it, WallpaperPage tells it what to play.
wallpaper_manager = WallpaperManager()