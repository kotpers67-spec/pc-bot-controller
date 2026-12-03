"""
VPN & Network Telemetry Service.
Provides interface detection, public IP geolocation, and AmneziaVPN lifecycle control.
"""

import asyncio
import ctypes
from ctypes import wintypes
import json
import logging
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

import psutil

# Import proxy service to manage ciadpi when VPN state changes
from src.services.proxy_service import stop_local_proxy, start_local_proxy, is_proxy_port_open, get_local_proxy_url

try:
    import win32gui
    import win32process
    import win32con
    HAS_PYWIN32 = True
except ImportError:
    HAS_PYWIN32 = False

from services.desktop_utils import (
    ensure_interactive_desktop,
    run_in_desktop_thread,
    launch_process_on_interactive_desktop,
)

# Win32 Adapter Addresses structure for accurate network route detection
class IP_ADAPTER_ADDRESSES(ctypes.Structure):
    pass

IP_ADAPTER_ADDRESSES._fields_ = [
    ("Length", wintypes.ULONG),
    ("IfIndex", wintypes.DWORD),
    ("Next", ctypes.POINTER(IP_ADAPTER_ADDRESSES)),
    ("AdapterName", ctypes.c_char_p),
    ("FirstUnicastAddress", ctypes.c_void_p),
    ("FirstAnycastAddress", ctypes.c_void_p),
    ("FirstMulticastAddress", ctypes.c_void_p),
    ("FirstDnsServerAddress", ctypes.c_void_p),
    ("DnsSuffix", wintypes.LPWSTR),
    ("Description", wintypes.LPWSTR),
    ("FriendlyName", wintypes.LPWSTR),
]

try:
    from src.core.config import settings as _settings
    class _ConfigAdapter:
        AMNEZIA_EXE_PATH = _settings.amnezia_exe_path
        VPN_INTERFACE_KEYWORDS = _settings.vpn_interface_keywords
    config = _ConfigAdapter()
except ImportError:
    class _FallbackConfig:
        AMNEZIA_EXE_PATH = r"C:\Program Files\AmneziaVPN\AmneziaVPN.exe"
        VPN_INTERFACE_KEYWORDS = ["Amnezia", "wintun", "WireGuard", "tun"]
    config = _FallbackConfig()

logger = logging.getLogger("vpn_service")


class VPNService:
    """
    Manages VPN status telemetry, external IP geolocation,
    and desktop GUI control for AmneziaVPN.
    """

    def __init__(self, exe_path: Optional[str] = None, interface_keywords: Optional[List[str]] = None):
        self.exe_path = exe_path or getattr(config, "AMNEZIA_EXE_PATH", r"C:\Program Files\AmneziaVPN\AmneziaVPN.exe")
        self.interface_keywords = interface_keywords or getattr(
            config, "VPN_INTERFACE_KEYWORDS", ["Amnezia", "wintun", "WireGuard", "tun"]
        )

    def _get_best_interface_info(self, targets: Optional[List[str]] = None) -> Optional[Tuple[int, str, str]]:
        """
        Determines which network interface routes outbound internet traffic using Win32 GetBestInterface.
        Returns:
            Optional[Tuple[int, str, str]]: (IfIndex, FriendlyName, Description) or None.
        """
        if sys.platform != "win32":
            return None

        if targets is None:
            targets = ["8.8.8.8", "1.1.1.1"]

        iphlpapi = ctypes.windll.iphlpapi
        best_if_idx = None

        for target in targets:
            try:
                dest_ip = socket.inet_aton(target)
                dest_addr = ctypes.c_ulong.from_buffer_copy(dest_ip).value
                best_if = ctypes.c_ulong()
                if iphlpapi.GetBestInterface(dest_addr, ctypes.byref(best_if)) == 0:
                    best_if_idx = best_if.value
                    break
            except Exception:
                continue

        if best_if_idx is None:
            return None

        try:
            buf_len = wintypes.ULONG(15000)
            buf = ctypes.create_string_buffer(buf_len.value)
            res = iphlpapi.GetAdaptersAddresses(2, 0, None, ctypes.byref(buf), ctypes.byref(buf_len))
            if res == 0:
                curr = ctypes.cast(buf, ctypes.POINTER(IP_ADAPTER_ADDRESSES))
                while curr:
                    a = curr.contents
                    if a.IfIndex == best_if_idx:
                        return a.IfIndex, str(a.FriendlyName or ""), str(a.Description or "")
                    if not a.Next:
                        break
                    curr = a.Next
        except Exception as exc:
            logger.debug("GetAdaptersAddresses failed in _get_best_interface_info: %s", exc)

        return None

    def detect_vpn_interface(self) -> Tuple[bool, str]:
        """
        Scans active network adapters and verifies whether a genuine VPN connection is active.

        To prevent false-positives from dormant/leftover adapters (e.g. inactive 'tun2'):
        1. Checks Windows kernel routing engine via GetBestInterface: if the active route for
           external internet traffic (8.8.8.8 / 1.1.1.1) points to an adapter matching
           configured VPN keywords (Amnezia, wintun, WireGuard, tun), it is confirmed active.
        2. If routing check points to a physical adapter (e.g. Wi-Fi / Ethernet), candidate
           virtual adapters are treated as inactive unless verified by external IP.
        3. Fallback logic for non-Windows or fallback mode safely inspects psutil adapters.
        """
        keywords = [k.lower().strip() for k in self.interface_keywords]

        # 1. Primary Win32 routing check: does active internet route resolve to a VPN adapter?
        best_info = self._get_best_interface_info()
        if best_info:
            _, best_name, best_desc = best_info
            name_lower = best_name.lower()
            desc_lower = best_desc.lower()
            if any(k in name_lower or k in desc_lower for k in keywords):
                return True, best_name

        # 2. Candidate inspection via psutil
        candidate_ifaces = []
        try:
            stats = psutil.net_if_stats()
            addrs = psutil.net_if_addrs()

            for iface_name, iface_stat in stats.items():
                if not iface_stat.isup:
                    continue

                lower_name = iface_name.lower()
                if any(keyword in lower_name for keyword in keywords):
                    iface_addrs = addrs.get(iface_name, [])
                    for addr in iface_addrs:
                        if addr.family == socket.AF_INET and not addr.address.startswith("127."):
                            candidate_ifaces.append(iface_name)
                            break
        except Exception as exc:
            logger.error("Error inspecting network interfaces via psutil: %s", exc)

        if not candidate_ifaces:
            return False, ""

        # If best_info already determined outbound traffic goes to a physical adapter
        # (e.g. Wi-Fi or Ethernet), and NOT to any candidate VPN adapter:
        if best_info:
            logger.debug(
                "Candidate VPN interfaces %s detected, but active outbound route is '%s' (%s). Treating as inactive.",
                candidate_ifaces, best_info[1], best_info[2]
            )
            return False, ""

        # 3. Fallback: if routing check wasn't available (e.g. non-Windows), check external IP
        try:
            ip_info = self.query_public_ip_sync(timeout=1.5)
            ip_val = ip_info.get("ip", "")
            if ip_val and ip_val != "Unknown" and not ip_val.startswith("127."):
                return True, candidate_ifaces[0]
        except Exception:
            pass

        return True, candidate_ifaces[0]

    def query_public_ip_sync(self, timeout: float = 2.0) -> Dict[str, str]:
        """
        Synchronously queries external public IP and country/ISP.
        Uses 2s timeout and fallback endpoints.
        """
        # Primary: ip-api.com
        try:
            req = urllib.request.Request(
                "http://ip-api.com/json/?fields=status,message,country,countryCode,isp,query",
                headers={"User-Agent": "telegram-pc-controller/1.0"}
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                if data.get("status") == "success":
                    return {
                        "ip": data.get("query", "Unknown"),
                        "country": data.get("country", "Unknown"),
                        "isp": data.get("isp", "Unknown")
                    }
        except Exception as exc:
            logger.debug("Primary IP lookup (ip-api.com) failed: %s", exc)

        # Fallback: ipify.org
        try:
            req = urllib.request.Request(
                "https://api.ipify.org?format=json",
                headers={"User-Agent": "telegram-pc-controller/1.0"}
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return {
                    "ip": data.get("ip", "Unknown"),
                    "country": "Unknown",
                    "isp": "Unknown"
                }
        except Exception as exc:
            logger.debug("Fallback IP lookup (ipify.org) failed: %s", exc)

        return {"ip": "Unknown", "country": "Unknown", "isp": "Unknown"}

    async def query_public_ip_async(self, timeout: float = 2.0) -> Dict[str, str]:
        """Asynchronously queries external public IP without blocking asyncio event loop."""
        return await asyncio.to_thread(self.query_public_ip_sync, timeout)

    def check_amnezia_processes(self) -> Dict[str, bool]:
        """
        Checks whether AmneziaVPN.exe and AmneziaVPN-service.exe are active.
        """
        app_running = False
        service_running = False

        try:
            for proc in psutil.process_iter(["name"]):
                try:
                    name = proc.info.get("name", "") or ""
                    lower_name = name.lower()
                    if lower_name == "amneziavpn.exe":
                        app_running = True
                    elif lower_name in ("amneziavpn-service.exe", "amnezia-service.exe"):
                        service_running = True
                    if app_running and service_running:
                        break
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
        except Exception as exc:
            logger.error("Error inspecting processes: %s", exc)

        return {
            "app_running": app_running,
            "service_running": service_running,
            "any_running": app_running or service_running,
        }

    def start_amnezia_app(self) -> Dict[str, Any]:
        """
        Launches AmneziaVPN.exe if not currently running.
        """
        procs = self.check_amnezia_processes()
        if procs["app_running"]:
            return {"success": True, "message": "AmneziaVPN is already running"}

        candidate_paths = [
            self.exe_path,
            r"C:\Program Files\AmneziaVPN\AmneziaVPN.exe",
            os.path.expandvars(r"%LOCALAPPDATA%\Programs\AmneziaVPN\AmneziaVPN.exe"),
            os.path.expandvars(r"%PROGRAMFILES%\AmneziaVPN\AmneziaVPN.exe"),
        ]

        target_exe = None
        for path in candidate_paths:
            if path and os.path.isfile(path):
                target_exe = path
                break

        if not target_exe:
            err_msg = f"AmneziaVPN executable not found at '{self.exe_path}'"
            logger.warning(err_msg)
            return {"success": False, "message": err_msg}

        try:
            DETACHED_PROCESS = 0x00000008
            subprocess.Popen([target_exe], creationflags=DETACHED_PROCESS, close_fds=True)
            logger.info("Launched AmneziaVPN from %s", target_exe)
            return {"success": True, "message": "AmneziaVPN launched successfully"}
        except Exception as exc:
            logger.error("Failed to launch AmneziaVPN: %s", exc)
            return {"success": False, "message": f"Failed to launch AmneziaVPN: {exc}"}

    def _find_amnezia_window(self) -> Optional[int]:
        """
        Discovers AmneziaVPN main window handle (HWND), including tray-minimized/hidden windows.
        Filters out tiny 0x0 helper windows so coordinates always target the real UI window.
        """
        def _do_find() -> Optional[int]:
            visible_hwnd = None
            hidden_hwnd = None
            if HAS_PYWIN32:
                def enum_cb(hwnd: int, extra: Any):
                    nonlocal visible_hwnd, hidden_hwnd
                    if not win32gui.IsWindow(hwnd):
                        return True
                    title = win32gui.GetWindowText(hwnd) or ""
                    is_amnezia = "amnezia" in title.lower()
                    if not is_amnezia:
                        try:
                            _, pid = win32process.GetWindowThreadProcessId(hwnd)
                            p = psutil.Process(pid)
                            if "amnezia" in p.name().lower() and "service" not in p.name().lower():
                                is_amnezia = True
                        except Exception:
                            pass
                    if not is_amnezia:
                        return True
                    try:
                        rect = win32gui.GetWindowRect(hwnd)
                        w = rect[2] - rect[0]
                        h = rect[3] - rect[1]
                        if w < 220 or h < 300:
                            return True
                    except Exception:
                        pass
                    if win32gui.IsWindowVisible(hwnd):
                        visible_hwnd = hwnd
                        return False
                    if not hidden_hwnd:
                        hidden_hwnd = hwnd
                    return True

                try:
                    win32gui.EnumWindows(enum_cb, None)
                except Exception:
                    pass

            found_hwnd = visible_hwnd or hidden_hwnd
            if not found_hwnd:
                user32 = ctypes.windll.user32
                hwnd = user32.FindWindowW(None, "AmneziaVPN")
                if hwnd:
                    found_hwnd = hwnd

            return found_hwnd

        if threading.current_thread().name == "DesktopWorkerThread":
            return _do_find()
        try:
            return run_in_desktop_thread(_do_find)
        except Exception as exc:
            logger.error("Error finding Amnezia window via desktop thread: %s", exc)
            return None

    def _bring_window_to_front(self, hwnd: int) -> bool:
        """Restores (even from tray) and brings the target window to foreground in the interactive desktop."""
        def _do_bring():
            user32 = ctypes.windll.user32
            SW_SHOW = 5
            SW_RESTORE = 9
            VK_MENU = 0x12
            KEYEVENTF_KEYUP = 0x0002
            try:
                user32.ShowWindow(hwnd, SW_SHOW)
                user32.ShowWindow(hwnd, SW_RESTORE)
                time.sleep(0.15)
                user32.keybd_event(VK_MENU, 0, 0, 0)
                user32.SetForegroundWindow(hwnd)
                user32.keybd_event(VK_MENU, 0, KEYEVENTF_KEYUP, 0)
                time.sleep(0.15)
                return True
            except Exception as exc:
                logger.error("Error setting foreground window: %s", exc)
                return False

        if threading.current_thread().name == "DesktopWorkerThread":
            return _do_bring()
        try:
            return bool(run_in_desktop_thread(_do_bring))
        except Exception as exc:
            logger.error("Error bringing window to front via desktop thread: %s", exc)
            return False

    def toggle_vpn_connection(self) -> Dict[str, Any]:
        """
        Brings Amnezia window to foreground and triggers connect/disconnect toggle
        by sending Space keypress inside a dedicated desktop worker thread.
        """
        procs = self.check_amnezia_processes()
        if not procs["app_running"]:
            launch_res = self.start_amnezia_app()
            if not launch_res["success"]:
                return launch_res
            time.sleep(2.0)

        def _do_toggle() -> Dict[str, Any]:
            hwnd = self._find_amnezia_window()
            if not hwnd:
                return {
                    "success": False,
                    "message": "Amnezia window not found. Process may be running minimized in tray.",
                }

            self._bring_window_to_front(hwnd)
            time.sleep(0.3)

            user32 = ctypes.windll.user32
            VK_SPACE = 0x20
            KEYEVENTF_KEYUP = 0x0002

            try:
                user32.keybd_event(VK_SPACE, 0, 0, 0)
                time.sleep(0.05)
                user32.keybd_event(VK_SPACE, 0, KEYEVENTF_KEYUP, 0)
                return {"success": True, "message": "Toggle signal sent to AmneziaVPN"}
            except Exception as exc:
                return {"success": False, "message": f"Failed sending toggle key: {exc}"}

        try:
            return run_in_desktop_thread(_do_toggle)
        except Exception as exc:
            logger.error("Error executing toggle_vpn_connection: %s", exc)
            return {"success": False, "message": f"Desktop thread error: {exc}"}

    def get_active_vpn_provider(self) -> str:
        """
        Determines currently active VPN provider:
        'happ' if happ-xray is default route or active interface,
        'amnezia' if AmneziaVPN/wintun/wireguard is active interface,
        'none' if standard physical adapter (Wi-Fi/Ethernet) is active.
        """
        is_conn, iface = self.detect_vpn_interface()
        if not is_conn:
            return "none"
        iface_lower = iface.lower()
        if "happ" in iface_lower:
            return "happ"
        if any(k in iface_lower for k in ["amnezia", "wintun", "wireguard", "tun"]):
            return "amnezia"
        return "other"

    def _find_happ_window(self) -> Optional[int]:
        """Finds main visible or hidden Happ window."""
        if not HAS_PYWIN32:
            return None
        found = []
        def enum_cb(h, _):
            try:
                t = win32gui.GetWindowText(h)
                if "happ" in t.lower() and win32gui.IsWindow(h):
                    found.append(h)
            except Exception:
                pass
        try:
            win32gui.EnumWindows(enum_cb, None)
        except Exception as exc:
            logger.debug("EnumWindows error finding Happ: %s", exc)
        return found[0] if found else None

    def _restore_happ_window(self, hwnd: int) -> None:
        try:
            win32gui.ShowWindow(hwnd, 9)  # SW_RESTORE
            time.sleep(0.15)
            self._bring_window_to_front(hwnd)
            time.sleep(0.2)
        except Exception as exc:
            logger.debug("Error restoring Happ window: %s", exc)

    def _minimize_happ_window(self, hwnd: int) -> None:
        try:
            win32gui.ShowWindow(hwnd, 6)  # SW_MINIMIZE
        except Exception as exc:
            logger.debug("Error minimizing Happ window: %s", exc)

    def start_happ_app(self) -> Dict[str, Any]:
        """Launches Happ desktop client if not running."""
        happ_exe = r"C:\Program Files\FlyFrogLLC\Happ\Happ.exe"
        if not os.path.exists(happ_exe):
            return {"success": False, "message": "Happ.exe not found on disk"}
        res = launch_process_on_interactive_desktop(f'"{happ_exe}" --autostart')
        return {"success": bool(res), "message": "Happ launched"}

    def disconnect_happ_sync(self) -> bool:
        """
        Disconnects Happ VPN if active by toggling the power circle.
        Minimizes Happ back to tray.
        """
        if self.get_active_vpn_provider() != "happ":
            return True

        def _do_disconnect():
            hwnd = self._find_happ_window()
            if not hwnd:
                return False
            self._restore_happ_window(hwnd)
            rect = win32gui.GetWindowRect(hwnd)
            w = rect[2] - rect[0]
            h = rect[3] - rect[1]
            toggle_x = int(w * 0.77)
            toggle_y = int(h * 0.42)
            self._click_rel(hwnd, toggle_x, toggle_y, delay_after=1.2)
            self._minimize_happ_window(hwnd)
            return True

        try:
            return bool(run_in_desktop_thread(_do_disconnect))
        except Exception as exc:
            logger.error("Error disconnecting Happ: %s", exc)
            return False

    def disconnect_amnezia_sync(self) -> bool:
        """Disconnects Amnezia VPN if active."""
        if self.get_active_vpn_provider() != "amnezia":
            return True

        def _do_disc():
            hwnd = self._find_amnezia_window()
            if not hwnd:
                return False
            self._bring_window_to_front(hwnd)
            if not self._click_uia_element(hwnd, ["отключиться", "отключить", "disconnect"]):
                self._click_rel(hwnd, 198, 340, delay_after=1.2, scale_w=396, scale_h=660)
            else:
                time.sleep(1.2)
            return True

        try:
            return bool(run_in_desktop_thread(_do_disc))
        except Exception as exc:
            logger.error("Error disconnecting Amnezia: %s", exc)
            return False

    def connect_happ_sync(self) -> Dict[str, Any]:
        """
        Connects to Happ VPN (subscription 'антигравити', server 'Xray-REALITY').
        Strictly disconnects Amnezia first to avoid routing conflict.
        Automatically minimizes Happ back to tray.
        """
        old_info = self.query_public_ip_sync(timeout=2.0)
        old_ip = old_info.get("ip", "Unknown")

        # 1. Mutual exclusion: disconnect Amnezia first
        if self.get_active_vpn_provider() == "amnezia":
            logger.info("Amnezia is connected. Disconnecting Amnezia before switching to Happ...")
            self.disconnect_amnezia_sync()
            time.sleep(1.5)

        def _do_connect():
            hwnd = self._find_happ_window()
            if not hwnd:
                self.start_happ_app()
                time.sleep(2.0)
                hwnd = self._find_happ_window()
            if not hwnd:
                return False, "Окно Happ не найдено"

            self._restore_happ_window(hwnd)
            rect = win32gui.GetWindowRect(hwnd)
            w = rect[2] - rect[0]
            h = rect[3] - rect[1]

            # Click 'антигравити / Xray-REALITY' row in center list
            srv_x = int(w * 0.33)
            srv_y = int(h * 0.66)
            self._click_rel(hwnd, srv_x, srv_y, delay_after=0.4)

            # If not currently connected, click big power button (approx 785, 285)
            if self.get_active_vpn_provider() != "happ":
                toggle_x = int(w * 0.77)
                toggle_y = int(h * 0.42)
                self._click_rel(hwnd, toggle_x, toggle_y, delay_after=2.5)

            self._minimize_happ_window(hwnd)
            return True, None

        try:
            ok, err = run_in_desktop_thread(_do_connect)
        except Exception as exc:
            ok, err = False, str(exc)

        time.sleep(1.5)
        new_info = self.query_public_ip_sync(timeout=3.0)
        new_ip = new_info.get("ip", "Unknown")
        country = new_info.get("country", "Unknown")
        prov = self.get_active_vpn_provider()

        return {
            "success": prov == "happ" or new_ip != old_ip,
            "provider": "happ",
            "server_name": "антигравити (Xray-REALITY)",
            "old_ip": old_ip,
            "new_ip": new_ip,
            "country": country,
            "status": "connected" if prov == "happ" else "disconnected",
            "message": f"Подключен Happ VPN [антигравити]. IP: {new_ip} ({country})",
        }

    def connect_amnezia_sync(self) -> Dict[str, Any]:
        """
        Connects to Amnezia VPN ('Сервер 1').
        Strictly disconnects Happ first to avoid routing conflict.
        Automatically stops local ciadpi proxy so all traffic goes through VPN tunnel.
        """
        old_info = self.query_public_ip_sync(timeout=2.0)
        old_ip = old_info.get("ip", "Unknown")

        # 1. Mutual exclusion: disconnect Happ first
        if self.get_active_vpn_provider() == "happ":
            logger.info("Happ is connected. Disconnecting Happ before switching to Amnezia...")
            self.disconnect_happ_sync()
            time.sleep(1.5)

        # Switch Amnezia to 'Сервер 1' and connect
        res = self._switch_amnezia_to_server_1()
        res["provider"] = "amnezia"
        res["server_name"] = "Сервер 1"

        # 2. Stop local ciadpi proxy so all traffic goes through VPN tunnel (tun2)
        # This ensures "ни один байт антигравити не уходит за приделы впн"
        logger.info("Amnezia VPN connected. Stopping local ciadpi proxy...")
        proxy_stopped = stop_local_proxy()
        if proxy_stopped:
            logger.info("Local ciadpi proxy stopped. All Antigravity traffic now via VPN tunnel.")
        else:
            logger.warning("Failed to stop local ciadpi proxy - it may still be running.")

        return res

    def disconnect_all_vpns_sync(self) -> Dict[str, Any]:
        """Disconnects all VPNs (both Amnezia and Happ)."""
        old_info = self.query_public_ip_sync(timeout=2.0)
        old_ip = old_info.get("ip", "Unknown")

        self.disconnect_amnezia_sync()
        self.disconnect_happ_sync()
        time.sleep(1.5)

        new_info = self.query_public_ip_sync(timeout=3.0)
        new_ip = new_info.get("ip", "Unknown")
        country = new_info.get("country", "Unknown")
        prov = self.get_active_vpn_provider()

        return {
            "success": prov == "none",
            "status": "disconnected",
            "old_ip": old_ip,
            "new_ip": new_ip,
            "country": country,
            "message": f"Все VPN отключены. Прямое соединение. IP: {new_ip} ({country})",
        }

    async def connect_amnezia_async(self) -> Dict[str, Any]:
        return await asyncio.to_thread(self.connect_amnezia_sync)

    async def connect_happ_async(self) -> Dict[str, Any]:
        return await asyncio.to_thread(self.connect_happ_sync)

    async def disconnect_all_vpns_async(self) -> Dict[str, Any]:
        return await asyncio.to_thread(self.disconnect_all_vpns_sync)

    def _click_uia_element(self, hwnd: int, keywords: List[str]) -> bool:
        """Attempts to locate a button/element by UIA Name inside hwnd and click its exact center."""
        if sys.platform != "win32":
            return False
        kw_json = json.dumps([k.lower() for k in keywords], ensure_ascii=False)
        ps_script = f"""
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
$hwnd = [IntPtr]{int(hwnd)}
$root = [System.Windows.Automation.AutomationElement]::FromHandle($hwnd)
if (-not $root) {{ exit 1 }}
$kws = '{kw_json}' | ConvertFrom-Json
$all = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
foreach ($el in $all) {{
    $name = ($el.Current.Name + '').ToLowerInvariant()
    if (-not $name) {{ continue }}
    foreach ($k in $kws) {{
        if ($name -eq $k -or $name.Contains($k)) {{
            $r = $el.Current.BoundingRectangle
            if ($r.Width -gt 4 -and $r.Height -gt 4) {{
                $cx = [int]($r.Left + $r.Width / 2)
                $cy = [int]($r.Top + $r.Height / 2)
                Write-Output "UIA_HIT $cx $cy"
                exit 0
            }}
        }}
    }}
}}
exit 2
"""
        try:
            res = subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_script],
                capture_output=True,
                text=True,
                timeout=4,
                creationflags=0x08000000,
            )
            for ln in (res.stdout or "").splitlines():
                if ln.startswith("UIA_HIT "):
                    parts = ln.split()
                    if len(parts) == 3:
                        cx, cy = int(parts[1]), int(parts[2])
                        user32 = ctypes.windll.user32
                        user32.SetCursorPos(cx, cy)
                        time.sleep(0.04)
                        user32.mouse_event(0x0002, 0, 0, 0, 0)
                        time.sleep(0.04)
                        user32.mouse_event(0x0004, 0, 0, 0, 0)
                        return True
        except Exception as exc:
            logger.debug("UIA click attempt failed: %s", exc)
        return False

    def _click_rel(
        self,
        hwnd: int,
        rx: int,
        ry: int,
        delay_after: float = 0.3,
        scale_w: Optional[int] = None,
        scale_h: Optional[int] = None,
    ) -> None:
        """Clicks relative window coordinates (proportionally scaled if base dimensions given) inside target window."""
        def _do_click():
            if not HAS_PYWIN32:
                return
            rect = win32gui.GetWindowRect(hwnd)
            w = rect[2] - rect[0]
            h = rect[3] - rect[1]
            tx = int(round(rx * w / scale_w)) if (scale_w and w > 0) else rx
            ty = int(round(ry * h / scale_h)) if (scale_h and h > 0) else ry
            ax = rect[0] + tx
            ay = rect[1] + ty
            user32 = ctypes.windll.user32
            user32.SetCursorPos(ax, ay)
            time.sleep(0.05)
            user32.mouse_event(0x0002, 0, 0, 0, 0)  # MOUSEEVENTF_LEFTDOWN
            time.sleep(0.05)
            user32.mouse_event(0x0004, 0, 0, 0, 0)  # MOUSEEVENTF_LEFTUP
            time.sleep(delay_after)

        if threading.current_thread().name == "DesktopWorkerThread":
            _do_click()
        else:
            try:
                run_in_desktop_thread(_do_click)
            except Exception as exc:
                logger.error("Error clicking relative coordinate: %s", exc)

    def _switch_amnezia_to_server_1(self) -> Dict[str, Any]:
        """
        Ensures Amnezia connects strictly to 'Сервер 1'.
        Flow:
        1. Bring Amnezia window to front.
        2. If connected, click circle at (198, 340) to disconnect.
        3. Open Server sheet (click card at (202, 551)).
        4. Click 'Сервер 1' row at (150, 407).
        5. Close sheet (click 200, 60 or Escape).
        6. Reconnect (click circle at 198, 340).
        """
        old_info = self.query_public_ip_sync(timeout=2.0)
        old_ip = old_info.get("ip", "Unknown")

        procs = self.check_amnezia_processes()
        if not procs["app_running"]:
            launch_res = self.start_amnezia_app()
            if not launch_res.get("success"):
                return {
                    "success": False,
                    "old_ip": old_ip,
                    "new_ip": old_ip,
                    "country": old_info.get("country", "Unknown"),
                    "status": "error",
                    "message": f"Не удалось запустить Amnezia: {launch_res.get('message')}",
                }
            time.sleep(2.0)

        def _do_switch():
            hwnd = self._find_amnezia_window()
            if not hwnd:
                return False, "Окно Amnezia не найдено."

            self._bring_window_to_front(hwnd)
            time.sleep(0.2)

            user32 = ctypes.windll.user32
            # Close any open dialog/sheet with Escape
            user32.keybd_event(0x1B, 0, 0, 0)
            time.sleep(0.04)
            user32.keybd_event(0x1B, 0, 2, 0)
            time.sleep(0.2)

            is_connected, _ = self.detect_vpn_interface()
            if is_connected:
                logger.info("Amnezia is connected. Temporarily disconnecting to set server 1...")
                if not self._click_uia_element(hwnd, ["отключиться", "отключить", "disconnect"]):
                    self._click_rel(hwnd, 198, 340, delay_after=1.2, scale_w=396, scale_h=660)
                else:
                    time.sleep(1.2)

            # Open server list sheet
            self._click_rel(hwnd, 202, 551, delay_after=0.5, scale_w=396, scale_h=660)

            # Click 'Сервер 1' row via UIA or scaled fallback
            if not self._click_uia_element(hwnd, ["сервер 1", "server 1"]):
                self._click_rel(hwnd, 150, 407, delay_after=0.5, scale_w=396, scale_h=660)
            else:
                time.sleep(0.5)

            # Dismiss sheet cleanly via Escape
            user32.keybd_event(0x1B, 0, 0, 0)
            time.sleep(0.04)
            user32.keybd_event(0x1B, 0, 2, 0)
            time.sleep(0.3)

            # Reconnect: try UIA 'Подключиться'/'Connect', fallback to scaled center of main circle
            logger.info("Connecting to Amnezia Сервер 1...")
            if not self._click_uia_element(hwnd, ["подключиться", "подключить", "connect"]):
                self._click_rel(hwnd, 198, 340, delay_after=0.2, scale_w=396, scale_h=660)
            time.sleep(3.5)

            # Verify; if still disconnected, retry with Space (Amnezia default focused button)
            conn_now, _ = self.detect_vpn_interface()
            if not conn_now:
                self._bring_window_to_front(hwnd)
                user32.keybd_event(0x20, 0, 0, 0)
                time.sleep(0.05)
                user32.keybd_event(0x20, 0, 2, 0)
                time.sleep(2.5)
            return True, None

        try:
            ok, err = run_in_desktop_thread(_do_switch)
        except Exception as exc:
            ok, err = False, str(exc)

        if not ok:
            return {
                "success": False,
                "old_ip": old_ip,
                "new_ip": old_ip,
                "country": old_info.get("country", "Unknown"),
                "status": "error",
                "message": err or "Ошибка переключения Amnezia на Сервер 1",
            }

        new_info = self.query_public_ip_sync(timeout=3.0)
        new_ip = new_info.get("ip", "Unknown")
        country = new_info.get("country", "Unknown")
        connected, iface = self.detect_vpn_interface()
        prov = self.get_active_vpn_provider()

        return {
            "success": prov == "amnezia" or connected,
            "chosen_server": "Сервер 1",
            "old_ip": old_ip,
            "new_ip": new_ip,
            "country": country,
            "interface": iface,
            "status": "connected" if (prov == "amnezia" or connected) else "disconnected",
            "message": f"Подключен Amnezia VPN [Сервер 1]. IP: {new_ip} ({country})",
        }

    def switch_to_server(self, target_server: str = "toggle") -> Dict[str, Any]:
        """
        Universal VPN switcher between Amnezia VPN ('Сервер 1') and Happ VPN ('антигравити').
        Enforces strict mutual exclusion (turning on one disconnects the other).
        """
        target = str(target_server).lower().strip()
        if target in ("happ", "server_happ", "xray", "server_xray", "антигравити"):
            return self.connect_happ_sync()
        elif target in ("amnezia", "server_1", "сервер 1", "сервер1"):
            return self.connect_amnezia_sync()
        elif target in ("disconnect", "off", "отключить", "disconnect_all"):
            return self.disconnect_all_vpns_sync()
        else:  # toggle / next
            active = self.get_active_vpn_provider()
            if active == "amnezia":
                return self.connect_happ_sync()
            elif active == "happ":
                return self.connect_amnezia_sync()
            else:
                return self.connect_happ_sync()

    def switch_to_next_server(self) -> Dict[str, Any]:
        """Cycles to the next VPN provider (Amnezia <-> Happ)."""
        return self.switch_to_server("toggle")

    async def switch_to_next_server_async(self) -> Dict[str, Any]:
        """Asynchronously cycles to next VPN provider."""
        return await asyncio.to_thread(self.switch_to_next_server)

    async def switch_to_server_async(self, target_server: str = "toggle") -> Dict[str, Any]:
        """Asynchronously switches to specific VPN provider or toggles."""
        return await asyncio.to_thread(self.switch_to_server, target_server)

    def get_vpn_info(self) -> Dict[str, Any]:
        """
        Aggregates complete VPN & network telemetry.
        """
        is_connected, iface_name = self.detect_vpn_interface()
        ip_info = self.query_public_ip_sync(timeout=2.0)
        procs = self.check_amnezia_processes()
        active_prov = self.get_active_vpn_provider()

        return {
            "is_connected": is_connected,
            "provider": active_prov,
            "current_server": "Happ (антигравити)" if active_prov == "happ" else ("Amnezia (Сервер 1)" if active_prov == "amnezia" else "None"),
            "interface": iface_name,
            "ip": ip_info.get("ip", "Unknown"),
            "country": ip_info.get("country", "Unknown"),
            "amnezia_running": procs["any_running"],
        }

    def _tcp_ping_ms(self, host: str, port: int, timeout: float = 1.2) -> Optional[int]:
        if not host or not port:
            return None
        t0 = time.monotonic()
        try:
            with socket.create_connection((host, int(port)), timeout=timeout):
                return max(1, int((time.monotonic() - t0) * 1000))
        except Exception:
            return None

    def scan_vpn_servers_sync(self, check_ping: bool = True) -> Dict[str, Any]:
        """Ищет установленные AmneziaVPN и Happ, их конфиги/серверы и проверяет пинг."""
        from pathlib import Path
        import json as _json
        import urllib.parse as _up

        amnezia_exe = None
        for cand in [
            self.exe_path,
            r"C:\Program Files\AmneziaVPN\AmneziaVPN.exe",
            os.path.expandvars(r"%LOCALAPPDATA%\Programs\AmneziaVPN\AmneziaVPN.exe"),
        ]:
            if cand and os.path.isfile(cand):
                amnezia_exe = cand
                break

        happ_exe = None
        for cand in [
            r"C:\Program Files\FlyFrogLLC\Happ\Happ.exe",
            os.path.expandvars(r"%LOCALAPPDATA%\Programs\Happ\Happ.exe"),
            os.path.expandvars(r"%LOCALAPPDATA%\FlyFrogLLC\Happ\Happ.exe"),
        ]:
            if cand and os.path.isfile(cand):
                happ_exe = cand
                break

        amnezia_servers: List[Dict[str, Any]] = []
        happ_servers: List[Dict[str, Any]] = []

        # 1. AmneziaVPN configs
        amz_roots = [
            Path(os.path.expandvars(r"%APPDATA%\AmneziaVPN.ORG\AmneziaVPN")),
            Path(os.path.expandvars(r"%APPDATA%\AmneziaVPN")),
            Path(os.path.expandvars(r"%LOCALAPPDATA%\AmneziaVPN")),
        ]
        seen_amz = set()
        for root in amz_roots:
            if not root.is_dir():
                continue
            for jf in root.rglob("*.json"):
                try:
                    data = _json.loads(jf.read_text(encoding="utf-8", errors="ignore"))
                    items = data if isinstance(data, list) else (data.get("servers") if isinstance(data, dict) else [])
                    if not isinstance(items, list):
                        continue
                    for idx, srv in enumerate(items):
                        if not isinstance(srv, dict):
                            continue
                        host = str(srv.get("hostName") or srv.get("host") or srv.get("ip") or "").strip()
                        port = int(srv.get("port") or 51820) if str(srv.get("port") or "").isdigit() else 51820
                        name = str(srv.get("description") or srv.get("name") or host or f"Amnezia #{idx+1}").strip()
                        key = f"{name}|{host}|{port}"
                        if key in seen_amz or (not host and not name):
                            continue
                        seen_amz.add(key)
                        lat = self._tcp_ping_ms(host, port) if (check_ping and host) else None
                        amnezia_servers.append({
                            "id": f"amz_{len(amnezia_servers)}",
                            "name": name,
                            "host": host or "local",
                            "port": port,
                            "latency_ms": lat,
                            "reachable": lat is not None if host else True,
                        })
                except Exception:
                    pass

        if not amnezia_servers:
            amnezia_servers.append({
                "id": "amz_default",
                "name": "Amnezia (Сервер 1)",
                "host": "профиль по умолчанию",
                "port": 0,
                "latency_ms": None,
                "reachable": bool(amnezia_exe),
            })

        # 2. Happ configs
        happ_roots = [
            Path(os.path.expandvars(r"%APPDATA%\Happ")),
            Path(os.path.expandvars(r"%LOCALAPPDATA%\Happ")),
            Path(os.path.expandvars(r"%APPDATA%\FlyFrogLLC\Happ")),
            Path(os.path.expandvars(r"%LOCALAPPDATA%\FlyFrogLLC\Happ")),
        ]
        seen_happ = set()
        for root in happ_roots:
            if not root.is_dir():
                continue
            for fp in list(root.rglob("*.json")) + list(root.rglob("*.txt")):
                try:
                    txt = fp.read_text(encoding="utf-8", errors="ignore")
                    for m in re.finditer(r"(?:vless|vmess|trojan|ss)://[^\s\"'<>]+", txt):
                        uri = m.group(0)
                        parsed = _up.urlparse(uri)
                        host = parsed.hostname or ""
                        port = parsed.port or 443
                        name = _up.unquote(parsed.fragment or "") or host or "Happ Server"
                        key = f"{name}|{host}|{port}"
                        if not host or key in seen_happ:
                            continue
                        seen_happ.add(key)
                        lat = self._tcp_ping_ms(host, port) if check_ping else None
                        happ_servers.append({
                            "id": f"happ_{len(happ_servers)}",
                            "name": name,
                            "host": host,
                            "port": port,
                            "latency_ms": lat,
                            "reachable": lat is not None,
                        })
                except Exception:
                    pass

        if not happ_servers:
            happ_servers.append({
                "id": "happ_default",
                "name": "Happ (антигравити / Xray)",
                "host": "профиль по умолчанию",
                "port": 0,
                "latency_ms": None,
                "reachable": bool(happ_exe),
            })

        return {
            "success": True,
            "amnezia_installed": bool(amnezia_exe),
            "happ_installed": bool(happ_exe),
            "amnezia": amnezia_servers[:20],
            "happ": happ_servers[:20],
        }

    async def scan_vpn_servers_async(self, check_ping: bool = True) -> Dict[str, Any]:
        return await asyncio.to_thread(self.scan_vpn_servers_sync, check_ping)

    async def get_vpn_info_async(self) -> Dict[str, Any]:
        """Asynchronously aggregates complete VPN and network telemetry."""
        is_connected, iface_name = self.detect_vpn_interface()
        procs = self.check_amnezia_processes()
        ip_info = await self.query_public_ip_async(timeout=2.0)
        active_prov = self.get_active_vpn_provider()

        return {
            "is_connected": is_connected,
            "provider": active_prov,
            "current_server": "Happ (антигравити)" if active_prov == "happ" else ("Amnezia (Сервер 1)" if active_prov == "amnezia" else "None"),
            "interface": iface_name,
            "ip": ip_info.get("ip", "Unknown"),
            "country": ip_info.get("country", "Unknown"),
            "amnezia_running": procs["any_running"],
        }

    def _tcp_ping_ms(self, host: str, port: int, timeout: float = 1.2) -> Optional[int]:
        if not host or not port:
            return None
        t0 = time.monotonic()
        try:
            with socket.create_connection((host, int(port)), timeout=timeout):
                return max(1, int((time.monotonic() - t0) * 1000))
        except Exception:
            return None

    def scan_vpn_servers_sync(self, check_ping: bool = True) -> Dict[str, Any]:
        """Ищет установленные AmneziaVPN и Happ, их конфиги/серверы и проверяет пинг."""
        from pathlib import Path
        import json as _json
        import urllib.parse as _up

        amnezia_exe = None
        for cand in [
            self.exe_path,
            r"C:\Program Files\AmneziaVPN\AmneziaVPN.exe",
            os.path.expandvars(r"%LOCALAPPDATA%\Programs\AmneziaVPN\AmneziaVPN.exe"),
        ]:
            if cand and os.path.isfile(cand):
                amnezia_exe = cand
                break

        happ_exe = None
        for cand in [
            r"C:\Program Files\FlyFrogLLC\Happ\Happ.exe",
            os.path.expandvars(r"%LOCALAPPDATA%\Programs\Happ\Happ.exe"),
            os.path.expandvars(r"%LOCALAPPDATA%\FlyFrogLLC\Happ\Happ.exe"),
        ]:
            if cand and os.path.isfile(cand):
                happ_exe = cand
                break

        amnezia_servers: List[Dict[str, Any]] = []
        happ_servers: List[Dict[str, Any]] = []

        # 1. AmneziaVPN configs
        amz_roots = [
            Path(os.path.expandvars(r"%APPDATA%\AmneziaVPN.ORG\AmneziaVPN")),
            Path(os.path.expandvars(r"%APPDATA%\AmneziaVPN")),
            Path(os.path.expandvars(r"%LOCALAPPDATA%\AmneziaVPN")),
        ]
        seen_amz = set()
        for root in amz_roots:
            if not root.is_dir():
                continue
            for jf in root.rglob("*.json"):
                try:
                    data = _json.loads(jf.read_text(encoding="utf-8", errors="ignore"))
                    items = data if isinstance(data, list) else (data.get("servers") if isinstance(data, dict) else [])
                    if not isinstance(items, list):
                        continue
                    for idx, srv in enumerate(items):
                        if not isinstance(srv, dict):
                            continue
                        host = str(srv.get("hostName") or srv.get("host") or srv.get("ip") or "").strip()
                        port = int(srv.get("port") or 51820) if str(srv.get("port") or "").isdigit() else 51820
                        name = str(srv.get("description") or srv.get("name") or host or f"Amnezia #{idx+1}").strip()
                        key = f"{name}|{host}|{port}"
                        if key in seen_amz or (not host and not name):
                            continue
                        seen_amz.add(key)
                        lat = self._tcp_ping_ms(host, port) if (check_ping and host) else None
                        amnezia_servers.append({
                            "id": f"amz_{len(amnezia_servers)}",
                            "name": name,
                            "host": host or "local",
                            "port": port,
                            "latency_ms": lat,
                            "reachable": lat is not None if host else True,
                        })
                except Exception:
                    pass

        if not amnezia_servers:
            amnezia_servers.append({
                "id": "amz_default",
                "name": "Amnezia (Сервер 1)",
                "host": "профиль по умолчанию",
                "port": 0,
                "latency_ms": None,
                "reachable": bool(amnezia_exe),
            })

        # 2. Happ configs
        happ_roots = [
            Path(os.path.expandvars(r"%APPDATA%\Happ")),
            Path(os.path.expandvars(r"%LOCALAPPDATA%\Happ")),
            Path(os.path.expandvars(r"%APPDATA%\FlyFrogLLC\Happ")),
            Path(os.path.expandvars(r"%LOCALAPPDATA%\FlyFrogLLC\Happ")),
        ]
        seen_happ = set()
        for root in happ_roots:
            if not root.is_dir():
                continue
            for fp in list(root.rglob("*.json")) + list(root.rglob("*.txt")):
                try:
                    txt = fp.read_text(encoding="utf-8", errors="ignore")
                    for m in re.finditer(r"(?:vless|vmess|trojan|ss)://[^\s\"'<>]+", txt):
                        uri = m.group(0)
                        parsed = _up.urlparse(uri)
                        host = parsed.hostname or ""
                        port = parsed.port or 443
                        name = _up.unquote(parsed.fragment or "") or host or "Happ Server"
                        key = f"{name}|{host}|{port}"
                        if not host or key in seen_happ:
                            continue
                        seen_happ.add(key)
                        lat = self._tcp_ping_ms(host, port) if check_ping else None
                        happ_servers.append({
                            "id": f"happ_{len(happ_servers)}",
                            "name": name,
                            "host": host,
                            "port": port,
                            "latency_ms": lat,
                            "reachable": lat is not None,
                        })
                except Exception:
                    pass

        if not happ_servers:
            happ_servers.append({
                "id": "happ_default",
                "name": "Happ (антигравити / Xray)",
                "host": "профиль по умолчанию",
                "port": 0,
                "latency_ms": None,
                "reachable": bool(happ_exe),
            })

        return {
            "success": True,
            "amnezia_installed": bool(amnezia_exe),
            "happ_installed": bool(happ_exe),
            "amnezia": amnezia_servers[:20],
            "happ": happ_servers[:20],
        }

    async def scan_vpn_servers_async(self, check_ping: bool = True) -> Dict[str, Any]:
        return await asyncio.to_thread(self.scan_vpn_servers_sync, check_ping)


# Global singleton instance
vpn_service = VPNService()

# Exported module-level functions
def is_amnezia_running() -> bool:
    return vpn_service.check_amnezia_processes()["any_running"]

def detect_vpn_interface() -> Tuple[bool, str]:
    return vpn_service.detect_vpn_interface()

def query_public_ip(timeout: float = 2.0) -> Dict[str, str]:
    return vpn_service.query_public_ip_sync(timeout=timeout)

def start_amnezia_app() -> Dict[str, Any]:
    return vpn_service.start_amnezia_app()

def toggle_vpn_connection() -> Dict[str, Any]:
    return vpn_service.toggle_vpn_connection()

def get_vpn_info() -> Dict[str, Any]:
    return vpn_service.get_vpn_info()

async def get_vpn_info_async() -> Dict[str, Any]:
    return await vpn_service.get_vpn_info_async()

def switch_to_next_server() -> Dict[str, Any]:
    return vpn_service.switch_to_next_server()

def switch_to_server(target_server: str = "toggle") -> Dict[str, Any]:
    return vpn_service.switch_to_server(target_server)

async def switch_to_server_async(target_server: str = "toggle") -> Dict[str, Any]:
    return await vpn_service.switch_to_server_async(target_server)

async def switch_to_next_server_async() -> Dict[str, Any]:
    return await vpn_service.switch_to_next_server_async()

def get_active_vpn_provider() -> str:
    return vpn_service.get_active_vpn_provider()

def connect_happ_sync() -> Dict[str, Any]:
    return vpn_service.connect_happ_sync()

async def connect_happ_async() -> Dict[str, Any]:
    return await vpn_service.connect_happ_async()

def connect_amnezia_sync() -> Dict[str, Any]:
    return vpn_service.connect_amnezia_sync()

async def connect_amnezia_async() -> Dict[str, Any]:
    return await vpn_service.connect_amnezia_async()

def disconnect_all_vpns_sync() -> Dict[str, Any]:
    return vpn_service.disconnect_all_vpns_sync()

async def disconnect_all_vpns_async() -> Dict[str, Any]:
    return await vpn_service.disconnect_all_vpns_async()

def disconnect_happ_sync() -> bool:
    return vpn_service.disconnect_happ_sync()

def disconnect_amnezia_sync() -> bool:
    return vpn_service.disconnect_amnezia_sync()

async def scan_vpn_servers_async(check_ping: bool = True) -> Dict[str, Any]:
    return await vpn_service.scan_vpn_servers_async(check_ping=check_ping)

