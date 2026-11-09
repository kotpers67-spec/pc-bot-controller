"""
Inverted & Drunk Mouse Prank Service.
Simulates an inverted or intoxicated mouse cursor:
- Physical mouse movements produce inverted, drunken cursor trajectories.
- Clicks (left, right, middle) pass through unmodified.
- Low-level Win32 WH_MOUSE_LL hook runs on the interactive desktop.
- Emergency escape: pressing Esc instantly deactivates the prank.
- Built-in automatic safety watchdog timer (default 60s).
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import logging
import math
import sys
import threading
import time
from typing import Optional

from services.desktop_utils import ensure_interactive_desktop

logger = logging.getLogger(__name__)

WH_MOUSE_LL = 14
WH_KEYBOARD_LL = 13
WM_MOUSEMOVE = 0x0200
WM_KEYDOWN = 0x0100
WM_SYSKEYDOWN = 0x0104
VK_ESCAPE = 0x1B
LLMHF_INJECTED = 0x01

_HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, ctypes.c_size_t, ctypes.c_ssize_t)


if sys.platform == "win32":
    class POINT(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

    class MSLLHOOKSTRUCT(ctypes.Structure):
        _fields_ = [
            ("pt", POINT),
            ("mouseData", wintypes.DWORD),
            ("flags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.c_ulonglong),
        ]

    class KBDLLHOOKSTRUCT(ctypes.Structure):
        _fields_ = [
            ("vkCode", wintypes.DWORD),
            ("scanCode", wintypes.DWORD),
            ("flags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.c_ulonglong),
        ]


class MousePrankService:
    """Manages low-level mouse inversion and drunken trajectory hooks."""

    def __init__(self):
        self._active = False
        self._mouse_hook = None
        self._kbd_hook = None
        self._worker_thread: Optional[threading.Thread] = None
        self._watchdog_timer: Optional[threading.Timer] = None
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._step_counter = 0

        # Position tracking
        self._last_phys = [0, 0]
        self._fake_pos = [0, 0]

    def is_active(self) -> bool:
        with self._lock:
            return self._active

    def start(self, duration: float = 60.0) -> bool:
        """Starts inverted drunken mouse simulation."""
        with self._lock:
            if self._active:
                return False
            self._active = True
            self._stop_event.clear()
            self._step_counter = 0

            self._worker_thread = threading.Thread(
                target=self._hook_loop,
                name="MousePrankWorkerThread",
                daemon=True,
            )
            self._worker_thread.start()

            if duration > 0:
                self._watchdog_timer = threading.Timer(duration, self.stop)
                self._watchdog_timer.daemon = True
                self._watchdog_timer.start()

            logger.info("Inverted drunk mouse started (watchdog=%ss)", duration)
            return True

    def stop(self) -> bool:
        """Stops mouse prank and unhooks cleanly."""
        with self._lock:
            if not self._active:
                return False
            self._active = False
            self._stop_event.set()

            if self._watchdog_timer is not None:
                self._watchdog_timer.cancel()
                self._watchdog_timer = None

        if self._worker_thread and self._worker_thread.is_alive():
            # Post quit to unblock message loop
            if sys.platform == "win32":
                ctypes.windll.user32.PostThreadMessageW(
                    self._worker_thread.ident,
                    0x0012,  # WM_QUIT
                    0,
                    0,
                )
            self._worker_thread.join(timeout=1.5)
            self._worker_thread = None

        logger.info("Inverted drunk mouse stopped cleanly.")
        return True

    def _hook_loop(self) -> None:
        if sys.platform != "win32":
            return

        ensure_interactive_desktop()
        user32 = ctypes.windll.user32

        screen_w = user32.GetSystemMetrics(0)
        screen_h = user32.GetSystemMetrics(1)

        cur_pos = POINT()
        user32.GetCursorPos(ctypes.byref(cur_pos))
        self._last_phys = [cur_pos.x, cur_pos.y]
        self._fake_pos = [cur_pos.x, cur_pos.y]

        # 1. Mouse Hook Callback
        def _mouse_proc(nCode: int, wParam: int, lParam: int) -> int:
            if nCode >= 0 and wParam == WM_MOUSEMOVE:
                info = ctypes.cast(lParam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                if not (info.flags & LLMHF_INJECTED):
                    dx = info.pt.x - self._last_phys[0]
                    dy = info.pt.y - self._last_phys[1]
                    self._last_phys[0] = info.pt.x
                    self._last_phys[1] = info.pt.y

                    if dx != 0 or dy != 0:
                        self._step_counter += 1
                        # Drunken wobble wave
                        wobble_x = math.sin(self._step_counter * 0.15) * 4.0
                        wobble_y = math.cos(self._step_counter * 0.15) * 4.0

                        # Invert axes + drunken weave
                        new_x = self._fake_pos[0] - dx + int(wobble_x)
                        new_y = self._fake_pos[1] - dy + int(wobble_y)

                        self._fake_pos[0] = max(0, min(screen_w - 1, new_x))
                        self._fake_pos[1] = max(0, min(screen_h - 1, new_y))

                        user32.SetCursorPos(self._fake_pos[0], self._fake_pos[1])
                        return 1  # Suppress default hardware move
            return user32.CallNextHookEx(self._mouse_hook, nCode, wParam, lParam)

        # 2. Keyboard Hook Callback (for emergency Escape)
        def _kbd_proc(nCode: int, wParam: int, lParam: int) -> int:
            if nCode >= 0 and wParam in (WM_KEYDOWN, WM_SYSKEYDOWN):
                info = ctypes.cast(lParam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                if info.vkCode == VK_ESCAPE:
                    logger.warning("Escape key pressed: emergency terminating drunk mouse prank!")
                    threading.Thread(target=self.stop, daemon=True).start()
            return user32.CallNextHookEx(self._kbd_hook, nCode, wParam, lParam)

        cb_mouse = _HOOKPROC(_mouse_proc)
        cb_kbd = _HOOKPROC(_kbd_proc)

        self._mouse_hook = user32.SetWindowsHookExW(WH_MOUSE_LL, cb_mouse, None, 0)
        self._kbd_hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, cb_kbd, None, 0)

        msg = wintypes.MSG()
        try:
            while not self._stop_event.is_set():
                if user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):  # PM_REMOVE = 1
                    if msg.message == 0x0012:  # WM_QUIT
                        break
                    user32.TranslateMessage(ctypes.byref(msg))
                    user32.DispatchMessageW(ctypes.byref(msg))
                time.sleep(0.005)
        finally:
            if self._mouse_hook:
                user32.UnhookWindowsHookEx(self._mouse_hook)
                self._mouse_hook = None
            if self._kbd_hook:
                user32.UnhookWindowsHookEx(self._kbd_hook)
                self._kbd_hook = None


_mouse_prank_instance = MousePrankService()

def start_invert_mouse(duration: float = 60.0) -> bool:
    return _mouse_prank_instance.start(duration=duration)

def stop_invert_mouse() -> bool:
    return _mouse_prank_instance.stop()

def is_invert_mouse_active() -> bool:
    return _mouse_prank_instance.is_active()
