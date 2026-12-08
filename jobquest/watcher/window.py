"""Foreground-window and idle tracking for Windows, via raw ctypes.

No pywin32, no compiled dependency - just user32/kernel32 calls that exist on every
Windows install. Tracks three things:
  * which application window has focus, and its title
  * whether you are idle (no keyboard/mouse for N seconds)
  * whether the workstation is locked, detected with the OpenInputDesktop trick
    (the input desktop cannot be opened while the lock screen owns it) - this gives us
    lock/unlock timestamps without needing admin rights on the Security event log.
"""
from __future__ import annotations

import ctypes
import logging
import threading
from ctypes import wintypes
from datetime import timedelta

from .. import config, db, ingest

log = logging.getLogger("jobquest.watcher.window")

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
DESKTOP_SWITCHDESKTOP = 0x0100


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextLengthW.restype = ctypes.c_int
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.GetLastInputInfo.argtypes = [ctypes.POINTER(LASTINPUTINFO)]
user32.GetLastInputInfo.restype = wintypes.BOOL
user32.OpenInputDesktop.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
user32.OpenInputDesktop.restype = wintypes.HANDLE
user32.CloseDesktop.argtypes = [wintypes.HANDLE]
user32.CloseDesktop.restype = wintypes.BOOL

kernel32.GetTickCount.restype = wintypes.DWORD
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)
]
kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL


def idle_seconds() -> float:
    """Seconds since the last keyboard/mouse input. Handles the 49-day tick wraparound."""
    info = LASTINPUTINFO()
    info.cbSize = ctypes.sizeof(info)
    if not user32.GetLastInputInfo(ctypes.byref(info)):
        return 0.0
    # Both values are 32-bit tick counts; the mask keeps the subtraction correct on wrap.
    elapsed = (kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF
    return elapsed / 1000.0


def is_locked() -> bool:
    """True when the workstation is locked (lock screen owns the input desktop)."""
    handle = user32.OpenInputDesktop(0, False, DESKTOP_SWITCHDESKTOP)
    if not handle:
        return True
    user32.CloseDesktop(handle)
    return False


def _process_name(pid: int) -> str | None:
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None
    try:
        size = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(size.value)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return buf.value.rsplit("\\", 1)[-1].lower()
    finally:
        kernel32.CloseHandle(handle)
    return None


def foreground() -> tuple[str | None, str | None]:
    """(process_name, window_title) of the focused window."""
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return None, None

    title = None
    if config.get("tracking.track_window_titles", True):
        length = user32.GetWindowTextLengthW(hwnd)
        if length > 0:
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value or None

    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return (_process_name(pid.value) if pid.value else None), title


class WindowWatcher:
    """Polls the foreground window and emits one activity row per contiguous focus block."""

    def __init__(self) -> None:
        self._stop = threading.Event()
        self._cur_app: str | None = None
        self._cur_title: str | None = None
        self._cur_start = db.now()
        self._cur_engagement = "active"
        self._was_locked = False
        self._was_idle = False

    def stop(self) -> None:
        self._stop.set()

    def _flush(self, end) -> None:
        """Write the block that just ended, if it is worth keeping."""
        if self._cur_app is None:
            return
        min_seconds = float(config.get("tracking.min_event_seconds", 3))
        if (end - self._cur_start).total_seconds() < min_seconds:
            return
        # While the extension is reporting, it owns browser time - skip to avoid double counting.
        if self._cur_app in ingest.BROWSER_PROCESSES and ingest.browser_extension_alive():
            return
        ingest.record_activity(
            device="laptop",
            source="window",
            started_at=self._cur_start,
            ended_at=end,
            app=self._cur_app,
            title=self._cur_title,
            engagement=self._cur_engagement,
        )

    def _begin(self, app, title, start, engagement="active") -> None:
        self._cur_app, self._cur_title = app, title
        self._cur_start, self._cur_engagement = start, engagement

    def _max_passive(self) -> float:
        """Seconds of unbroken no-input time still credited to the focused window.

        Reading a diff or watching a long run is real work; a laptop left on overnight is
        not. The cap is what separates the two - past it, accrual stops until you touch
        the machine again.
        """
        return float(config.get("tracking.max_passive_minutes", 30)) * 60

    def run(self) -> None:
        poll = float(config.get("tracking.poll_seconds", 5))
        ingest.record_session("laptop", "watcher_start", db.now())
        log.info("Window watcher started (poll=%ss)", poll)

        while not self._stop.is_set():
            try:
                self._tick()
            except Exception:  # noqa: BLE001 - a watcher must never die on one bad poll
                log.exception("Window watcher tick failed")
            self._stop.wait(poll)

        self._flush(db.now())
        ingest.record_session("laptop", "watcher_stop", db.now())
        log.info("Window watcher stopped")

    def _tick(self) -> None:
        now = db.now()
        idle_limit = float(config.get("tracking.idle_threshold_seconds", 180))

        locked = is_locked()
        if locked != self._was_locked:
            ingest.record_session("laptop", "lock" if locked else "unlock", now)
            self._was_locked = locked
            if locked:
                # A passive block ran right up to the lock; an active one only up to the
                # last keypress, so credit each to the point it genuinely stopped.
                end = now if self._cur_engagement == "passive" else (
                    now - timedelta(seconds=min(idle_seconds(), 3600))
                )
                self._flush(end)
                self._cur_app = None
                self._was_idle = False
            else:
                self._cur_start = now

        if locked:
            return

        app, title = foreground()
        idle = idle_seconds() >= idle_limit

        if idle:
            # Focused but not typing: reading, reviewing, watching something run. Keep
            # crediting the focused window instead of dropping the time on the floor.
            if not self._was_idle:
                self._was_idle = True
                idle_began = now - timedelta(seconds=idle_limit)
                self._flush(idle_began)              # close the active block first
                self._begin(app, title, idle_began, "passive")
                return

            if self._cur_app is None:
                return                                # capped out; wait for real input

            if (now - self._cur_start).total_seconds() >= self._max_passive():
                # Long enough that nobody is there. Bank it and stop the clock.
                self._flush(now)
                self._cur_app = None
                return

            if app != self._cur_app:
                # Something took focus on its own; start a fresh passive block for it.
                self._flush(now)
                self._begin(app, title, now, "passive")
            return

        if self._was_idle:
            # Input resumed: close the passive block at the moment it ended, then start
            # a new active one. The passive stretch keeps the app it was actually on.
            self._was_idle = False
            self._flush(now)
            self._begin(app, title, now, "active")
            return

        if app != self._cur_app or title != self._cur_title:
            self._flush(now)
            self._begin(app, title, now, "active")
