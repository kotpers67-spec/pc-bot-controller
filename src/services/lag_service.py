"""
Fake Mouse & System Lag Simulation Service.
Simulates realistic, unbearable system freezing:
1. Delayed typing: Physical keystrokes appear with 250-450ms stutter via low-level keyboard hook.
2. Window transition lockup: When opening/closing/switching programs, cursor freezes for 1.5-2.0 seconds.
3. Micro-stutters: Periodic 200-400ms mouse freezing every 400-700ms.
4. Emergency escape: VK_ESCAPE passes through immediately without delay.
5. Automatic 180-second safety watchdog timer to prevent permanent locks.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import logging
import queue
import random
import sys
import threading
import time
from typing import Optional

from services.desktop_utils import ensure_interactive_desktop

logger = logging.getLogger(__name__)

# Win32 Constants
WH_KEYBOARD_LL = 13
LLKHF_EXTENDED = 0x01
LLKHF_INJECTED = 0x10
LLKHF_UP = 0x80

WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105
WM_QUIT = 0x0012

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
VK_ESCAPE = 0x1B

_HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, ctypes.c_size_t, ctypes.c_ssize_t)


if sys.platform == "win32":
    class RECT(ctypes.Structure):
        _fields_ = [
            ("left", ctypes.c_long),
            ("top", ctypes.c_long),
            ("right", ctypes.c_long),
            ("bottom", ctypes.c_long),
        ]

    class POINT(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

    class KBDLLHOOKSTRUCT(ctypes.Structure):
        _fields_ = [
            ("vkCode", wintypes.DWORD),
            ("scanCode", wintypes.DWORD),
            ("flags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.c_ulonglong),
        ]

    _kernel32 = ctypes.windll.kernel32
    _user32 = ctypes.windll.user32

    # kernel32 prototypes
    _kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    _kernel32.GetModuleHandleW.restype = wintypes.HMODULE
    _kernel32.GetCurrentThreadId.argtypes = []
    _kernel32.GetCurrentThreadId.restype = wintypes.DWORD
    _kernel32.GetCurrentThread.argtypes = []
    _kernel32.GetCurrentThread.restype = wintypes.HANDLE
    _kernel32.SetThreadPriority.argtypes = [wintypes.HANDLE, ctypes.c_int]
    _kernel32.SetThreadPriority.restype = wintypes.BOOL

    # user32 prototypes
    _user32.MessageBeep.argtypes = [wintypes.UINT]
    _user32.MessageBeep.restype = wintypes.BOOL
    _user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
    _user32.CallNextHookEx.restype = ctypes.c_ssize_t

    _user32.SetWindowsHookExW.argtypes = [ctypes.c_int, _HOOKPROC, wintypes.HMODULE, wintypes.DWORD]
    _user32.SetWindowsHookExW.restype = wintypes.HHOOK

    _user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
    _user32.UnhookWindowsHookEx.restype = wintypes.BOOL

    _user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    _user32.PostThreadMessageW.restype = wintypes.BOOL

    _user32.ClipCursor.argtypes = [ctypes.c_void_p]
    _user32.ClipCursor.restype = wintypes.BOOL

    _user32.GetCursorPos.argtypes = [ctypes.c_void_p]
    _user32.GetCursorPos.restype = wintypes.BOOL

    _user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
    _user32.SetCursorPos.restype = wintypes.BOOL

    _user32.GetForegroundWindow.argtypes = []
    _user32.GetForegroundWindow.restype = wintypes.HWND

    _user32.keybd_event.argtypes = [wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_ulonglong]
    _user32.keybd_event.restype = None


class FakeLagService:
    """
    Simulates comprehensive PC lag and input freezing:
    - Keystroke delay: Queues user typing and replays with 250-450ms lag.
    - App opening/switching lockup: Freezes cursor for 1.5-2.0s upon foreground window changes.
    - Mouse stutter: Intermittent 200-400ms hitches during cursor motion.
    - Watchdog: Safely restores normal operation after timeout.
    """

    def __init__(self, watchdog_timeout: float = 180.0):
        self._watchdog_timeout = watchdog_timeout
        self._running = False
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._watchdog_timer: Optional[threading.Timer] = None

        # Threads & Workers
        self._mouse_thread: Optional[threading.Thread] = None
        self._window_thread: Optional[threading.Thread] = None
        self._replay_thread: Optional[threading.Thread] = None
        self._hook_thread: Optional[threading.Thread] = None

        # Realistic burst typing state
        self._burst_lock = threading.Lock()
        self._next_burst_release = 0.0
        self._burst_count = 0

        self._hook_thread_id: Optional[int] = None
        self._hook_handle: Optional[wintypes.HHOOK] = None
        self._c_hook_proc: Optional[_HOOKPROC] = None

        # Keystroke delay queue: entries are tuples of (target_time, vkCode, scanCode, flags)
        self._delay_queue = queue.PriorityQueue()
        self._in_window_freeze = threading.Event()

    def is_active(self) -> bool:
        """Returns True if the lag simulation is currently active."""
        with self._lock:
            return self._running

    def start(self, duration: Optional[float] = None) -> bool:
        """
        Starts the fake lag simulation (typing delay, window opening freeze, mouse stutter).
        Sets a safety watchdog to automatically restore normal state.

        Returns:
            bool: True if started, False if already running.
        """
        timeout = duration if duration is not None else self._watchdog_timeout
        with self._lock:
            if self._running:
                return False

            self._stop_event.clear()
            self._in_window_freeze.clear()
            with self._burst_lock:
                self._next_burst_release = 0.0
                self._burst_count = 0
            self._running = True

            # 1. Start Keystroke Delayed Replay Worker
            self._replay_thread = threading.Thread(
                target=self._key_replay_loop, daemon=True, name="FakeLagKeyReplayer"
            )
            self._replay_thread.start()

            # 2. Start Low-Level Keyboard Hook Thread
            hook_ready = threading.Event()
            self._hook_thread = threading.Thread(
                target=self._keyboard_hook_loop, args=(hook_ready,), daemon=True, name="FakeLagKeyHook"
            )
            self._hook_thread.start()
            hook_ready.wait(timeout=1.5)

            # 3. Start Window Switch & Program Opening Detector Thread
            self._window_thread = threading.Thread(
                target=self._window_monitor_loop, daemon=True, name="FakeLagWindowMonitor"
            )
            self._window_thread.start()

            # 4. Start Mouse Jitter & Stutter Worker Thread
            self._mouse_thread = threading.Thread(
                target=self._mouse_lag_loop, daemon=True, name="FakeLagMouseStutter"
            )
            self._mouse_thread.start()

            # 5. Arm Watchdog Timer
            if self._watchdog_timer:
                self._watchdog_timer.cancel()
            self._watchdog_timer = threading.Timer(timeout, self.stop)
            self._watchdog_timer.daemon = True
            self._watchdog_timer.start()

            logger.info("Realistic FakeLag started with %ds safety watchdog timer.", int(timeout))
            return True

    def stop(self) -> bool:
        """
        Immediately stops all lag effects, unhooks keyboard, cancels watchdog,
        and unclips mouse cursor.

        Returns:
            bool: True if stopped, False if was not active.
        """
        with self._lock:
            if not self._running:
                self._release_clip()
                return False

            self._running = False
            self._stop_event.set()

            if self._watchdog_timer:
                self._watchdog_timer.cancel()
                self._watchdog_timer = None

        # 1. Unhook Keyboard
        if self._hook_handle and sys.platform == "win32":
            try:
                _user32.UnhookWindowsHookEx(self._hook_handle)
            except Exception as exc:
                logger.debug("UnhookWindowsHookEx error: %s", exc)
            self._hook_handle = None

        # 2. Terminate Hook Message Loop via WM_QUIT
        if self._hook_thread_id and sys.platform == "win32":
            try:
                _user32.PostThreadMessageW(self._hook_thread_id, WM_QUIT, 0, 0)
            except Exception as exc:
                logger.debug("PostThreadMessageW error: %s", exc)
            self._hook_thread_id = None

        # 3. Release Cursor Clip
        self._release_clip()

        # 4. Drain Delayed Keystroke Queue
        while not self._delay_queue.empty():
            try:
                self._delay_queue.get_nowait()
            except queue.Empty:
                break

        # 5. Join Worker Threads
        for th in [self._window_thread, self._mouse_thread, self._replay_thread, self._hook_thread]:
            if th and th.is_alive():
                th.join(timeout=0.6)

        self._window_thread = None
        self._mouse_thread = None
        self._replay_thread = None
        self._hook_thread = None
        self._c_hook_proc = None

        logger.info("FakeLag stopped successfully. Normal system input restored.")
        return True

    @staticmethod
    def _release_clip() -> None:
        """Ensures cursor boundaries are completely unrestricted."""
        if sys.platform == "win32":
            try:
                _user32.ClipCursor(None)
            except Exception as exc:
                logger.debug("Failed to release ClipCursor: %s", exc)

    def _freeze_cursor_now(self, duration: float) -> None:
        """Clamps the cursor to its current coordinates for the given duration."""
        if sys.platform != "win32":
            time.sleep(duration)
            return

        try:
            pt = POINT()
            _user32.GetCursorPos(ctypes.byref(pt))
            rect = RECT(pt.x, pt.y, pt.x + 1, pt.y + 1)
            _user32.ClipCursor(ctypes.byref(rect))

            # Wait while honoring stop_event
            self._stop_event.wait(timeout=duration)
        except Exception as exc:
            logger.debug("Cursor freeze error: %s", exc)
        finally:
            self._release_clip()

    # -------------------------------------------------------------
    # 1. Window Transition & Program Launch Detector
    # -------------------------------------------------------------
    def _window_monitor_loop(self) -> None:
        """
        Monitors active foreground window. When a window switch, program opening,
        or closing occurs, freezes cursor for 1.5 - 2.0s to simulate extreme system lag.
        """
        ensure_interactive_desktop()
        last_hwnd = None
        if sys.platform == "win32":
            try:
                last_hwnd = _user32.GetForegroundWindow()
            except Exception:
                pass

        while not self._stop_event.is_set():
            if sys.platform == "win32":
                try:
                    current_hwnd = _user32.GetForegroundWindow()
                    if current_hwnd and last_hwnd and current_hwnd != last_hwnd:
                        last_hwnd = current_hwnd
                        # Program launch / window switch detected!
                        self._in_window_freeze.set()
                        if random.random() < 0.35:
                            try:
                                _user32.MessageBeep(0x00000010)
                            except Exception:
                                pass
                        freeze_time = random.uniform(1.5, 2.0)
                        logger.debug("Window transition detected, freezing cursor for %.2fs", freeze_time)
                        self._freeze_cursor_now(freeze_time)
                        self._in_window_freeze.clear()
                    else:
                        last_hwnd = current_hwnd
                except Exception as exc:
                    logger.debug("Window monitor error: %s", exc)

            if self._stop_event.wait(timeout=0.08):
                break

    # -------------------------------------------------------------
    # 2. Mouse Micro-Stutter Worker
    # -------------------------------------------------------------
    def _mouse_lag_loop(self) -> None:
        """
        Applies realistic irregular micro-hitches and sensor micro-jitters:
        Alternates between smooth intervals (250-500ms) and stutter hitches (120-450ms).
        """
        ensure_interactive_desktop()
        while not self._stop_event.is_set():
            # If currently in window-transition freeze, let it handle the cursor
            if self._in_window_freeze.is_set():
                if self._stop_event.wait(timeout=0.1):
                    break
                continue

            # Free motion period (250-500 ms)
            free_time = random.uniform(0.25, 0.50)
            if self._stop_event.wait(timeout=free_time):
                break

            # Micro-hitch period: 80% micro-stutters (120-300ms), 20% heavy lockups (450-700ms)
            if not self._in_window_freeze.is_set():
                if random.random() < 0.20:
                    hitch_duration = random.uniform(0.45, 0.70)
                else:
                    hitch_duration = random.uniform(0.12, 0.30)

                if sys.platform == "win32":
                    try:
                        pt = POINT()
                        _user32.GetCursorPos(ctypes.byref(pt))
                        rect = RECT(pt.x, pt.y, pt.x + 1, pt.y + 1)
                        _user32.ClipCursor(ctypes.byref(rect))

                        # 40% chance of micro-jitter (simulates hardware stutter / dropped mouse packets)
                        if random.random() < 0.40:
                            jx = pt.x + random.randint(-3, 3)
                            jy = pt.y + random.randint(-3, 3)
                            _user32.SetCursorPos(jx, jy)
                    except Exception as exc:
                        logger.debug("Mouse hitch error: %s", exc)

                self._stop_event.wait(timeout=hitch_duration)
                self._release_clip()

        self._release_clip()

    # -------------------------------------------------------------
    # 3. Delayed Keystroke Replay Worker
    # -------------------------------------------------------------
    def _key_replay_loop(self) -> None:
        """
        Consumes delayed keystrokes from priority queue and injects them
        using keybd_event once their scheduled delivery time arrives.
        """
        ensure_interactive_desktop()
        while not self._stop_event.is_set():
            try:
                target_time, vk_code, scan_code, flags = self._delay_queue.get(timeout=0.04)
            except queue.Empty:
                continue

            # Wait until target replay time
            delay_remaining = target_time - time.time()
            if delay_remaining > 0:
                if self._stop_event.wait(timeout=delay_remaining):
                    break

            if self._stop_event.is_set():
                break

            # Replay keystroke with INJECTED bit automatically set by OS
            if sys.platform == "win32":
                try:
                    event_flags = 0
                    if flags & LLKHF_UP:
                        event_flags |= KEYEVENTF_KEYUP
                    if flags & LLKHF_EXTENDED:
                        event_flags |= KEYEVENTF_EXTENDEDKEY

                    _user32.keybd_event(vk_code, scan_code, event_flags, 0)
                except Exception as exc:
                    logger.debug("Key replay injection error: %s", exc)

    # -------------------------------------------------------------
    # 4. Low-Level Keyboard Hook
    # -------------------------------------------------------------
    def _ll_keyboard_callback(self, nCode: int, wParam: int, lParam: int) -> int:
        """
        Hook procedure called on physical keydown/keyup events.
        Simulates authentic system freeze: keystrokes freeze for a batch window (400-800ms),
        then burst out onto the screen in rapid succession, with occasional buffer overflow beeps.
        """
        if nCode >= 0 and sys.platform == "win32":
            try:
                kbd = ctypes.cast(lParam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents

                # 1. If key was injected by our replayer (LLKHF_INJECTED = 0x10), let it pass
                if kbd.flags & LLKHF_INJECTED:
                    return _user32.CallNextHookEx(None, nCode, wParam, lParam)

                # 2. Safety pass-through: Escape key passes instantly
                if kbd.vkCode == VK_ESCAPE:
                    return _user32.CallNextHookEx(None, nCode, wParam, lParam)

                # 3. Intercept standard key events
                if wParam in (WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP):
                    now = time.time()
                    with self._burst_lock:
                        if now > self._next_burst_release:
                            # Start a new freeze batch window (400-800ms)
                            self._next_burst_release = now + random.uniform(0.40, 0.80)
                            self._burst_count = 0
                            scheduled_time = self._next_burst_release
                        else:
                            # Subsequent keys queue up and burst out right after
                            self._burst_count += 1
                            scheduled_time = self._next_burst_release + (self._burst_count * 0.035)

                    # Classic keyboard buffer warning sound on frantic typing
                    if self._burst_count > 4 and random.random() < 0.35:
                        try:
                            _user32.MessageBeep(0)
                        except Exception:
                            pass

                    self._delay_queue.put((
                        scheduled_time,
                        int(kbd.vkCode),
                        int(kbd.scanCode),
                        int(kbd.flags),
                    ))
                    # Suppress immediate key delivery to simulate severe input lag
                    return 1
            except Exception as exc:
                logger.debug("Keyboard hook processing error: %s", exc)

        return _user32.CallNextHookEx(None, nCode, wParam, lParam)

    def _keyboard_hook_loop(self, ready_event: threading.Event) -> None:
        """
        Installs WH_KEYBOARD_LL hook on interactive desktop and runs standard Win32 message pump.
        """
        global _HOOKPROC
        if sys.platform != "win32":
            ready_event.set()
            return

        ensure_interactive_desktop()
        self._hook_thread_id = _kernel32.GetCurrentThreadId()

        # Initialize message queue for this thread
        msg = wintypes.MSG()
        _user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)

        self._c_hook_proc = _HOOKPROC(self._ll_keyboard_callback)
        h_mod = _kernel32.GetModuleHandleW(None)
        self._hook_handle = _user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._c_hook_proc, h_mod, 0)

        if not self._hook_handle:
            logger.warning(
                "WH_KEYBOARD_LL installation failed (error %d). Typing lag disabled.",
                ctypes.GetLastError(),
            )
        else:
            logger.info("WH_KEYBOARD_LL installed successfully. 250-450ms typing lag active.")

        ready_event.set()

        try:
            while not self._stop_event.is_set():
                res = _user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if res <= 0:  # WM_QUIT or error
                    break
                _user32.TranslateMessage(ctypes.byref(msg))
                _user32.DispatchMessageW(ctypes.byref(msg))
        except Exception as exc:
            logger.debug("Keyboard hook message loop error: %s", exc)
        finally:
            if self._hook_handle:
                _user32.UnhookWindowsHookEx(self._hook_handle)
                self._hook_handle = None


_instance = FakeLagService(watchdog_timeout=180.0)


def start_fake_lag(duration: Optional[float] = None) -> bool:
    """Activates fake lag effect (typing delay, window switch freeze, mouse stutter)."""
    return _instance.start(duration=duration)


def stop_fake_lag() -> bool:
    """Deactivates fake lag effect and restores normal PC responsiveness."""
    return _instance.stop()


def is_lag_active() -> bool:
    """Checks if fake lag is active."""
    return _instance.is_active()


def get_lag_service() -> FakeLagService:
    """Returns singleton instance for testing and advanced controls."""
    return _instance
