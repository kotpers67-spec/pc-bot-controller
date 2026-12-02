\
\
\
\
\
from __future__ import annotations
import asyncio
import ctypes
from ctypes import wintypes
import logging
import sys
import threading
from typing import Any, Callable, Optional
logger = logging.getLogger(__name__)
WINSTA_ALL_ACCESS = 0xF037F
DESKTOP_ALL = 0x01FF
class STARTUPINFOW(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("lpReserved", wintypes.LPWSTR),
        ("lpDesktop", wintypes.LPWSTR),
        ("lpTitle", wintypes.LPWSTR),
        ("dwX", wintypes.DWORD),
        ("dwY", wintypes.DWORD),
        ("dwXSize", wintypes.DWORD),
        ("dwYSize", wintypes.DWORD),
        ("dwXCountChars", wintypes.DWORD),
        ("dwYCountChars", wintypes.DWORD),
        ("dwFillAttribute", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("wShowWindow", wintypes.WORD),
        ("cbReserved2", wintypes.WORD),
        ("lpReserved2", ctypes.c_char_p),
        ("hStdInput", wintypes.HANDLE),
        ("hStdOutput", wintypes.HANDLE),
        ("hStdError", wintypes.HANDLE),
    ]
class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("hProcess", wintypes.HANDLE),
        ("hThread", wintypes.HANDLE),
        ("dwProcessId", wintypes.DWORD),
        ("dwThreadId", wintypes.DWORD),
    ]
_thread_local = threading.local()
def _is_winsta0_current(user32: Any) -> bool:
    try:
        hwinsta = user32.GetProcessWindowStation()
        if not hwinsta:
            return False
        buf = ctypes.create_unicode_buffer(256)
        needed = wintypes.DWORD()
        if user32.GetUserObjectInformationW(hwinsta, 2, buf, 512, ctypes.byref(needed)):
            return buf.value.lower() == "winsta0"
    except Exception:
        pass
    return False
def _is_default_desktop_current(user32: Any, kernel32: Any) -> bool:
    try:
        cur_desk = user32.GetThreadDesktop(kernel32.GetCurrentThreadId())
        if not cur_desk:
            return False
        buf = ctypes.create_unicode_buffer(256)
        needed = wintypes.DWORD()
        if user32.GetUserObjectInformationW(cur_desk, 2, buf, 512, ctypes.byref(needed)):
            return buf.value.lower() == "default"
    except Exception:
        pass
    return False
def ensure_interactive_desktop() -> bool:
\
\
\
\
\
\
    if sys.platform != "win32":
        return False
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        user32.GetProcessWindowStation.argtypes = []
        user32.GetProcessWindowStation.restype = wintypes.HANDLE
        user32.OpenWindowStationW.argtypes = [wintypes.LPCWSTR, wintypes.BOOL, wintypes.DWORD]
        user32.OpenWindowStationW.restype = wintypes.HANDLE
        user32.SetProcessWindowStation.argtypes = [wintypes.HANDLE]
        user32.SetProcessWindowStation.restype = wintypes.BOOL
        user32.CloseWindowStation.argtypes = [wintypes.HANDLE]
        user32.CloseWindowStation.restype = wintypes.BOOL
        user32.GetThreadDesktop.argtypes = [wintypes.DWORD]
        user32.GetThreadDesktop.restype = wintypes.HANDLE
        user32.OpenDesktopW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        user32.OpenDesktopW.restype = wintypes.HANDLE
        user32.SetThreadDesktop.argtypes = [wintypes.HANDLE]
        user32.SetThreadDesktop.restype = wintypes.BOOL
        user32.CloseDesktop.argtypes = [wintypes.HANDLE]
        user32.CloseDesktop.restype = wintypes.BOOL
        user32.GetUserObjectInformationW.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            wintypes.LPVOID,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
        ]
        user32.GetUserObjectInformationW.restype = wintypes.BOOL
        if not _is_winsta0_current(user32):
            hwinsta = user32.OpenWindowStationW("WinSta0", False, WINSTA_ALL_ACCESS)
            if hwinsta:
                if not user32.SetProcessWindowStation(hwinsta):
                    user32.CloseWindowStation(hwinsta)
                    logger.debug("SetProcessWindowStation failed")
            else:
                logger.debug("OpenWindowStationW('WinSta0') returned null handle")
        if _is_default_desktop_current(user32, kernel32):
            return True
        hdesk = user32.OpenDesktopW("Default", 0, False, DESKTOP_ALL)
        if hdesk:
            success = bool(user32.SetThreadDesktop(hdesk))
            if not success:
                err = ctypes.GetLastError()
                logger.debug("SetThreadDesktop('Default') failed with error %d", err)
                user32.CloseDesktop(hdesk)
                return False
            _thread_local.hdesk = hdesk
            return True
        else:
            err = ctypes.GetLastError()
            logger.debug("OpenDesktopW('Default') returned null handle with error %d", err)
            return False
    except Exception as exc:
        logger.debug("Exception during ensure_interactive_desktop: %s", exc)
        return False
def run_in_desktop_thread(func: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
\
\
\
\
\
\
    if threading.current_thread().name == "DesktopWorkerThread":
        return func(*args, **kwargs)
    result = None
    exception = None
    def _worker():
        nonlocal result, exception
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        orig_desk = None
        try:
            orig_desk = user32.GetThreadDesktop(kernel32.GetCurrentThreadId())
        except Exception:
            pass
        ensure_interactive_desktop()
        try:
            result = func(*args, **kwargs)
        except Exception as exc:
            exception = exc
        finally:
            hdesk = getattr(_thread_local, "hdesk", None)
            if hdesk:
                _thread_local.hdesk = None
                try:
                    if orig_desk and orig_desk != hdesk:
                        user32.SetThreadDesktop(orig_desk)
                    user32.CloseDesktop(hdesk)
                except Exception as exc:
                    logger.debug("Failed to clean up worker thread desktop: %s", exc)
    t = threading.Thread(target=_worker, name="DesktopWorkerThread")
    t.start()
    t.join()
    if exception is not None:
        raise exception
    return result
async def run_in_desktop_thread_async(func: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
\
\
    return await asyncio.to_thread(run_in_desktop_thread, func, *args, **kwargs)
def launch_process_on_interactive_desktop(command_line: str, creation_flags: int = 0) -> int:
\
\
\
\
\
    if sys.platform != "win32":
        return 0
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateProcessW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.LPWSTR,
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.BOOL,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.LPCWSTR,
        ctypes.POINTER(STARTUPINFOW),
        ctypes.POINTER(PROCESS_INFORMATION),
    ]
    kernel32.CreateProcessW.restype = wintypes.BOOL
    si = STARTUPINFOW()
    si.cb = ctypes.sizeof(STARTUPINFOW)
    si.lpDesktop = "WinSta0\\Default"
    pi = PROCESS_INFORMATION()
    cmd_buf = ctypes.create_unicode_buffer(command_line)
    success = kernel32.CreateProcessW(
        None,
        cmd_buf,
        None,
        None,
        False,
        creation_flags,
        None,
        None,
        ctypes.byref(si),
        ctypes.byref(pi),
    )
    if success:
        pid = pi.dwProcessId
        if pi.hThread:
            kernel32.CloseHandle(pi.hThread)
        if pi.hProcess:
            kernel32.CloseHandle(pi.hProcess)
        logger.info("Launched process on WinSta0\\Default with PID %d: %s", pid, command_line)
        return pid
    else:
        err = ctypes.GetLastError()
        logger.error("CreateProcessW with lpDesktop failed with error %d: %s", err, command_line)
        return 0
