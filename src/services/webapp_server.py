"""
Lightweight WebApp Backend Server for Telegram Mini App.
Runs locally on aiohttp.web, providing real-time telemetry APIs and serving dashboard.html.
"""
import asyncio
import json
import logging
import os
import shutil
from typing import Optional
from aiohttp import web
import psutil

from src.core.config import settings

logger = logging.getLogger(__name__)

class WebAppServer:
    def __init__(self, discovery_service=None, account_manager=None, port: int = 8090):
        self.discovery = discovery_service
        self.account_manager = account_manager
        self.port = port
        self.app = web.Application()
        self.runner: Optional[web.AppRunner] = None
        self._setup_routes()

    def _setup_routes(self):
        self.app.router.add_get("/", self.handle_index)
        self.app.router.add_get("/dashboard", self.handle_index)
        self.app.router.add_get("/api/status", self.handle_api_status)
        self.app.router.add_post("/api/action", self.handle_api_action)

    async def handle_index(self, request: web.Request) -> web.Response:
        html_path = os.path.join(
            os.path.dirname(os.path.dirname(__file__)),
            "web",
            "dashboard.html"
        )
        if not os.path.exists(html_path):
            return web.Response(text="Dashboard HTML not found", status=404)
        with open(html_path, "r", encoding="utf-8") as f:
            content = f.read()
        return web.Response(text=content, content_type="text/html")

    async def handle_api_status(self, request: web.Request) -> web.Response:
        # System metrics
        cpu = psutil.cpu_percent(interval=None)
        vm = psutil.virtual_memory()

        disk_target = "F:\\" if os.path.exists("F:\\") else "C:\\"
        try:
            du = shutil.disk_usage(disk_target)
            disk_pct = ((du.total - du.free) / du.total) * 100
            disk_free_gb = du.free / (1024 ** 3)
        except Exception:
            disk_pct = 0.0
            disk_free_gb = 0.0

        # Antigravity status
        ag_info = {
            "running": False,
            "pid": 0,
            "port": 0,
            "active_email": "Не определен",
            "autorot": False
        }
        if self.discovery:
            try:
                inst = await self.discovery.get_instance()
                if inst:
                    ag_info["running"] = True
                    ag_info["pid"] = inst.pid
                    ag_info["port"] = inst.port
            except Exception:
                pass

        if self.account_manager:
            try:
                acc = self.account_manager.get_active_account()
                if acc:
                    ag_info["active_email"] = acc.email
                ag_info["autorot"] = self.account_manager.is_auto_rotate_enabled()
            except Exception:
                pass

        payload = {
            "status": "ok",
            "cpu": cpu,
            "ram": vm.percent,
            "ram_used_gb": round(vm.used / (1024 ** 3), 1),
            "ram_total_gb": round(vm.total / (1024 ** 3), 1),
            "disk": disk_pct,
            "disk_free_gb": round(disk_free_gb, 1),
            "antigravity": ag_info
        }
        return web.json_response(payload)

    async def handle_api_action(self, request: web.Request) -> web.Response:
        try:
            data = await request.json()
            action = data.get("action")
        except Exception:
            return web.json_response({"error": "invalid payload"}, status=400)

        logger.info("WebApp received action: %s", action)

        if action == "toggle_autorot" and self.account_manager:
            current = self.account_manager.is_auto_rotate_enabled()
            self.account_manager.set_auto_rotate(not current)
            return web.json_response({"success": True, "autorot": not current})

        elif action == "rotate_acc" and self.account_manager:
            new_acc = self.account_manager.rotate_next_account()
            return web.json_response({"success": True, "email": new_acc.email if new_acc else "none"})

        elif action == "panic":
            from src.services.panic_service import panic_reset
            try:
                await panic_reset()
            except Exception as e:
                logger.error("Panic failed: %s", e)
            return web.json_response({"success": True, "action": "panic"})

        return web.json_response({"success": True, "action": action})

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
