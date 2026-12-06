"""
WebApp & Desktop Control Backend Server.
Runs locally on aiohttp.web (127.0.0.1:8090 by default), providing a complete
REST API with CORS for the Desktop Control Center and Telegram Mini App.
"""
import asyncio
import base64
import logging
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import psutil
from aiohttp import web

from src.core.config import settings

logger = logging.getLogger(__name__)

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
_DESKTOP_UI_DIR = _PROJECT_ROOT / "desktop" / "ui"
_DASHBOARD_HTML = _PROJECT_ROOT / "src" / "web" / "dashboard.html"
_ENV_PATH = _PROJECT_ROOT / ".env"
_BOT_LOG_PATH = _PROJECT_ROOT / "logs" / "bot.log"
_TASK_NAME = "TelegramPCController"

_NON_SECRET_ENV_KEYS = {
    "DEFAULT_WORKSPACE",
    "STEP_POLL_INTERVAL",
    "WEBAPP_PORT",
    "AUTO_SCREENSHOT_ON_FINISH",
    "AMNEZIA_EXE_PATH",
    "VPN_INTERFACE_KEYWORDS",
    "ANTIGRAVITY_EXECUTABLE_PATH",
    "TELEGRAM_PROXY_URL",
    "TELEGRAM_API_BASE",
    "TELEGRAM_BYPASS_MODE",
    "BYEDPI_ARGS",
    "TELEGRAM_WEBAPP_URL",
}
_OPTIONAL_SECRET_ENV_KEYS = {
    "TELEGRAM_BOT_TOKEN",
    "ADMIN_USER_IDS",
    "GEMINI_API_KEY",
}


def _mask_secret(value: Optional[str]) -> str:
    if not value:
        return ""
    s = str(value).strip()
    if len(s) <= 8:
        return "*" * len(s)
    return f"{s[:4]}...{s[-4:]}"


def _read_env_dict(env_path: Path) -> Dict[str, str]:
    from src.core.secret_crypto import decrypt_secret, ENCRYPTED_ENV_KEYS
    result: Dict[str, str] = {}
    if not env_path.is_file():
        return result
    try:
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip()
            if (v.startswith('"') and v.endswith('"')) or (v.startswith("'") and v.endswith("'")):
                v = v[1:-1]
            if k in ENCRYPTED_ENV_KEYS and v:
                v = decrypt_secret(v)
            result[k] = v
    except Exception as exc:
        logger.warning("Failed to read .env: %s", exc)
    return result


def _write_env_updates(env_path: Path, updates: Dict[str, str]) -> None:
    from src.core.secret_crypto import encrypt_secret, ENCRYPTED_ENV_KEYS
    lines: List[str] = []
    if env_path.is_file():
        lines = env_path.read_text(encoding="utf-8").splitlines()

    remaining = {}
    for k, v in updates.items():
        if k in ENCRYPTED_ENV_KEYS and v:
            remaining[k] = encrypt_secret(v)
        else:
            remaining[k] = v
    new_lines: List[str] = []
    for raw_line in lines:
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            new_lines.append(raw_line)
            continue
        key = stripped.split("=", 1)[0].strip()
        if key in remaining:
            new_lines.append(f"{key}={remaining.pop(key)}")
        else:
            new_lines.append(raw_line)

    for key, val in remaining.items():
        new_lines.append(f"{key}={val}")

    tmp_path = env_path.with_suffix(".env.tmp")
    tmp_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
    os.replace(tmp_path, env_path)


def _check_autostart_status() -> Dict[str, Any]:
    task_exists = False
    task_state = "unknown"
    try:
        res = subprocess.run(
            ["schtasks", "/Query", "/TN", _TASK_NAME, "/FO", "LIST"],
            capture_output=True,
            text=True,
            encoding="cp866",
            errors="replace",
            timeout=3,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if res.returncode == 0:
            task_exists = True
            for line in res.stdout.splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    if k.strip().lower() in ("status", "состояние"):
                        task_state = v.strip()
                        break
    except Exception:
        pass

    startup_dir = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
    shortcut_exists = (startup_dir / f"{_TASK_NAME}.lnk").is_file() if str(startup_dir) else False
    return {
        "enabled": task_exists or shortcut_exists,
        "scheduled_task": task_exists,
        "scheduled_task_state": task_state,
        "startup_shortcut": shortcut_exists,
        "task_name": _TASK_NAME,
    }


def _check_tcp_port(host: str, port: int, timeout: float = 0.4) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _get_openrgb_status_sync() -> Dict[str, Any]:
    try:
        from src.services import openrgb_service  # type: ignore

        status_fn = getattr(openrgb_service, "get_openrgb_status", None) or getattr(openrgb_service, "get_status", None)
        if callable(status_fn):
            res = status_fn()
            if isinstance(res, dict):
                return res

        auto_fn = getattr(openrgb_service, "is_openrgb_auto_off_enabled", None)
        auto_off = bool(auto_fn()) if callable(auto_fn) else False
        sdk_open = _check_tcp_port("127.0.0.1", 6742)
        return {
            "available": sdk_open,
            "sdk_connected": sdk_open,
            "host": "127.0.0.1",
            "port": 6742,
            "auto_off_enabled": auto_off,
        }
    except ImportError:
        sdk_open = _check_tcp_port("127.0.0.1", 6742)
        return {
            "available": sdk_open,
            "sdk_connected": sdk_open,
            "host": "127.0.0.1",
            "port": 6742,
            "auto_off_enabled": False,
            "service_loaded": False,
        }
    except Exception as exc:
        return {
            "available": False,
            "sdk_connected": False,
            "auto_off_enabled": False,
            "error": str(exc),
        }


@web.middleware
async def _cors_middleware(request: web.Request, handler):
    if request.method == "OPTIONS":
        resp: web.StreamResponse = web.Response(status=204)
    else:
        try:
            resp = await handler(request)
        except web.HTTPException as ex:
            resp = ex
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, DELETE, OPTIONS"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization, X-Requested-With"
    return resp


class WebAppServer:
    def __init__(self, discovery_service=None, account_manager=None, port: int = 8090):
        self.discovery = discovery_service
        self.account_manager = account_manager
        self.port = port
        self._start_time = time.time()
        self._prank_timers: Dict[str, asyncio.Task] = {}
        self.app = web.Application(middlewares=[_cors_middleware])
        self.runner: Optional[web.AppRunner] = None
        self._setup_routes()

    def _get_account_manager(self):
        if self.account_manager is None:
            from src.core.account_manager import AccountManager
            self.account_manager = AccountManager()
        return self.account_manager

    def _get_discovery(self):
        if self.discovery is None:
            from src.core.discovery import AntigravityDiscovery
            self.discovery = AntigravityDiscovery()
        return self.discovery

    async def _read_json(self, request: web.Request) -> Dict[str, Any]:
        if not request.can_read_body:
            return {}
        try:
            data = await request.json()
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _setup_routes(self):
        r = self.app.router
        # UI & static
        r.add_get("/", self.handle_index)
        r.add_get("/dashboard", self.handle_dashboard)
        r.add_get("/styles.css", self.handle_desktop_root_asset)
        r.add_get("/app.js", self.handle_desktop_root_asset)
        r.add_get("/desktop", self.handle_desktop_index)
        r.add_get("/desktop/", self.handle_desktop_index)
        r.add_get("/desktop/{tail:.*}", self.handle_desktop_static)

        # Legacy Telegram WebApp compatibility
        r.add_post("/api/action", self.handle_api_action)

        # Telemetry & status
        r.add_get("/api/status", self.handle_api_status)

        # Accounts & quotas
        r.add_get("/api/accounts", self.handle_accounts_list)
        r.add_post("/api/accounts/select", self.handle_accounts_select)
        r.add_post("/api/accounts/capture", self.handle_accounts_capture)
        r.add_post("/api/accounts/autorotate", self.handle_accounts_autorotate)
        r.add_post("/api/accounts/reserve", self.handle_accounts_reserve)
        r.add_post("/api/accounts/thresholds", self.handle_accounts_thresholds)
        r.add_get("/api/quotas", self.handle_quotas)

        # Process control
        r.add_post("/api/antigravity/{action}", self.handle_antigravity_process)
        r.add_post("/api/opencode/{action}", self.handle_opencode_process)

        # Light (pc_sync) & OpenRGB
        r.add_get("/api/light/status", self.handle_light_status)
        r.add_post("/api/light/power", self.handle_light_power)
        r.add_post("/api/light/mode", self.handle_light_mode)
        r.add_post("/api/light/preset", self.handle_light_preset)
        r.add_post("/api/light/color", self.handle_light_color)
        r.add_post("/api/light/ambilight", self.handle_light_ambilight)
        r.add_post("/api/light/backend", self.handle_light_backend)
        r.add_post("/api/light/sync_openrgb", self.handle_light_sync_openrgb)
        r.add_post("/api/light/custom_effect", self.handle_light_custom_effect)

        r.add_get("/api/openrgb/status", self.handle_openrgb_status)
        r.add_post("/api/openrgb/off", self.handle_openrgb_off)
        r.add_post("/api/openrgb/color", self.handle_openrgb_color)
        r.add_post("/api/openrgb/auto_off", self.handle_openrgb_auto_off)
        r.add_post("/api/openrgb/install", self.handle_openrgb_install)
        r.add_post("/api/openrgb/start_server", self.handle_openrgb_start_server)

        r.add_get("/api/ble/status", self.handle_ble_status)
        r.add_post("/api/ble/scan", self.handle_ble_scan)
        r.add_post("/api/ble/connect", self.handle_ble_connect)
        r.add_post("/api/ble/power", self.handle_ble_power)
        r.add_post("/api/ble/color", self.handle_ble_color)

        # Screen, audio, power
        r.add_get("/api/screenshot", self.handle_screenshot)
        r.add_post("/api/audio/{action}", self.handle_audio)
        r.add_post("/api/power/{action}", self.handle_power)

        # VPN
        r.add_get("/api/vpn/status", self.handle_vpn_status)
        r.add_get("/api/vpn/servers", self.handle_vpn_servers)
        r.add_post("/api/vpn/servers/scan", self.handle_vpn_servers_scan)
        r.add_post("/api/vpn/{action}", self.handle_vpn_action)

        # Pranks, security, panic
        r.add_post("/api/prank/{kind}/{state}", self.handle_prank)
        r.add_post("/api/security/{action}", self.handle_security)
        r.add_post("/api/panic", self.handle_panic)

        # Settings, logs, bot restart
        r.add_get("/api/settings", self.handle_settings_get)
        r.add_post("/api/settings", self.handle_settings_post)
        r.add_post("/api/settings/autostart", self.handle_settings_autostart)
        r.add_post("/api/settings/reveal", self.handle_settings_reveal)
        r.add_get("/api/logs", self.handle_logs)
        r.add_post("/api/bot/restart", self.handle_bot_restart)

        # App discovery & universal launcher
        r.add_get("/api/apps", self.handle_apps_list)
        r.add_post("/api/apps/launch", self.handle_apps_launch)

        # Telegram bypass routes & probe
        r.add_get("/api/bypass/status", self.handle_bypass_status)
        r.add_post("/api/bypass/probe", self.handle_bypass_probe)
        r.add_post("/api/bypass/auto_setup", self.handle_bypass_auto_setup)

        r.add_get("/api/updater/status", self.handle_updater_status)
        r.add_get("/api/updater/releases", self.handle_updater_releases)
        r.add_post("/api/updater/check", self.handle_updater_check)
        r.add_post("/api/updater/auto_check", self.handle_updater_auto_check)
        r.add_post("/api/updater/apply", self.handle_updater_apply)

    # ------------------------------------------------------------------
    # Static / UI handlers
    # ------------------------------------------------------------------

    async def _serve_html_file(self, path: Path, fallback_msg: str) -> web.Response:
        if not path.is_file():
            return web.Response(text=fallback_msg, status=404)
        content = await asyncio.to_thread(path.read_text, encoding="utf-8")
        return web.Response(
            text=content,
            content_type="text/html",
            headers={"Cache-Control": "no-store, no-cache, must-revalidate", "Pragma": "no-cache"},
        )

    async def handle_index(self, request: web.Request) -> web.Response:
        desktop_index = _DESKTOP_UI_DIR / "index.html"
        if request.query.get("mode") != "webapp" and desktop_index.is_file():
            return await self._serve_html_file(desktop_index, "Desktop UI not found")
        return await self._serve_html_file(_DASHBOARD_HTML, "Dashboard HTML not found")

    async def handle_dashboard(self, request: web.Request) -> web.Response:
        return await self._serve_html_file(_DASHBOARD_HTML, "Dashboard HTML not found")

    async def handle_desktop_index(self, request: web.Request) -> web.Response:
        return await self._serve_html_file(_DESKTOP_UI_DIR / "index.html", "Desktop UI not found")

    async def handle_desktop_root_asset(self, request: web.Request) -> web.StreamResponse:
        name = request.path.lstrip("/")
        try:
            base = _DESKTOP_UI_DIR.resolve()
            target = (base / name).resolve()
            if not target.is_relative_to(base) or not target.is_file():
                return web.Response(text="Not found", status=404)
            return web.FileResponse(
                target,
                headers={"Cache-Control": "no-store, no-cache, must-revalidate", "Pragma": "no-cache"},
            )
        except Exception:
            return web.Response(text="Not found", status=404)

    async def handle_desktop_static(self, request: web.Request) -> web.StreamResponse:
        tail = request.match_info.get("tail", "").lstrip("/\\")
        if not tail:
            return await self.handle_desktop_index(request)
        try:
            base = _DESKTOP_UI_DIR.resolve()
            target = (base / tail).resolve()
            if not target.is_relative_to(base) or not target.is_file():
                return web.Response(text="Not found", status=404)
            return web.FileResponse(
                target,
                headers={"Cache-Control": "no-store, no-cache, must-revalidate", "Pragma": "no-cache"},
            )
        except Exception:
            return web.Response(text="Not found", status=404)

    # ------------------------------------------------------------------
    # Telemetry & Status
    # ------------------------------------------------------------------

    async def handle_api_status(self, request: web.Request) -> web.Response:
        cpu = psutil.cpu_percent(interval=None)
        vm = psutil.virtual_memory()

        disk_target = "F:\\" if os.path.exists("F:\\") else "C:\\"
        try:
            du = shutil.disk_usage(disk_target)
            disk_pct = round(((du.total - du.free) / du.total) * 100, 1)
            disk_free_gb = round(du.free / (1024 ** 3), 1)
        except Exception:
            disk_pct = 0.0
            disk_free_gb = 0.0

        # Antigravity
        ag_info: Dict[str, Any] = {
            "running": False,
            "status": "STOPPED",
            "pid": 0,
            "language_server_pid": 0,
            "port": 0,
            "active_email": "Не определен",
            "autorot": False,
        }
        try:
            from src.core.process_manager import AntigravityProcessManager
            pm = AntigravityProcessManager(discovery=self._get_discovery())
            p_info = await pm.get_status()
            ag_info["running"] = p_info.is_running
            ag_info["status"] = p_info.status.value
            ag_info["pid"] = p_info.main_pid or 0
            ag_info["language_server_pid"] = p_info.language_server_pid or 0
            ag_info["port"] = p_info.rpc_port or 0
        except Exception:
            try:
                inst = await self._get_discovery().get_instance()
                if inst:
                    ag_info["running"] = True
                    ag_info["status"] = "RUNNING"
                    ag_info["pid"] = inst.pid
                    ag_info["port"] = inst.port
            except Exception:
                pass

        acc_mgr = self._get_account_manager()
        try:
            acc = await acc_mgr.get_active_account()
            if acc:
                ag_info["active_email"] = acc.email
            ag_info["autorot"] = acc_mgr.is_auto_rotation_enabled()
        except Exception:
            pass

        # OpenCode
        oc_info: Dict[str, Any] = {
            "running": False,
            "status": "STOPPED",
            "pid": 0,
            "process_count": 0,
            "installed": False,
        }
        try:
            from src.core.opencode_process_manager import OpenCodeProcessManager
            oc_pm = OpenCodeProcessManager()
            oc = await oc_pm.get_status()
            oc_info = {
                "running": oc.is_running,
                "status": oc.status.value,
                "pid": oc.main_pid or 0,
                "process_count": oc.process_count,
                "installed": oc.installed,
                "exe_path": oc.exe_path,
            }
        except Exception:
            pass

        # Light (pc_sync) & OpenRGB
        light_info: Dict[str, Any] = {"available": False}
        try:
            from src.services.light_service import get_light_status
            light_info = await asyncio.to_thread(get_light_status)
        except Exception as exc:
            light_info = {"available": False, "error": str(exc)}

        openrgb_info = await asyncio.to_thread(_get_openrgb_status_sync)

        # VPN
        vpn_info: Dict[str, Any] = {"connected": False, "provider": "none"}
        try:
            from src.services.vpn_service import get_vpn_info_async
            vpn_info = await asyncio.wait_for(get_vpn_info_async(), timeout=3.0)
        except Exception as exc:
            vpn_info = {"connected": False, "provider": "none", "error": str(exc)}

        # Audio
        audio_info: Dict[str, Any] = {"volume": None, "muted": None}
        try:
            from src.services.system_service import get_volume, is_muted
            vol, muted = await asyncio.gather(
                asyncio.to_thread(get_volume),
                asyncio.to_thread(is_muted),
            )
            audio_info = {"volume": vol, "muted": muted}
        except Exception:
            pass

        # Pranks & security state
        def _collect_effects() -> Dict[str, bool]:
            from src.services.system_service import is_input_locked
            from src.services.bsod_service import is_bsod_running
            from src.services.lag_service import is_lag_active
            from src.services.screen_flip_service import is_screen_flipped
            from src.services.update_prank_service import is_fake_update_active
            from src.services.mouse_prank_service import is_invert_mouse_active
            return {
                "input_locked": is_input_locked(),
                "bsod": is_bsod_running(),
                "lag": is_lag_active(),
                "flip": is_screen_flipped(),
                "update": is_fake_update_active(),
                "mouse": is_invert_mouse_active(),
            }

        effects_info: Dict[str, bool] = {}
        try:
            effects_info = await asyncio.to_thread(_collect_effects)
        except Exception:
            pass

        # Bot uptime & PID
        bot_pid = os.getpid()
        try:
            proc_start = psutil.Process(bot_pid).create_time()
            uptime_sec = int(max(0.0, time.time() - proc_start))
        except Exception:
            uptime_sec = int(max(0.0, time.time() - self._start_time))

        payload = {
            "status": "ok",
            "cpu": cpu,
            "ram": vm.percent,
            "ram_used_gb": round(vm.used / (1024 ** 3), 1),
            "ram_total_gb": round(vm.total / (1024 ** 3), 1),
            "disk": disk_pct,
            "disk_free_gb": disk_free_gb,
            "disk_target": disk_target,
            "antigravity": ag_info,
            "opencode": oc_info,
            "active_account": ag_info["active_email"],
            "autorotate": ag_info["autorot"],
            "bot": {
                "pid": bot_pid,
                "uptime_seconds": uptime_sec,
                "port": self.port,
            },
            "pc_sync": light_info,
            "light": light_info,
            "openrgb": openrgb_info,
            "vpn": vpn_info,
            "audio": audio_info,
            "effects": effects_info,
        }
        return web.json_response(payload)

    # ------------------------------------------------------------------
    # Legacy Telegram WebApp Action
    # ------------------------------------------------------------------

    async def handle_api_action(self, request: web.Request) -> web.Response:
        data = await self._read_json(request)
        action = data.get("action")
        if not action:
            return web.json_response({"error": "invalid payload"}, status=400)

        logger.info("WebApp received action: %s", action)
        acc_mgr = self._get_account_manager()

        if action == "toggle_autorot":
            current = acc_mgr.is_auto_rotation_enabled()
            acc_mgr.set_auto_rotation(not current)
            return web.json_response({"success": True, "autorot": not current})

        if action == "rotate_acc":
            new_acc = await acc_mgr.rotate_next()
            return web.json_response({"success": True, "email": new_acc.email if new_acc else "none"})

        if action == "panic":
            from src.services.panic_service import cancel_all_effects
            try:
                await asyncio.to_thread(cancel_all_effects)
            except Exception as exc:
                logger.error("Panic failed: %s", exc)
            return web.json_response({"success": True, "action": "panic"})

        return web.json_response({"success": True, "action": action})

    # ------------------------------------------------------------------
    # Accounts & Quotas
    # ------------------------------------------------------------------

    async def handle_accounts_list(self, request: web.Request) -> web.Response:
        acc_mgr = self._get_account_manager()
        try:
            accounts = await acc_mgr.list_accounts()
            active = await acc_mgr.get_active_account()
            return web.json_response({
                "success": True,
                "accounts": [a.model_dump() for a in accounts],
                "active_email": active.email if active else None,
                "autorotate": acc_mgr.is_auto_rotation_enabled(),
                "thresholds": acc_mgr.get_rotation_thresholds(),
            })
        except Exception as exc:
            return web.json_response({"success": False, "error": str(exc)}, status=500)

    async def handle_accounts_select(self, request: web.Request) -> web.Response:
        data = await self._read_json(request)
        email = (data.get("email") or "").strip()
        if not email:
            return web.json_response({"success": False, "error": "email is required"}, status=400)
        acc_mgr = self._get_account_manager()
        try:
            ok = await acc_mgr.switch_account(email)
            return web.json_response({"success": ok, "email": email}, status=200 if ok else 400)
        except Exception as exc:
            return web.json_response({"success": False, "error": str(exc)}, status=500)

    async def handle_accounts_capture(self, request: web.Request) -> web.Response:
        acc_mgr = self._get_account_manager()
        try:
            res = await acc_mgr.capture_active_account()
            if not res:
                return web.json_response({"success": False, "account": None, "is_new": False})
            acc, is_new = res
            return web.json_response({
                "success": True,
                "account": acc.model_dump(),
                "is_new": is_new,
            })
        except Exception as exc:
            return web.json_response({"success": False, "error": str(exc)}, status=500)

    async def handle_accounts_autorotate(self, request: web.Request) -> web.Response:
        data = await self._read_json(request)
        if "enabled" not in data:
            return web.json_response({"success": False, "error": "enabled is required"}, status=400)
        enabled = bool(data["enabled"])
        acc_mgr = self._get_account_manager()
        acc_mgr.set_auto_rotation(enabled)
        return web.json_response({"success": True, "enabled": acc_mgr.is_auto_rotation_enabled()})

    async def handle_accounts_reserve(self, request: web.Request) -> web.Response:
        data = await self._read_json(request)
        email = (data.get("email") or "").strip()
        if not email:
            return web.json_response({"success": False, "error": "email is required"}, status=400)
        reserve = bool(data.get("reserve", True))
        acc_mgr = self._get_account_manager()
        new_val = acc_mgr.set_reserve_account(email, reserve)
        return web.json_response({"success": True, "email": email, "reserve": new_val})

    async def handle_accounts_thresholds(self, request: web.Request) -> web.Response:
        data = await self._read_json(request)
        acc_mgr = self._get_account_manager()
        try:
            fh = int(data["five_hour_pct"]) if "five_hour_pct" in data else None
            wk = int(data["weekly_pct"]) if "weekly_pct" in data else None
            en = bool(data["enabled"]) if "enabled" in data else None
        except Exception:
            return web.json_response({"success": False, "error": "invalid threshold values"}, status=400)
        res = acc_mgr.set_rotation_thresholds(five_hour_pct=fh, weekly_pct=wk, enabled=en)
        return web.json_response({"success": True, "thresholds": res})

    async def handle_quotas(self, request: web.Request) -> web.Response:
        tracker_data: Dict[str, Any] = {}
        try:
            from src.services.quota_reset_service import get_reset_tracker_data
            tracker_data = await asyncio.to_thread(get_reset_tracker_data)
        except Exception:
            tracker_data = {}
        try:
            from src.core.antigravity_client import AntigravityClient
            client = AntigravityClient(discovery=self._get_discovery())
            summary = await client.get_parsed_quota_summary()
            groups = {k: v.model_dump() for k, v in summary.items()}
            return web.json_response({"success": True, "groups": groups, "tracker": tracker_data})
        except Exception as exc:
            return web.json_response({"success": False, "groups": {}, "tracker": tracker_data, "error": str(exc)}, status=200)

    # ------------------------------------------------------------------
    # Process Control (Antigravity & OpenCode)
    # ------------------------------------------------------------------

    async def handle_antigravity_process(self, request: web.Request) -> web.Response:
        action = request.match_info.get("action")
        if action not in ("launch", "stop", "restart"):
            return web.json_response({"success": False, "error": "invalid action"}, status=400)
        try:
            from src.core.process_manager import AntigravityProcessManager
            pm = AntigravityProcessManager(discovery=self._get_discovery())
            if action == "launch":
                info = await pm.launch()
                return web.json_response({"success": True, "status": info.model_dump()})
            if action == "stop":
                ok = await pm.stop()
                info = await pm.get_status()
                return web.json_response({"success": ok, "status": info.model_dump()})
            info = await pm.restart()
            return web.json_response({"success": True, "status": info.model_dump()})
        except Exception as exc:
            return web.json_response({"success": False, "error": str(exc)}, status=500)

    async def handle_opencode_process(self, request: web.Request) -> web.Response:
        action = request.match_info.get("action")
        if action not in ("launch", "stop", "restart"):
            return web.json_response({"success": False, "error": "invalid action"}, status=400)
        try:
            from src.core.opencode_process_manager import OpenCodeProcessManager
            pm = OpenCodeProcessManager()
            if action == "launch":
                info = await pm.launch()
                return web.json_response({"success": True, "status": info.model_dump()})
            if action == "stop":
                ok = await pm.stop()
                info = await pm.get_status()
                return web.json_response({"success": ok, "status": info.model_dump()})
            info = await pm.restart()
            return web.json_response({"success": True, "status": info.model_dump()})
        except Exception as exc:
            return web.json_response({"success": False, "error": str(exc)}, status=500)

    # ------------------------------------------------------------------
    # Light (pc_sync) & OpenRGB
    # ------------------------------------------------------------------

    async def handle_light_status(self, request: web.Request) -> web.Response:
        try:
            from src.services.light_service import get_light_status
            light = await asyncio.to_thread(get_light_status)
            openrgb = await asyncio.to_thread(_get_openrgb_status_sync)
            return web.json_response({"success": True, **light, "openrgb": openrgb})
        except Exception as exc:
            return web.json_response({"success": False, "error": str(exc)}, status=500)

    async def handle_light_power(self, request: web.Request) -> web.Response:
        data = await self._read_json(request)
        if "on" not in data:
            return web.json_response({"success": False, "error": "on is required"}, status=400)
        on = bool(data["on"])
        try:
            from src.services.light_service import turn_strip_on, turn_strip_off
            ok = await asyncio.to_thread(turn_strip_on if on else turn_strip_off)
            return web.json_response({"success": bool(ok), "on": on})
        except Exception as exc:
            return web.json_response({"success": False, "error": str(exc)}, status=500)

    async def handle_light_mode(self, request: web.Request) -> web.Response:
        data = await self._read_json(request)
        mode = (data.get("mode") or "").strip()
        if not mode:
            return web.json_response({"success": False, "error": "mode is required"}, status=400)
        try:
            from src.services.light_service import set_mode
            ok = await asyncio.to_thread(set_mode, mode)
            return web.json_response({"success": bool(ok), "mode": mode})
        except Exception as exc:
            return web.json_response({"success": False, "error": str(exc)}, status=500)

    async def handle_light_preset(self, request: web.Request) -> web.Response:
        data = await self._read_json(request)
        preset = (data.get("preset") or "").strip()
        if not preset:
            return web.json_response({"success": False, "error": "preset is required"}, status=400)
        try:
            brightness = max(5, min(100, int(data.get("brightness", 100))))
        except Exception:
            brightness = 100
        try:
            from src.services.light_service import set_static_preset
            ok = await asyncio.to_thread(set_static_preset, preset, brightness)
            return web.json_response({"success": bool(ok), "preset": preset, "brightness": brightness})
        except Exception as exc:
            return web.json_response({"success": False, "error": str(exc)}, status=500)

    async def handle_light_color(self, request: web.Request) -> web.Response:
        data = await self._read_json(request)
        try:
            r = max(0, min(255, int(data["r"])))
            g = max(0, min(255, int(data["g"])))
            b = max(0, min(255, int(data["b"])))
        except Exception:
            return web.json_response({"success": False, "error": "r, g, b integers required"}, status=400)
        try:
            from src.services.light_service import set_static_color
            ok = await asyncio.to_thread(set_static_color, r, g, b)
            return web.json_response({"success": bool(ok), "color": [r, g, b]})
        except Exception as exc:
            return web.json_response({"success": False, "error": str(exc)}, status=500)

    async def handle_light_ambilight(self, request: web.Request) -> web.Response:
        data = await self._read_json(request)
        if "enabled" not in data:
            return web.json_response({"success": False, "error": "enabled is required"}, status=400)
        enabled = bool(data["enabled"])
        try:
            from src.services.light_service import enable_ambilight, disable_ambilight
            ok = await asyncio.to_thread(enable_ambilight if enabled else disable_ambilight)
            return web.json_response({"success": bool(ok), "enabled": enabled})
        except Exception as exc:
            return web.json_response({"success": False, "error": str(exc)}, status=500)

    async def handle_light_backend(self, request: web.Request) -> web.Response:
        from src.services.light_service import set_light_backend
        data = await self._read_json(request)
        backend = set_light_backend(str(data.get("backend", "usb")))
        return web.json_response({"success": True, "backend": backend})

    async def handle_light_sync_openrgb(self, request: web.Request) -> web.Response:
        from src.services.light_service import set_sync_openrgb
        data = await self._read_json(request)
        enabled = set_sync_openrgb(bool(data.get("enabled", True)))
        return web.json_response({"success": True, "sync_openrgb": enabled})

    async def handle_light_custom_effect(self, request: web.Request) -> web.Response:
        from src.services.light_service import start_custom_effect
        data = await self._read_json(request)
        mode = str(data.get("mode", "BREATHE"))
        c1 = data.get("color1") or [139, 92, 246]
        c2 = data.get("color2") or [236, 72, 153]
        speed = int(data.get("speed", 65))
        brightness = int(data.get("brightness", 90))
        backend = data.get("backend")
        res = await asyncio.to_thread(
            start_custom_effect,
            mode,
            (int(c1[0]), int(c1[1]), int(c1[2])),
            (int(c2[0]), int(c2[1]), int(c2[2])),
            speed,
            brightness,
            backend,
        )
        return web.json_response(res)

    async def handle_openrgb_status(self, request: web.Request) -> web.Response:
        status = await asyncio.to_thread(_get_openrgb_status_sync)
        return web.json_response({"success": True, **status})

    async def handle_openrgb_off(self, request: web.Request) -> web.Response:
        def _off() -> Dict[str, Any]:
            from src.services import openrgb_service  # type: ignore
            fn = getattr(openrgb_service, "turn_all_off", None) or getattr(openrgb_service, "turn_off", None)
            if not callable(fn):
                return {"success": False, "error": "turn_all_off not implemented"}
            res = fn()
            return res if isinstance(res, dict) else {"success": bool(res)}

        try:
            res = await asyncio.to_thread(_off)
            return web.json_response(res)
        except ImportError:
            return web.json_response({"success": False, "error": "openrgb_service not available"}, status=503)
        except Exception as exc:
            return web.json_response({"success": False, "error": str(exc)}, status=500)

    async def handle_openrgb_color(self, request: web.Request) -> web.Response:
        data = await self._read_json(request)
        try:
            r = max(0, min(255, int(data["r"])))
            g = max(0, min(255, int(data["g"])))
            b = max(0, min(255, int(data["b"])))
        except Exception:
            return web.json_response({"success": False, "error": "r, g, b integers required"}, status=400)

        def _set_color() -> Dict[str, Any]:
            from src.services import openrgb_service  # type: ignore
            fn = (
                getattr(openrgb_service, "set_all_color", None)
                or getattr(openrgb_service, "set_color", None)
                or getattr(openrgb_service, "set_static_color", None)
            )
            if not callable(fn):
                return {"success": False, "error": "set_all_color not implemented"}
            res = fn(r, g, b)
            if isinstance(res, dict):
                return {**res, "color": [r, g, b]}
            return {"success": bool(res), "color": [r, g, b]}

        try:
            res = await asyncio.to_thread(_set_color)
            return web.json_response(res)
        except ImportError:
            return web.json_response({"success": False, "error": "openrgb_service not available"}, status=503)
        except Exception as exc:
            return web.json_response({"success": False, "error": str(exc)}, status=500)

    async def handle_openrgb_auto_off(self, request: web.Request) -> web.Response:
        data = await self._read_json(request)
        if "enabled" not in data:
            return web.json_response({"success": False, "error": "Не передан параметр enabled"}, status=400)
        enabled = bool(data["enabled"])

        def _set_auto() -> bool:
            from src.services import openrgb_service  # type: ignore
            fn = getattr(openrgb_service, "set_openrgb_auto_off", None)
            return bool(fn(enabled)) if callable(fn) else False

        try:
            ok = await asyncio.to_thread(_set_auto)
            return web.json_response({"success": ok, "auto_off_enabled": enabled})
        except ImportError:
            return web.json_response({"success": False, "error": "Сервис OpenRGB недоступен"}, status=503)
        except Exception as exc:
            return web.json_response({"success": False, "error": str(exc)}, status=500)

    async def handle_openrgb_install(self, request: web.Request) -> web.Response:
        try:
            from src.services.openrgb_service import install_openrgb
            res = await asyncio.to_thread(install_openrgb)
            return web.json_response(res)
        except Exception as exc:
            return web.json_response({"success": False, "error": f"Ошибка установки OpenRGB: {exc}"}, status=500)

    async def handle_openrgb_start_server(self, request: web.Request) -> web.Response:
        try:
            from src.services.openrgb_service import start_openrgb_server
            res = await asyncio.to_thread(start_openrgb_server)
            return web.json_response(res)
        except Exception as exc:
            return web.json_response({"success": False, "error": f"Ошибка запуска OpenRGB SDK: {exc}"}, status=500)

    async def handle_ble_status(self, request: web.Request) -> web.Response:
        try:
            from src.services.ble_light_service import get_ble_status
            return web.json_response({"success": True, **get_ble_status()})
        except Exception as exc:
            return web.json_response({"success": False, "error": f"Ошибка Bluetooth-сервиса: {exc}"}, status=500)

    async def handle_ble_scan(self, request: web.Request) -> web.Response:
        data = await self._read_json(request)
        timeout = max(2.0, min(12.0, float(data.get("timeout", 5.0))))
        via = str(data.get("via", "pc")).strip().lower()
        try:
            from src.services.ble_light_service import scan_ble_lights
            res = await scan_ble_lights(timeout=timeout, via=via)
            return web.json_response(res)
        except Exception as exc:
            return web.json_response({"success": False, "error": f"Ошибка сканирования Bluetooth: {exc}"}, status=500)

    async def handle_ble_connect(self, request: web.Request) -> web.Response:
        data = await self._read_json(request)
        address = str(data.get("address", "")).strip()
        protocol = data.get("protocol")
        try:
            from src.services.ble_light_service import probe_and_select
            res = await probe_and_select(address, protocol_override=protocol)
            return web.json_response(res)
        except Exception as exc:
            return web.json_response({"success": False, "error": f"Ошибка подключения BLE: {exc}"}, status=500)

    async def handle_ble_power(self, request: web.Request) -> web.Response:
        data = await self._read_json(request)
        on = bool(data.get("on", True))
        protocol = data.get("protocol")
        try:
            from src.services.ble_light_service import set_ble_power
            res = await set_ble_power(on, protocol_override=protocol)
            return web.json_response(res)
        except Exception as exc:
            return web.json_response({"success": False, "error": f"Ошибка управления BLE-лентой: {exc}"}, status=500)

    async def handle_ble_color(self, request: web.Request) -> web.Response:
        data = await self._read_json(request)
        try:
            r = max(0, min(255, int(data["r"])))
            g = max(0, min(255, int(data["g"])))
            b = max(0, min(255, int(data["b"])))
        except Exception:
            return web.json_response({"success": False, "error": "Укажите корректные значения R, G, B (0–255)"}, status=400)
        protocol = data.get("protocol")
        try:
            from src.services.ble_light_service import set_ble_color
            res = await set_ble_color(r, g, b, protocol_override=protocol)
            return web.json_response(res)
        except Exception as exc:
            return web.json_response({"success": False, "error": f"Ошибка цвета BLE-ленты: {exc}"}, status=500)

    # ------------------------------------------------------------------
    # Screen, Audio, Power
    # ------------------------------------------------------------------

    async def handle_screenshot(self, request: web.Request) -> web.Response:
        try:
            from src.services.screen_service import take_screenshot
            img_bytes = await asyncio.to_thread(take_screenshot)
            if request.query.get("format") == "base64":
                encoded = base64.b64encode(img_bytes).decode("ascii")
                return web.json_response({"success": True, "format": "png", "data": encoded})
            return web.Response(body=img_bytes, content_type="image/png")
        except Exception as exc:
            return web.json_response({"success": False, "error": str(exc)}, status=500)

    async def handle_audio(self, request: web.Request) -> web.Response:
        action = request.match_info.get("action")
        if action not in ("up", "down", "mute"):
            return web.json_response({"success": False, "error": "invalid action"}, status=400)
        data = await self._read_json(request)
        try:
            step = max(1, min(100, int(data.get("step", 10))))
        except Exception:
            return web.json_response({"success": False, "error": "step must be an integer"}, status=400)
        try:
            from src.services.system_service import get_volume, set_volume, is_muted, toggle_mute

            def _do() -> Dict[str, Any]:
                if action == "up":
                    cur = get_volume()
                    new_vol = set_volume(min(100, cur + step))
                    return {"volume": new_vol, "muted": is_muted()}
                if action == "down":
                    cur = get_volume()
                    new_vol = set_volume(max(0, cur - step))
                    return {"volume": new_vol, "muted": is_muted()}
                muted = toggle_mute()
                return {"volume": get_volume(), "muted": muted}

            res = await asyncio.to_thread(_do)
            return web.json_response({"success": True, **res})
        except Exception as exc:
            return web.json_response({"success": False, "error": str(exc)}, status=500)

    async def handle_power(self, request: web.Request) -> web.Response:
        action = request.match_info.get("action")
        if action not in ("screen_off", "screen_on", "lock", "sleep", "reboot", "shutdown"):
            return web.json_response({"success": False, "error": "invalid power action"}, status=400)
        try:
            from src.services.system_service import (
                turn_off_display,
                turn_on_display,
                lock_workstation,
                sleep_pc,
                reboot_pc,
                shutdown_pc,
            )

            def _exec() -> bool:
                if action == "screen_off":
                    return bool(turn_off_display())
                if action == "screen_on":
                    return bool(turn_on_display())
                if action == "lock":
                    return bool(lock_workstation())
                if action == "sleep":
                    return bool(sleep_pc())
                if action == "reboot":
                    reboot_pc()
                    return True
                shutdown_pc()
                return True

            ok = await asyncio.to_thread(_exec)
            return web.json_response({"success": ok, "action": action})
        except Exception as exc:
            return web.json_response({"success": False, "error": str(exc)}, status=500)

    # ------------------------------------------------------------------
    # VPN
    # ------------------------------------------------------------------

    async def handle_vpn_status(self, request: web.Request) -> web.Response:
        try:
            from src.services.vpn_service import get_vpn_info_async
            info = await get_vpn_info_async()
            return web.json_response({"success": True, **info})
        except Exception as exc:
            return web.json_response({"success": False, "error": str(exc)}, status=500)

    async def handle_vpn_servers(self, request: web.Request) -> web.Response:
        try:
            from src.services.vpn_service import scan_vpn_servers_async
            res = await scan_vpn_servers_async(check_ping=False)
            return web.json_response(res)
        except Exception as exc:
            return web.json_response({"success": False, "error": f"Ошибка чтения серверов VPN: {exc}"}, status=500)

    async def handle_vpn_servers_scan(self, request: web.Request) -> web.Response:
        try:
            from src.services.vpn_service import scan_vpn_servers_async
            res = await scan_vpn_servers_async(check_ping=True)
            return web.json_response(res)
        except Exception as exc:
            return web.json_response({"success": False, "error": f"Ошибка сканирования серверов VPN: {exc}"}, status=500)

    async def handle_vpn_action(self, request: web.Request) -> web.Response:
        action = request.match_info.get("action")
        if action not in ("amnezia", "happ", "disconnect"):
            return web.json_response({"success": False, "error": "Неизвестное действие VPN"}, status=400)
        try:
            from src.services.vpn_service import (
                connect_amnezia_async,
                connect_happ_async,
                disconnect_all_vpns_async,
            )
            if action == "amnezia":
                res = await connect_amnezia_async()
            elif action == "happ":
                res = await connect_happ_async()
            else:
                res = await disconnect_all_vpns_async()
            ok = bool(res.get("success", True)) if isinstance(res, dict) else bool(res)
            err = None if ok else (res.get("message") or res.get("error") or "Не удалось выполнить операцию VPN")
            return web.json_response({"success": ok, "action": action, "result": res, "error": err})
        except Exception as exc:
            return web.json_response({"success": False, "error": f"Ошибка управления VPN: {exc}"}, status=500)

    # ------------------------------------------------------------------
    # Pranks, Security, Panic
    # ------------------------------------------------------------------

    def _run_prank_sync(self, kind: str, state: str) -> bool:
        if kind == "bsod":
            from src.services.bsod_service import start_bsod, stop_bsod
            return bool(start_bsod() if state == "start" else stop_bsod())
        if kind == "lag":
            from src.services.lag_service import start_fake_lag, stop_fake_lag
            return bool(start_fake_lag() if state == "start" else stop_fake_lag())
        if kind == "flip":
            from src.services.screen_flip_service import flip_screen_180, restore_screen_orientation
            return bool(flip_screen_180() if state == "start" else restore_screen_orientation())
        if kind == "update":
            from src.services.update_prank_service import start_fake_update, stop_fake_update
            return bool(start_fake_update() if state == "start" else stop_fake_update())
        from src.services.mouse_prank_service import start_invert_mouse, stop_invert_mouse
        return bool(start_invert_mouse() if state == "start" else stop_invert_mouse())

    async def handle_prank(self, request: web.Request) -> web.Response:
        kind = request.match_info.get("kind")
        state = request.match_info.get("state")
        if kind not in ("bsod", "lag", "flip", "update", "mouse") or state not in ("start", "stop"):
            return web.json_response({"success": False, "error": "Неизвестный тип или действие пранка"}, status=400)

        data = await self._read_json(request)
        try:
            duration = max(5, min(120, int(data.get("duration", 20))))
        except Exception:
            duration = 20

        old_task = self._prank_timers.pop(kind, None)
        if old_task and not old_task.done():
            old_task.cancel()

        try:
            ok = await asyncio.to_thread(self._run_prank_sync, kind, state)
            if ok and state == "start":
                async def _auto_revert(k: str, sec: int) -> None:
                    try:
                        await asyncio.sleep(sec)
                        await asyncio.to_thread(self._run_prank_sync, k, "stop")
                    except asyncio.CancelledError:
                        pass
                    except Exception:
                        pass

                self._prank_timers[kind] = asyncio.create_task(_auto_revert(kind, duration))
            return web.json_response({"success": ok, "kind": kind, "state": state, "duration": duration})
        except Exception as exc:
            return web.json_response({"success": False, "error": f"Не удалось выполнить эффект: {exc}"}, status=500)

    async def handle_security(self, request: web.Request) -> web.Response:
        action = request.match_info.get("action")
        if action not in ("lock_input", "unlock_input"):
            return web.json_response({"success": False, "error": "Некорректное действие безопасности"}, status=400)
        data = await self._read_json(request)
        try:
            duration = max(5, min(120, int(data.get("duration", 30))))
        except Exception:
            return web.json_response({"success": False, "error": "Длительность должна быть числом от 5 до 120 секунд"}, status=400)
        try:
            from src.services.system_service import lock_input, unlock_input
            ok = await asyncio.to_thread(
                (lambda: lock_input(duration=duration)) if action == "lock_input" else unlock_input
            )
            return web.json_response({"success": bool(ok), "action": action, "duration": duration})
        except Exception as exc:
            return web.json_response({"success": False, "error": f"Ошибка управления блокировкой ввода: {exc}"}, status=500)

    async def handle_panic(self, request: web.Request) -> web.Response:
        try:
            from src.services.panic_service import cancel_all_effects
            res = await asyncio.to_thread(cancel_all_effects)
            return web.json_response({"success": True, "result": res})
        except Exception as exc:
            return web.json_response({"success": False, "error": str(exc)}, status=500)

    # ------------------------------------------------------------------
    # Settings, Logs, Bot Restart
    # ------------------------------------------------------------------

    async def handle_settings_get(self, request: web.Request) -> web.Response:
        env_data = _read_env_dict(_ENV_PATH)
        autostart = await asyncio.to_thread(_check_autostart_status)
        return web.json_response({
            "success": True,
            "settings": {
                "DEFAULT_WORKSPACE": env_data.get("DEFAULT_WORKSPACE", settings.default_workspace),
                "STEP_POLL_INTERVAL": env_data.get("STEP_POLL_INTERVAL", str(settings.step_poll_interval)),
                "WEBAPP_PORT": env_data.get("WEBAPP_PORT", str(settings.webapp_port)),
                "AUTO_SCREENSHOT_ON_FINISH": env_data.get(
                    "AUTO_SCREENSHOT_ON_FINISH", str(settings.auto_screenshot_on_finish).lower()
                ),
                "AMNEZIA_EXE_PATH": env_data.get("AMNEZIA_EXE_PATH", settings.amnezia_exe_path),
                "VPN_INTERFACE_KEYWORDS": env_data.get(
                    "VPN_INTERFACE_KEYWORDS", ",".join(settings.vpn_interface_keywords)
                ),
                "ANTIGRAVITY_EXECUTABLE_PATH": env_data.get(
                    "ANTIGRAVITY_EXECUTABLE_PATH", settings.antigravity_executable_path or ""
                ),
                "TELEGRAM_PROXY_URL": env_data.get("TELEGRAM_PROXY_URL", settings.telegram_proxy_url or ""),
                "TELEGRAM_API_BASE": env_data.get("TELEGRAM_API_BASE", settings.telegram_api_base or ""),
                "TELEGRAM_BYPASS_MODE": env_data.get("TELEGRAM_BYPASS_MODE", getattr(settings, "telegram_bypass_mode", "auto")),
                "BYEDPI_ARGS": env_data.get("BYEDPI_ARGS", getattr(settings, "byedpi_args", None) or ""),
                "TELEGRAM_WEBAPP_URL": env_data.get("TELEGRAM_WEBAPP_URL", settings.telegram_webapp_url or ""),
                "ADMIN_USER_IDS": env_data.get(
                    "ADMIN_USER_IDS", ",".join(str(x) for x in settings.admin_user_ids)
                ),
                "TELEGRAM_BOT_TOKEN_MASKED": _mask_secret(env_data.get("TELEGRAM_BOT_TOKEN", settings.telegram_bot_token)),
                "GEMINI_API_KEY_MASKED": _mask_secret(env_data.get("GEMINI_API_KEY", settings.gemini_api_key)),
            },
            "autostart": autostart,
        })

    async def handle_settings_autostart(self, request: web.Request) -> web.Response:
        data = await self._read_json(request)
        enabled = bool(data.get("enabled", True))

        def _apply() -> Dict[str, Any]:
            startup_dir = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
            lnk_path = startup_dir / f"{_TASK_NAME}.lnk"
            if enabled:
                startup_dir.mkdir(parents=True, exist_ok=True)
                vbs = (_PROJECT_ROOT / "start_background.vbs").resolve()
                target = str(vbs) if vbs.is_file() else str((_PROJECT_ROOT / "PCBotController.exe").resolve())
                lnk_esc = str(lnk_path).replace("'", "''")
                work_esc = str(_PROJECT_ROOT).replace("'", "''")
                if vbs.is_file():
                    vbs_arg = str(vbs).replace('"', '')
                    ps = (
                        f"$ws = New-Object -ComObject WScript.Shell; "
                        f"$s = $ws.CreateShortcut('{lnk_esc}'); "
                        f"$s.TargetPath = 'wscript.exe'; "
                        f"$s.Arguments = '\"{vbs_arg}\"'; "
                        f"$s.WorkingDirectory = '{work_esc}'; $s.Save()"
                    )
                else:
                    ps = (
                        f"$ws = New-Object -ComObject WScript.Shell; "
                        f"$s = $ws.CreateShortcut('{lnk_esc}'); "
                        f"$s.TargetPath = '{target.replace(chr(39), chr(39)*2)}'; "
                        f"$s.WorkingDirectory = '{work_esc}'; $s.Save()"
                    )
                subprocess.run(
                    ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
                    capture_output=True,
                    timeout=6,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            else:
                if lnk_path.is_file():
                    try:
                        lnk_path.unlink()
                    except Exception:
                        pass
                try:
                    subprocess.run(
                        ["schtasks", "/Delete", "/TN", _TASK_NAME, "/F"],
                        capture_output=True,
                        timeout=4,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
                except Exception:
                    pass
            return _check_autostart_status()

        status = await asyncio.to_thread(_apply)
        return web.json_response({"success": True, "autostart": status})

    async def handle_settings_post(self, request: web.Request) -> web.Response:
        data = await self._read_json(request)
        if not data:
            return web.json_response({"success": False, "error": "empty payload"}, status=400)

        updates: Dict[str, str] = {}
        for key in _NON_SECRET_ENV_KEYS:
            if key in data and data[key] is not None:
                val = data[key]
                if isinstance(val, bool):
                    updates[key] = "true" if val else "false"
                elif isinstance(val, list):
                    updates[key] = ",".join(
                        str(x).replace("\r", "").replace("\n", "").strip()
                        for x in val
                        if str(x).strip()
                    )
                else:
                    updates[key] = str(val).replace("\r", "").replace("\n", "").strip()

        for key in _OPTIONAL_SECRET_ENV_KEYS:
            if key in data:
                val = str(data[key] or "").replace("\r", "").replace("\n", "").strip()
                if val and "..." not in val and not set(val).issubset({"*"}):
                    updates[key] = val

        if not updates:
            return web.json_response({"success": False, "error": "no valid settings provided"}, status=400)

        # Validate numeric / boolean / IDs before writing .env
        if "STEP_POLL_INTERVAL" in updates:
            try:
                poll_val = float(updates["STEP_POLL_INTERVAL"])
                if not (0.2 <= poll_val <= 3600.0):
                    return web.json_response(
                        {"success": False, "error": "STEP_POLL_INTERVAL must be between 0.2 and 3600"},
                        status=400,
                    )
                updates["STEP_POLL_INTERVAL"] = str(poll_val)
            except ValueError:
                return web.json_response(
                    {"success": False, "error": "STEP_POLL_INTERVAL must be a number"},
                    status=400,
                )

        if "WEBAPP_PORT" in updates:
            try:
                port_val = int(updates["WEBAPP_PORT"])
                if not (1 <= port_val <= 65535):
                    return web.json_response(
                        {"success": False, "error": "WEBAPP_PORT must be between 1 and 65535"},
                        status=400,
                    )
                updates["WEBAPP_PORT"] = str(port_val)
            except ValueError:
                return web.json_response(
                    {"success": False, "error": "WEBAPP_PORT must be an integer"},
                    status=400,
                )

        if "ADMIN_USER_IDS" in updates:
            raw_ids = [p.strip() for p in updates["ADMIN_USER_IDS"].split(",") if p.strip()]
            try:
                parsed_ids = [int(p) for p in raw_ids]
            except ValueError:
                return web.json_response(
                    {"success": False, "error": "ADMIN_USER_IDS must be comma-separated integers"},
                    status=400,
                )
            updates["ADMIN_USER_IDS"] = ",".join(str(x) for x in parsed_ids)

        try:
            await asyncio.to_thread(_write_env_updates, _ENV_PATH, updates)
            # Reflect non-secret updates in memory
            if "DEFAULT_WORKSPACE" in updates:
                settings.default_workspace = updates["DEFAULT_WORKSPACE"]
            if "STEP_POLL_INTERVAL" in updates:
                settings.step_poll_interval = float(updates["STEP_POLL_INTERVAL"])
            if "AUTO_SCREENSHOT_ON_FINISH" in updates:
                settings.auto_screenshot_on_finish = updates["AUTO_SCREENSHOT_ON_FINISH"].lower() in ("1", "true", "yes")
            if "AMNEZIA_EXE_PATH" in updates:
                settings.amnezia_exe_path = updates["AMNEZIA_EXE_PATH"]
            if "VPN_INTERFACE_KEYWORDS" in updates:
                settings.vpn_interface_keywords = [
                    x.strip() for x in updates["VPN_INTERFACE_KEYWORDS"].split(",") if x.strip()
                ]
            if "ADMIN_USER_IDS" in updates:
                settings.admin_user_ids = [int(x) for x in updates["ADMIN_USER_IDS"].split(",") if x]
            return web.json_response({"success": True, "updated": sorted(updates.keys())})
        except Exception as exc:
            return web.json_response({"success": False, "error": str(exc)}, status=500)

    async def handle_settings_reveal(self, request: web.Request) -> web.Response:
        data = await self._read_json(request)
        field = str(data.get("field", "")).strip() if isinstance(data, dict) else ""
        if field not in ("TELEGRAM_BOT_TOKEN", "GEMINI_API_KEY", "ADMIN_USER_IDS"):
            return web.json_response({"success": False, "error": "Недопустимое поле"}, status=400)
        env_data = _read_env_dict(_ENV_PATH)
        val = env_data.get(field, "")
        if not val and field == "TELEGRAM_BOT_TOKEN":
            val = settings.telegram_bot_token or ""
        elif not val and field == "ADMIN_USER_IDS":
            val = ",".join(str(x) for x in settings.admin_user_ids)
        return web.json_response({"success": True, "field": field, "value": val})

    async def handle_logs(self, request: web.Request) -> web.Response:
        try:
            lines_count = max(1, min(2000, int(request.query.get("lines", "100"))))
        except Exception:
            lines_count = 100

        if not _BOT_LOG_PATH.is_file():
            return web.json_response({"success": True, "lines": [], "text": ""})

        def _read_tail() -> List[str]:
            content = _BOT_LOG_PATH.read_text(encoding="utf-8", errors="replace")
            all_lines = content.splitlines()
            return all_lines[-lines_count:]

        try:
            tail = await asyncio.to_thread(_read_tail)
            return web.json_response({
                "success": True,
                "lines": tail,
                "text": "\n".join(tail),
                "count": len(tail),
            })
        except Exception as exc:
            return web.json_response({"success": False, "error": str(exc)}, status=500)

    async def handle_bot_restart(self, request: web.Request) -> web.Response:
        async def _delayed_restart():
            await asyncio.sleep(0.5)
            try:
                res = subprocess.run(
                    ["schtasks", "/Query", "/TN", _TASK_NAME],
                    capture_output=True,
                    timeout=3,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                if res.returncode == 0:
                    subprocess.Popen(
                        [
                            "powershell",
                            "-NoProfile",
                            "-WindowStyle",
                            "Hidden",
                            "-Command",
                            f"Start-Sleep -Seconds 1; Start-ScheduledTask -TaskName '{_TASK_NAME}'",
                        ],
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
                        | getattr(subprocess, "DETACHED_PROCESS", 0),
                    )
                else:
                    python_exe = sys.executable
                    main_py = str(_PROJECT_ROOT / "src" / "main.py")
                    subprocess.Popen(
                        [
                            "powershell",
                            "-NoProfile",
                            "-WindowStyle",
                            "Hidden",
                            "-Command",
                            f"Start-Sleep -Seconds 1; Start-Process -FilePath '{python_exe}' -ArgumentList '\"{main_py}\"' -WorkingDirectory '{_PROJECT_ROOT}' -WindowStyle Hidden",
                        ],
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
                        | getattr(subprocess, "DETACHED_PROCESS", 0),
                    )
            except Exception as exc:
                logger.error("Failed to spawn restart helper: %s", exc)
            finally:
                os._exit(0)

        asyncio.create_task(_delayed_restart())
        return web.json_response({"success": True, "message": "Restarting bot..."})

    # ------------------------------------------------------------------
    # Universal Application Discovery & Launcher
    # ------------------------------------------------------------------

    async def handle_apps_list(self, request: web.Request) -> web.Response:
        query = (request.query.get("q") or "").strip()
        refresh = request.query.get("refresh", "0") in ("1", "true", "yes")
        try:
            from src.services.app_launcher_service import discover_core_tools, search_apps
            core, apps = await asyncio.gather(
                asyncio.to_thread(discover_core_tools, refresh),
                asyncio.to_thread(search_apps, query, 50, False),
            )
            return web.json_response({"success": True, "core": core, "apps": apps, "count": len(apps)})
        except Exception as exc:
            logger.error("handle_apps_list error: %s", exc)
            return web.json_response({"success": False, "error": str(exc)}, status=500)

    async def handle_apps_launch(self, request: web.Request) -> web.Response:
        try:
            data = await request.json()
        except Exception:
            return web.json_response({"success": False, "error": "Invalid JSON body"}, status=400)
        if not isinstance(data, dict):
            return web.json_response({"success": False, "error": "JSON object expected"}, status=400)

        target = str(data.get("target") or "").strip()
        args = str(data.get("args") or "").strip()
        if not target:
            return web.json_response({"success": False, "error": "Field 'target' is required"}, status=400)

        try:
            from src.services.app_launcher_service import launch_app
            res = await asyncio.to_thread(launch_app, target, args)
            status_code = 200 if res.get("success") else 404
            return web.json_response(res, status=status_code)
        except Exception as exc:
            logger.error("handle_apps_launch error: %s", exc)
            return web.json_response({"success": False, "error": str(exc)}, status=500)

    # ------------------------------------------------------------------
    # Telegram Anti-Blockade Bypass (Proxy, Cloudflare, ByeDPI, Combined)
    # ------------------------------------------------------------------

    async def handle_bypass_status(self, request: web.Request) -> web.Response:
        from src.bot.proxy import BYPASS_MODES, build_bypass_candidates, check_port_open, LOCAL_PROXY_CANDIDATES
        env_data = _read_env_dict(_ENV_PATH)
        mode = env_data.get("TELEGRAM_BYPASS_MODE", getattr(settings, "telegram_bypass_mode", "auto"))
        api_base = env_data.get("TELEGRAM_API_BASE", settings.telegram_api_base or "")
        proxy_url = env_data.get("TELEGRAM_PROXY_URL", settings.telegram_proxy_url or "")
        byedpi_args = env_data.get("BYEDPI_ARGS", getattr(settings, "byedpi_args", None) or "")
        candidates = build_bypass_candidates(mode=mode, configured_proxy=proxy_url or None, configured_api_base=api_base or None)
        local_ports = [
            {"host": h, "port": p, "url": u, "label": lbl, "open": check_port_open(h, p)}
            for h, p, u, lbl in LOCAL_PROXY_CANDIDATES
        ]
        return web.json_response({
            "success": True,
            "mode": mode,
            "available_modes": list(BYPASS_MODES),
            "api_base": api_base,
            "proxy_url": proxy_url,
            "byedpi_args": byedpi_args,
            "candidates": [
                {"mode": c.mode, "label": c.label, "proxy_url": c.proxy_url, "api_base": c.api_base}
                for c in candidates
            ],
            "local_ports": local_ports,
        })

    async def handle_bypass_probe(self, request: web.Request) -> web.Response:
        from src.bot.proxy import probe_all_bypass_routes
        data = await self._read_json(request)
        env_data = _read_env_dict(_ENV_PATH)
        mode = (data.get("mode") if isinstance(data, dict) else None) or env_data.get(
            "TELEGRAM_BYPASS_MODE", getattr(settings, "telegram_bypass_mode", "auto")
        )
        proxy_url = (data.get("proxy_url") if isinstance(data, dict) else None)
        if proxy_url is None:
            proxy_url = env_data.get("TELEGRAM_PROXY_URL", settings.telegram_proxy_url or "") or None
        api_base = (data.get("api_base") if isinstance(data, dict) else None)
        if api_base is None:
            api_base = env_data.get("TELEGRAM_API_BASE", settings.telegram_api_base or "") or None
        token = env_data.get("TELEGRAM_BOT_TOKEN", settings.telegram_bot_token)
        results = await probe_all_bypass_routes(
            token=token,
            mode=mode,
            configured_proxy=proxy_url,
            configured_api_base=api_base,
            timeout=4.5,
        )
        return web.json_response({"success": True, "mode": mode, "results": results})

    async def handle_bypass_auto_setup(self, request: web.Request) -> web.Response:
        import json as _json
        import shutil as _shutil
        import urllib.request as _req
        import zipfile as _zf
        from src.bot.proxy import probe_all_bypass_routes
        from src.services import proxy_service

        steps: list[str] = []
        byedpi_dir = Path(_PROJECT_ROOT) / "tools" / "byedpi"
        byedpi_dir.mkdir(parents=True, exist_ok=True)

        def _ensure_ciadpi() -> Optional[str]:
            for cand in (byedpi_dir / "ciadpi.exe", Path(_PROJECT_ROOT) / "ciadpi.exe"):
                if cand.is_file():
                    return str(cand)
            fn_find = getattr(proxy_service, "find_ciadpi_path", None) or getattr(proxy_service, "get_ciadpi_path", None)
            if callable(fn_find):
                found = fn_find()
                if found and Path(found).is_file():
                    return str(found)

            api_url = "https://api.github.com/repos/hufrea/byedpi/releases/latest"
            req = _req.Request(api_url, headers={"User-Agent": "PCBotController/1.0"})
            with _req.urlopen(req, timeout=20) as resp:
                rel = _json.loads(resp.read().decode("utf-8"))
            dl_url = None
            for asset in rel.get("assets", []):
                name = str(asset.get("name", "")).lower()
                if ("x86_64" in name or "win64" in name) and "mingw" in name and name.endswith(".zip"):
                    dl_url = asset.get("browser_download_url")
                    break
            if not dl_url:
                for asset in rel.get("assets", []):
                    name = str(asset.get("name", "")).lower()
                    if ("x86_64" in name or "win64" in name or "windows" in name) and name.endswith(".zip"):
                        dl_url = asset.get("browser_download_url")
                        break
            if not dl_url:
                return None

            zip_path = byedpi_dir / "byedpi.zip"
            req_dl = _req.Request(dl_url, headers={"User-Agent": "PCBotController/1.0"})
            with _req.urlopen(req_dl, timeout=45) as resp, open(zip_path, "wb") as out:
                _shutil.copyfileobj(resp, out)
            with _zf.ZipFile(zip_path, "r") as z:
                z.extractall(byedpi_dir)
            zip_path.unlink(missing_ok=True)
            for p in byedpi_dir.rglob("ciadpi*.exe"):
                target = byedpi_dir / "ciadpi.exe"
                if p != target:
                    _shutil.copy2(p, target)
                return str(target)
            return None

        ciadpi_path = await asyncio.to_thread(_ensure_ciadpi)
        if ciadpi_path:
            steps.append(f"ByeDPI (ciadpi.exe) готов: {ciadpi_path}")
            start_fn = getattr(proxy_service, "start_proxy", None) or getattr(proxy_service, "ensure_proxy_running", None)
            if callable(start_fn):
                try:
                    await asyncio.to_thread(start_fn)
                    steps.append("Локальный SOCKS5-прокси (127.0.0.1:10800) запущен.")
                except Exception as exc:
                    steps.append(f"Не удалось запустить ciadpi: {exc}")
        else:
            steps.append("Не удалось скачать ByeDPI автоматически — проверьте доступ к GitHub или укажите свой прокси/Cloudflare Worker.")

        env_data = _read_env_dict(_ENV_PATH)
        api_base = env_data.get("TELEGRAM_API_BASE", settings.telegram_api_base or "") or None
        proxy_url = env_data.get("TELEGRAM_PROXY_URL", settings.telegram_proxy_url or "") or None
        token = env_data.get("TELEGRAM_BOT_TOKEN", settings.telegram_bot_token)

        results = await probe_all_bypass_routes(
            token=token,
            mode="auto",
            configured_proxy=proxy_url,
            configured_api_base=api_base,
            timeout=5.0,
        )

        working = [r for r in results if r.get("ok")]
        if working:
            best_mode = working[0].get("mode", "auto")
            await asyncio.to_thread(_write_env_updates, _ENV_PATH, {"TELEGRAM_BYPASS_MODE": best_mode})
            steps.append(f"Рабочий канал найден: «{working[0].get('label', best_mode)}». Режим сохранён в .env.")
            summary = f"Готово! Выбран рабочий канал: {working[0].get('label', best_mode)}."
        else:
            await asyncio.to_thread(_write_env_updates, _ENV_PATH, {"TELEGRAM_BYPASS_MODE": "combined"})
            steps.append("Прямой доступ и локальный прокси не ответили. Вставлен режим «combined». Укажите TELEGRAM_API_BASE (Cloudflare Worker) или внешний SOCKS5 прокси.")
            summary = "Ни один канал не ответил. Вставьте адрес Cloudflare Worker или прокси в поля ниже."

        return web.json_response({
            "success": True,
            "summary": summary,
            "steps": steps,
            "results": results,
        })

    async def handle_updater_status(self, request: web.Request) -> web.Response:
        from src.services.updater_service import get_current_version, FIXED_GITHUB_REPO, is_auto_update_enabled
        return web.json_response({
            "success": True,
            "current_version": get_current_version(),
            "repo": FIXED_GITHUB_REPO,
            "auto_check": is_auto_update_enabled(),
        })

    async def handle_updater_releases(self, request: web.Request) -> web.Response:
        from src.services.updater_service import list_releases, FIXED_GITHUB_REPO
        res = await asyncio.to_thread(list_releases, FIXED_GITHUB_REPO)
        return web.json_response(res)

    async def handle_updater_auto_check(self, request: web.Request) -> web.Response:
        from src.services.updater_service import set_auto_update_enabled
        data = await self._read_json(request)
        enabled = bool(data.get("enabled", True)) if isinstance(data, dict) else True
        set_auto_update_enabled(enabled)
        await asyncio.to_thread(_write_env_updates, _ENV_PATH, {"AUTO_UPDATE_CHECK": "true" if enabled else "false"})
        return web.json_response({"success": True, "auto_check": enabled})

    async def handle_updater_check(self, request: web.Request) -> web.Response:
        from src.services.updater_service import check_for_updates, FIXED_GITHUB_REPO
        res = await asyncio.to_thread(check_for_updates, FIXED_GITHUB_REPO)
        return web.json_response(res)

    async def handle_updater_apply(self, request: web.Request) -> web.Response:
        from src.services.updater_service import apply_update, FIXED_GITHUB_REPO
        data = await self._read_json(request)
        tag_name = str(data.get("tag_name", "")).strip() if isinstance(data, dict) else ""
        res = await asyncio.to_thread(apply_update, FIXED_GITHUB_REPO, tag_name or None)
        return web.json_response(res)

    # ------------------------------------------------------------------
    # Server Lifecycle
    # ------------------------------------------------------------------

    async def start(self):
        self.runner = web.AppRunner(self.app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", self.port)
        await site.start()
        logger.info("WebApp Server running at http://127.0.0.1:%d", self.port)

    async def stop(self):
        if self.runner:
            await self.runner.cleanup()
            logger.info("WebApp Server stopped.")
