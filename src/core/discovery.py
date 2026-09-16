import asyncio
import logging
import re
import ssl
import subprocess
from typing import Optional, Dict, Any, List
import aiohttp
import psutil

import os
import glob
from src.core.config import settings

logger = logging.getLogger(__name__)

class AntigravityInstanceInfo:
    def __init__(self, pid: int, port: int, csrf_token: str, app_data_dir: str = "antigravity"):
        self.pid = pid
        self.port = port
        self.csrf_token = csrf_token
        self.app_data_dir = app_data_dir

    @property
    def base_url(self) -> str:
        return f"https://127.0.0.1:{self.port}"

    def __repr__(self) -> str:
        return f"<AntigravityInstance pid={self.pid} port={self.port}>"


class AntigravityDiscovery:
    """
    Automatic discovery of the running Antigravity IDE / language_server.exe instance.
    Extracts dynamic CSRF token, listening port, and verifies RPC health.
    Supports auto-launching Antigravity IDE when it is not running.
    """
    def __init__(self):
        self._cached_instance: Optional[AntigravityInstanceInfo] = None
        self._ssl_ctx = ssl.create_default_context()
        self._ssl_ctx.check_hostname = False
        self._ssl_ctx.verify_mode = ssl.CERT_NONE

    @staticmethod
    def find_antigravity_executable() -> Optional[str]:
        """
        Locates Antigravity.exe on the host system.
        """
        if settings.antigravity_executable_path and os.path.exists(settings.antigravity_executable_path):
            return settings.antigravity_executable_path

        candidates = [
            os.path.expandvars(r"%LOCALAPPDATA%\Programs\antigravity\Antigravity.exe"),
            os.path.expandvars(r"%LOCALAPPDATA%\Programs\Antigravity\Antigravity.exe"),
            os.path.expandvars(r"%PROGRAMFILES%\Antigravity\Antigravity.exe"),
            os.path.expandvars(r"%PROGRAMFILES(X86)%\Antigravity\Antigravity.exe"),
            os.path.expandvars(r"%APPDATA%\..\Local\Programs\antigravity\Antigravity.exe"),
        ]
        for c in candidates:
            if os.path.exists(c):
                return c

        # Glob in LocalAppData Programs
        local_app = os.path.expandvars(r"%LOCALAPPDATA%\Programs")
        if os.path.exists(local_app):
            matches = glob.glob(os.path.join(local_app, "**", "Antigravity.exe"), recursive=True)
            if matches:
                return matches[0]

        return None

    @classmethod
    def launch_antigravity(cls) -> bool:
        """
        Launches the Antigravity desktop application in the background.
        """
        exe = cls.find_antigravity_executable()
        if not exe:
            logger.error("Could not find Antigravity.exe executable.")
            return False

        try:
            logger.info("Auto-launching Antigravity from: %s", exe)
            # Use os.startfile on Windows or detached subprocess to avoid blocking
            if hasattr(os, "startfile"):
                os.startfile(exe)
            else:
                subprocess.Popen([exe], creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
            return True
        except Exception as e:
            logger.error("Failed to launch Antigravity: %s", e, exc_info=True)
            return False

    async def ensure_instance(self, auto_launch: bool = True, timeout: int = 30) -> Optional[AntigravityInstanceInfo]:
        """
        Returns active instance, or launches Antigravity and waits until it becomes ready.
        """
        inst = await self.get_instance()
        if inst:
            return inst

        if not auto_launch:
            return None

        logger.info("Antigravity not found. Attempting auto-launch...")
        if not self.launch_antigravity():
            return None

        # Wait and poll for Antigravity language_server to start
        start_time = asyncio.get_event_loop().time()
        while asyncio.get_event_loop().time() - start_time < timeout:
            await asyncio.sleep(2.0)
            inst = await self.get_instance(force_refresh=True)
            if inst:
                logger.info("Antigravity successfully launched and ready! (PID: %d, Port: %d)", inst.pid, inst.port)
                return inst

        logger.error("Timed out waiting for Antigravity to start after %d seconds.", timeout)
        return None

    async def get_instance(self, force_refresh: bool = False) -> Optional[AntigravityInstanceInfo]:
        if not force_refresh and self._cached_instance is not None:
            if await self._check_health(self._cached_instance):
                return self._cached_instance
            logger.warning("Cached Antigravity instance is no longer healthy, refreshing...")
            self._cached_instance = None

        instance = await asyncio.to_thread(self._find_process_sync)
        if not instance:
            logger.warning("No running Antigravity language_server.exe detected on the system.")
            return None

        # Verify active port
        valid_instance = await self._verify_active_port(instance)
        if valid_instance:
            self._cached_instance = valid_instance
            logger.info("Successfully connected to Antigravity at %s (PID: %d)", valid_instance.base_url, valid_instance.pid)
            return valid_instance

        logger.error("Found language_server.exe, but could not connect to its HTTPS RPC port.")
        return None

    def _find_process_sync(self) -> Optional[Dict[str, Any]]:
        # 1. Try psutil first for maximum speed
        try:
            for proc in psutil.process_iter(['pid', 'name', 'cmdline']):
                try:
                    if proc.info['name'] and 'language_server.exe' in proc.info['name'].lower():
                        cmdline = " ".join(proc.info['cmdline'] or [])
                        token_match = re.search(r'--csrf_token[ =]([a-f0-9\-]+)', cmdline)
                        token = token_match.group(1) if token_match else None
                        
                        app_data_match = re.search(r'--app_data_dir[ =]([^\s]+)', cmdline)
                        app_data = app_data_match.group(1) if app_data_match else "antigravity"

                        ports = []
                        for conn in proc.net_connections(kind='tcp'):
                            if conn.status == psutil.CONN_LISTEN and conn.laddr:
                                ports.append(conn.laddr.port)

                        if token:
                            return {
                                "pid": proc.info['pid'],
                                "token": token,
                                "app_data": app_data,
                                "ports": ports
                            }
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
        except Exception as e:
            logger.debug("psutil search failed: %s, falling back to PowerShell", e)

        # 2. Fallback to PowerShell CIM
        ps_cmd = """
        $p = Get-CimInstance Win32_Process -Filter "Name = 'language_server.exe'" | Select-Object -First 1
        if ($p) {
            $ports = (Get-NetTCPConnection -OwningProcess $p.ProcessId -State Listen -ErrorAction SilentlyContinue | Select-Object -ExpandProperty LocalPort) -join ","
            Write-Output "PID:$($p.ProcessId)"
            Write-Output "PORTS:$ports"
            Write-Output "CMD:$($p.CommandLine)"
        }
        """
        try:
            res = subprocess.run(["powershell", "-NoProfile", "-Command", ps_cmd], capture_output=True, text=True, timeout=5)
            lines = res.stdout.strip().splitlines()
            pid = None
            ports = []
            token = None
            app_data = "antigravity"
            for line in lines:
                if line.startswith("PID:"):
                    pid = int(line[4:].strip())
                elif line.startswith("PORTS:"):
                    ports = [int(x) for x in line[6:].split(",") if x.strip()]
                elif line.startswith("CMD:"):
                    cmd = line[4:].strip()
                    m = re.search(r'--csrf_token[ =]([a-f0-9\-]+)', cmd)
                    if m: token = m.group(1)
                    m_app = re.search(r'--app_data_dir[ =]([^\s]+)', cmd)
                    if m_app: app_data = m_app.group(1)

            if pid and token:
                return {
                    "pid": pid,
                    "token": token,
                    "app_data": app_data,
                    "ports": ports
                }
        except Exception as e:
            logger.error("PowerShell process inspection error: %s", e)

        return None

    async def _check_health(self, instance: AntigravityInstanceInfo) -> bool:
        url = f"{instance.base_url}/exa.language_server_pb.LanguageServerService/GetAvailableCascadePlugins"
        headers = {
            "Content-Type": "application/json",
            "x-codeium-csrf-token": instance.csrf_token
        }
        connector = aiohttp.TCPConnector(ssl=self._ssl_ctx)
        try:
            async with aiohttp.ClientSession(connector=connector) as session:
                async with session.post(url, headers=headers, json={}, timeout=aiohttp.ClientTimeout(total=1.5)) as resp:
                    return resp.status == 200
        except Exception:
            return False

    async def _verify_active_port(self, raw: Dict[str, Any]) -> Optional[AntigravityInstanceInfo]:
        pid = raw["pid"]
        token = raw["token"]
        app_data = raw.get("app_data", "antigravity")
        candidate_ports = raw.get("ports", [])

        # If candidate ports are empty, try common port range scan or re-query net connections
        if not candidate_ports:
            try:
                proc = psutil.Process(pid)
                for conn in proc.net_connections(kind='tcp'):
                    if conn.status == psutil.CONN_LISTEN:
                        candidate_ports.append(conn.laddr.port)
            except Exception:
                pass

        connector = aiohttp.TCPConnector(ssl=self._ssl_ctx)
        async with aiohttp.ClientSession(connector=connector) as session:
            for port in candidate_ports:
                url = f"https://127.0.0.1:{port}/exa.language_server_pb.LanguageServerService/GetAvailableCascadePlugins"
                headers = {
                    "Content-Type": "application/json",
                    "x-codeium-csrf-token": token
                }
                try:
                    async with session.post(url, headers=headers, json={}, timeout=aiohttp.ClientTimeout(total=1.5)) as resp:
                        if resp.status == 200:
                            return AntigravityInstanceInfo(pid=pid, port=port, csrf_token=token, app_data_dir=app_data)
                except Exception:
                    continue

        return None
