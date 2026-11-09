"""
Windows System & Hardware Service.
Manages audio volume (pycaw), display power (SC_MONITORPOWER), system power,
Windows workstation lock, and mouse/keyboard input blocking with safety timer.
Includes non-admin fallback via ClipCursor and low-level input hooks.
"""

from __future__ import annotations

import ctypes
from ctypes import POINTER, cast, wintypes
import logging
import subprocess
import threading
import time
from typing import Optional

import comtypes
from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume

from services.desktop_utils import ensure_interactive_desktop, run_in_desktop_thread

logger = logging.getLogger(__name__)

# Win32 API functions & types setup
_user32 = ctypes.windll.user32
_kernel32 = ctypes.windll.kernel32

_kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
_kernel32.GetModuleHandleW.restype = wintypes.HMODULE


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


_HOOKPROC = ctypes.WINFUNCTYPE(
    ctypes.c_ssize_t, ctypes.c_int, ctypes.c_size_t, ctypes.c_ssize_t
)

_user32.ClipCursor.argtypes = [ctypes.c_void_p]
_user32.ClipCursor.restype = ctypes.c_bool

_user32.SetWindowsHookExW.argtypes = [
    ctypes.c_int,
    _HOOKPROC,
    ctypes.c_void_p,
    ctypes.c_uint32,
]
_user32.SetWindowsHookExW.restype = ctypes.c_void_p

_user32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
_user32.UnhookWindowsHookEx.restype = ctypes.c_bool

_user32.CallNextHookEx.argtypes = [
    ctypes.c_void_p,
    ctypes.c_int,
    ctypes.c_size_t,
    ctypes.c_ssize_t,
]
_user32.CallNextHookEx.restype = ctypes.c_ssize_t

_user32.PostThreadMessageW.argtypes = [
    ctypes.c_uint32,
    ctypes.c_uint,
    ctypes.c_size_t,
    ctypes.c_ssize_t,
]
_user32.PostThreadMessageW.restype = ctypes.c_bool

_user32.SendMessageW.argtypes = [
    ctypes.c_void_p,
    ctypes.c_uint,
    ctypes.c_size_t,
    ctypes.c_ssize_t,
]
_user32.SendMessageW.restype = ctypes.c_ssize_t

# Lock state tracking
_input_locked: bool = False
_unlock_timer: Optional[threading.Timer] = None
_lock_mutex = threading.Lock()

# Non-admin fallback hook tracking
_fallback_active: bool = False
_hook_thread: Optional[threading.Thread] = None
_hook_thread_id: Optional[int] = None
_hook_kb: Optional[ctypes.c_void_p] = None
_hook_ms: Optional[ctypes.c_void_p] = None
_c_kb_proc: Optional[_HOOKPROC] = None
_c_ms_proc: Optional[_HOOKPROC] = None


def _ll_keyboard_proc(nCode: int, wParam: int, lParam: int) -> int:
    if nCode >= 0:
        return 1  # Discard keyboard input
    return _user32.CallNextHookEx(None, nCode, wParam, lParam)


def _ll_mouse_proc(nCode: int, wParam: int, lParam: int) -> int:
    if nCode >= 0:
        return 1  # Discard mouse input
    return _user32.CallNextHookEx(None, nCode, wParam, lParam)


def _hook_message_loop(ready_event: threading.Event) -> None:
    global _hook_thread_id, _hook_kb, _hook_ms
    ensure_interactive_desktop()
    _hook_thread_id = _kernel32.GetCurrentThreadId()

    # Force message queue initialization for this thread
    msg = wintypes.MSG()
    _user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)

    h_mod = _kernel32.GetModuleHandleW(None)
    # 13 = WH_KEYBOARD_LL, 14 = WH_MOUSE_LL
    _hook_kb = _user32.SetWindowsHookExW(13, _c_kb_proc, h_mod, 0)
    _hook_ms = _user32.SetWindowsHookExW(14, _c_ms_proc, h_mod, 0)

    if not _hook_kb or not _hook_ms:
        logger.warning(
            "SetWindowsHookExW result: kb=%s, ms=%s (GetLastError=%d)",
            _hook_kb,
            _hook_ms,
            ctypes.GetLastError(),
        )

    # Re-enforce ClipCursor every 100ms via WM_TIMER
    timer_id = _user32.SetTimer(None, 0, 100, None)
    clip_rect = RECT(0, 0, 1, 1)

    ready_event.set()

    try:
        while _fallback_active and _user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == 0x0113:  # WM_TIMER
                _user32.ClipCursor(ctypes.byref(clip_rect))
            _user32.TranslateMessage(ctypes.byref(msg))
            _user32.DispatchMessageW(ctypes.byref(msg))
    except Exception as exc:
        logger.error("Error in input lock message loop: %s", exc)
    finally:
        if timer_id:
            _user32.KillTimer(None, timer_id)
        if _hook_kb:
            _user32.UnhookWindowsHookEx(_hook_kb)
            _hook_kb = None
        if _hook_ms:
            _user32.UnhookWindowsHookEx(_hook_ms)
            _hook_ms = None
        _user32.ClipCursor(None)


def _start_fallback_lock() -> None:
    global _fallback_active, _hook_thread, _c_kb_proc, _c_ms_proc
    if _fallback_active:
        return

    _fallback_active = True
    ensure_interactive_desktop()

    # Immediate cursor clip to (0, 0, 1, 1)
    clip_rect = RECT(0, 0, 1, 1)
    _user32.ClipCursor(ctypes.byref(clip_rect))

    if _c_kb_proc is None:
        _c_kb_proc = _HOOKPROC(_ll_keyboard_proc)
    if _c_ms_proc is None:
        _c_ms_proc = _HOOKPROC(_ll_mouse_proc)

    ready_event = threading.Event()
    _hook_thread = threading.Thread(
        target=_hook_message_loop, args=(ready_event,), daemon=True
    )
    _hook_thread.start()
    ready_event.wait(timeout=2.0)


def _stop_fallback_lock() -> None:
    global _fallback_active, _hook_thread, _hook_thread_id
    if not _fallback_active:
        _user32.ClipCursor(None)
        return

    _fallback_active = False
    _user32.ClipCursor(None)

    if _hook_thread_id:
        _user32.PostThreadMessageW(_hook_thread_id, 0x0012, 0, 0)  # WM_QUIT = 0x0012

    if _hook_thread and _hook_thread.is_alive():
        _hook_thread.join(timeout=1.0)

    _hook_thread = None
    _hook_thread_id = None


# ---------------------------------------------------------
# 1. Windows Core Audio (pycaw)
# ---------------------------------------------------------

def _get_endpoint_volume() -> Optional[IAudioEndpointVolume]:
    """Retrieves the default audio render endpoint volume interface safely."""
    try:
        try:
            comtypes.CoInitialize()
        except (WindowsError, OSError):
            pass

        speakers = AudioUtilities.GetSpeakers()
        if not speakers:
            logger.warning("No default audio output device found.")
            return None

        if hasattr(speakers, "EndpointVolume"):
            return speakers.EndpointVolume

        if hasattr(speakers, "Activate"):
            interface = speakers.Activate(
                IAudioEndpointVolume._iid_, comtypes.CLSCTX_ALL, None
            )
            return cast(interface, POINTER(IAudioEndpointVolume))

        if hasattr(speakers, "_dev") and hasattr(speakers._dev, "Activate"):
            interface = speakers._dev.Activate(
                IAudioEndpointVolume._iid_, comtypes.CLSCTX_ALL, None
            )
            return cast(interface, POINTER(IAudioEndpointVolume))

        return None
    except Exception as exc:
        logger.error("Failed to access Windows Core Audio interface: %s", exc)
        return None


def get_volume() -> int:
    """Returns the current master volume percentage (0 - 100)."""
    endpoint = _get_endpoint_volume()
    if not endpoint:
        return 0
    try:
        scalar = endpoint.GetMasterVolumeLevelScalar()
        return int(round(scalar * 100))
    except Exception as exc:
        logger.error("Error reading master volume: %s", exc)
        return 0


def set_volume(level: int) -> int:
    """
    Sets the master volume percentage (clamped between 0 and 100).
    Returns the applied volume level.
    """
    clamped = max(0, min(100, int(level)))
    endpoint = _get_endpoint_volume()
    if endpoint:
        try:
            endpoint.SetMasterVolumeLevelScalar(clamped / 100.0, None)
        except Exception as exc:
            logger.error("Error setting volume to %d%%: %s", clamped, exc)
    return clamped


def is_muted() -> bool:
    """Returns True if the system master audio is muted."""
    endpoint = _get_endpoint_volume()
    if not endpoint:
        return False
    try:
        return bool(endpoint.GetMute())
    except Exception as exc:
        logger.error("Error getting mute state: %s", exc)
        return False


def set_mute(mute: bool) -> bool:
    """Sets the system master audio mute state."""
    endpoint = _get_endpoint_volume()
    if endpoint:
        try:
            endpoint.SetMute(int(bool(mute)), None)
            return True
        except Exception as exc:
            logger.error("Error setting mute state: %s", exc)
    return False


def toggle_mute() -> bool:
    """Toggles mute state and returns the new state (True = muted)."""
    target_state = not is_muted()
    set_mute(target_state)
    return target_state


# ---------------------------------------------------------
# 2. Display & Power Management
# ---------------------------------------------------------

def turn_off_display() -> bool:
    """
    Puts the display monitors into low-power sleep mode without locking the session.
    Uses Win32 SendMessage with SC_MONITORPOWER (2 = power off) via run_in_desktop_thread.
    """
    def _do():
        _user32.SendMessageW(0xFFFF, 0x0112, 0xF170, 2)
        return True

    try:
        return bool(run_in_desktop_thread(_do))
    except Exception as exc:
        logger.error("Failed to turn off display: %s", exc)
        return False


def turn_on_display() -> bool:
    """
    Wakes up display monitors from sleep/DPMS power-saving mode.
    Sends SC_MONITORPOWER with -1 and simulates subtle mouse & keyboard nudge via run_in_desktop_thread.
    """
    def _do():
        # HWND_BROADCAST = 0xFFFF, WM_SYSCOMMAND = 0x0112, SC_MONITORPOWER = 0xF170, -1 = ON
        _user32.SendMessageW(0xFFFF, 0x0112, 0xF170, -1)

        # Subtle mouse nudge to physically trigger DPMS wake-up
        _user32.mouse_event(0x0001, 1, 1, 0, 0)
        _user32.mouse_event(0x0001, -1, -1, 0, 0)

        # Tap VK_SHIFT (0x10) key down and up
        VK_SHIFT = 0x10
        KEYEVENTF_KEYUP = 0x0002
        _user32.keybd_event(VK_SHIFT, 0, 0, 0)
        _user32.keybd_event(VK_SHIFT, 0, KEYEVENTF_KEYUP, 0)
        return True

    try:
        res = bool(run_in_desktop_thread(_do))
        logger.info("Display wake-up command sent successfully.")
        return res
    except Exception as exc:
        logger.error("Failed to turn on display: %s", exc)
        return False


def lock_workstation() -> bool:
    """Locks the Windows workstation (equivalent to Win + L)."""
    try:
        return bool(_user32.LockWorkStation())
    except Exception as exc:
        logger.error("Failed to lock workstation: %s", exc)
        return False


def sleep_pc() -> bool:
    """Puts the computer into sleep/standby mode."""
    try:
        return bool(ctypes.windll.PowrProf.SetSuspendState(0, 1, 0))
    except Exception as exc:
        logger.error("Failed to enter sleep mode: %s", exc)
        return False


def shutdown_pc() -> None:
    """Initiates an immediate Windows shutdown."""
    logger.warning("Initiating immediate system shutdown (/s /t 0)")
    subprocess.run(["shutdown", "/s", "/t", "0"], check=False)


def reboot_pc() -> None:
    """Initiates an immediate Windows reboot."""
    logger.warning("Initiating immediate system reboot (/r /t 0)")
    subprocess.run(["shutdown", "/r", "/t", "0"], check=False)


# ---------------------------------------------------------
# 3. Mouse & Keyboard Input Locking
# ---------------------------------------------------------

def lock_input(duration: int = 300) -> bool:
    """
    Blocks mouse and keyboard input.
    Uses Win32 BlockInput if running with administrator rights, or falls back to
    ClipCursor + low-level mouse and keyboard hooks if running as a standard user.
    Includes an automatic watchdog safety timer that unlocks after `duration` seconds.
    """
    global _input_locked, _unlock_timer
    with _lock_mutex:
        if _unlock_timer:
            _unlock_timer.cancel()
            _unlock_timer = None

        res = bool(_user32.BlockInput(True))
        if res:
            _input_locked = True
            logger.info("Native BlockInput succeeded. Safety auto-unlock in %d s.", duration)
        else:
            err = ctypes.GetLastError()
            logger.info(
                "BlockInput returned False (error code %d). Activating non-admin fallback (ClipCursor + LL hooks).",
                err,
            )
            _start_fallback_lock()
            _input_locked = True
            logger.info("Non-admin input lock active. Safety auto-unlock in %d s.", duration)

        if duration > 0:
            _unlock_timer = threading.Timer(duration, unlock_input)
            _unlock_timer.daemon = True
            _unlock_timer.start()

        return True


def unlock_input() -> bool:
    """Unblocks mouse and keyboard input and resets watchdog timer."""
    global _input_locked, _unlock_timer
    with _lock_mutex:
        if _unlock_timer:
            _unlock_timer.cancel()
            _unlock_timer = None

        _stop_fallback_lock()
        _user32.BlockInput(False)

        _input_locked = False
        logger.info("Input unlocked successfully.")
        return True


def is_input_locked() -> bool:
    """Returns True if input is currently locked."""
    return _input_locked
