\
\
\
\
\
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
_input_locked: bool = False
_unlock_timer: Optional[threading.Timer] = None
_lock_mutex = threading.Lock()
_fallback_active: bool = False
_hook_thread: Optional[threading.Thread] = None
_hook_thread_id: Optional[int] = None
_hook_kb: Optional[ctypes.c_void_p] = None
_hook_ms: Optional[ctypes.c_void_p] = None
_c_kb_proc: Optional[_HOOKPROC] = None
_c_ms_proc: Optional[_HOOKPROC] = None
def _ll_keyboard_proc(nCode: int, wParam: int, lParam: int) -> int:
    if nCode >= 0:
        return 1                          
    return _user32.CallNextHookEx(None, nCode, wParam, lParam)
def _ll_mouse_proc(nCode: int, wParam: int, lParam: int) -> int:
    if nCode >= 0:
        return 1                       
    return _user32.CallNextHookEx(None, nCode, wParam, lParam)
def _hook_message_loop(ready_event: threading.Event) -> None:
    global _hook_thread_id, _hook_kb, _hook_ms
    ensure_interactive_desktop()
    _hook_thread_id = _kernel32.GetCurrentThreadId()
    msg = wintypes.MSG()
    _user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)
    h_mod = _kernel32.GetModuleHandleW(None)
    _hook_kb = _user32.SetWindowsHookExW(13, _c_kb_proc, h_mod, 0)
    _hook_ms = _user32.SetWindowsHookExW(14, _c_ms_proc, h_mod, 0)
    if not _hook_kb or not _hook_ms:
        logger.warning(
            "SetWindowsHookExW result: kb=%s, ms=%s (GetLastError=%d)",
            _hook_kb,
            _hook_ms,
            ctypes.GetLastError(),
        )
    timer_id = _user32.SetTimer(None, 0, 100, None)
    clip_rect = RECT(0, 0, 1, 1)
    ready_event.set()
    try:
        while _fallback_active and _user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == 0x0113:            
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
        _user32.PostThreadMessageW(_hook_thread_id, 0x0012, 0, 0)                    
    if _hook_thread and _hook_thread.is_alive():
        _hook_thread.join(timeout=1.0)
    _hook_thread = None
    _hook_thread_id = None
def _get_endpoint_volume() -> Optional[IAudioEndpointVolume]:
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
\
\
\
    clamped = max(0, min(100, int(level)))
    endpoint = _get_endpoint_volume()
    if endpoint:
        try:
            endpoint.SetMasterVolumeLevelScalar(clamped / 100.0, None)
        except Exception as exc:
            logger.error("Error setting volume to %d%%: %s", clamped, exc)
    return clamped
def is_muted() -> bool:
    endpoint = _get_endpoint_volume()
    if not endpoint:
        return False
    try:
        return bool(endpoint.GetMute())
    except Exception as exc:
        logger.error("Error getting mute state: %s", exc)
        return False
def set_mute(mute: bool) -> bool:
    endpoint = _get_endpoint_volume()
    if endpoint:
        try:
            endpoint.SetMute(int(bool(mute)), None)
            return True
        except Exception as exc:
            logger.error("Error setting mute state: %s", exc)
    return False
def toggle_mute() -> bool:
    target_state = not is_muted()
    set_mute(target_state)
    return target_state
def notify_esp32_light(command: str) -> bool:
    try:
        import socket
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.4)
            s.connect(("127.0.0.1", 28132))
            s.sendall(f"{command.strip().upper()}\n".encode("ascii"))
            return True
    except Exception as exc:
        logger.debug("ESP32 light sync notification '%s' skipped: %s", command, exc)
        return False
_guard_stop: Optional[threading.Event] = None
_guard_thread: Optional[threading.Thread] = None
_guard_apply_lock = threading.Lock()
_last_command = "OFF"                                            
GUARD_POLL_SECONDS = 1.0
GUARD_WAKE_CONFIRM_TICKS = 3
GUARD_MAX_REOFF = 6
def _foreground_handle() -> int:
    try:
        return int(_user32.GetForegroundWindow() or 0)
    except Exception:
        return 0
def _current_shell_window() -> int:
    try:
        return int(_user32.FindWindowW("Shell_TrayWnd", None) or 0)
    except Exception:
        return 0
def _apply_monitor(state: str) -> bool:
    flag = 2 if state == "off" else -1
    def _do():
        _user32.SendMessageW(0xFFFF, 0x0112, 0xF170, flag)
        return True
    with _guard_apply_lock:
        try:
            return bool(run_in_desktop_thread(_do))
        except Exception as exc:
            logger.debug("SC_MONITORPOWER %s failed: %s", state, exc)
            return False
def is_display_guard_active() -> bool:
    return _guard_stop is not None and not _guard_stop.is_set()
def stop_display_guard() -> None:
    global _guard_stop, _guard_thread
    stop = _guard_stop
    if stop is not None:
        stop.set()
    thread = _guard_thread
    if thread is not None and thread.is_alive() and thread is not threading.current_thread():
        thread.join(timeout=1.5)
    _guard_stop = None
    _guard_thread = None
def _guard_loop(stop: threading.Event) -> None:
\
\
\
\
\
\
\
\
\
\
\
\
\
\
\
\
    reoff_count = 0
    dark = True                                                     
    since_wake = 0
    logger.info("Display guard active: monitor will be re-darkened if it wakes on its own")
    while not stop.is_set():
        try:
            if _foreground_handle() == 0:
                dark = True
                since_wake = 0
            else:
                since_wake += 1
                if since_wake >= GUARD_WAKE_CONFIRM_TICKS and dark:
                    logger.info("Display guard: console woke up on its own -> darkening again")
                    _apply_monitor("off")
                    dark = True
                    reoff_count += 1
                    if reoff_count > GUARD_MAX_REOFF:
                        logger.warning(
                            "Display guard: monitor keeps waking (%d times), giving up so it does not fight the user",
                            reoff_count - 1,
                        )
                        break
        except Exception as exc:
            logger.debug("Display guard iteration failed: %s", exc)
        stop.wait(GUARD_POLL_SECONDS)
    logger.info("Display guard released")
def start_display_guard() -> None:
    global _guard_stop, _guard_thread
    if _guard_thread is not None and _guard_thread.is_alive():
        return
    _guard_stop = threading.Event()
    _guard_thread = threading.Thread(
        target=_guard_loop,
        args=(_guard_stop,),
        name="DisplayGuard",
        daemon=True,
    )
    _guard_thread.start()
def turn_off_display(guard: bool = True) -> bool:
\
\
\
\
\
    global _last_command
    _last_command = "OFF"
    notify_esp32_light("OFF")
    ok = _apply_monitor("off")
    if ok and guard:
        start_display_guard()
    return ok
def turn_on_display() -> bool:
\
\
\
\
    global _last_command
    _last_command = "ON"
    stop_display_guard()
    notify_esp32_light("ON")
    return _apply_monitor("on")
def lock_workstation() -> bool:
    try:
        return bool(_user32.LockWorkStation())
    except Exception as exc:
        logger.error("Failed to lock workstation: %s", exc)
        return False
def sleep_pc() -> bool:
    try:
        return bool(ctypes.windll.PowrProf.SetSuspendState(0, 1, 0))
    except Exception as exc:
        logger.error("Failed to enter sleep mode: %s", exc)
        return False
def shutdown_pc() -> None:
    logger.warning("Initiating immediate system shutdown (/s /t 0)")
    subprocess.run(
        ["shutdown", "/s", "/t", "0"],
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
    )
def reboot_pc() -> None:
    logger.warning("Initiating immediate system reboot (/r /t 0)")
    subprocess.run(
        ["shutdown", "/r", "/t", "0"],
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
    )
def lock_input(duration: int = 300) -> bool:
\
\
\
\
\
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
    return _input_locked
