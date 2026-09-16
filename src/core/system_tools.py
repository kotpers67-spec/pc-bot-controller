import asyncio
import io
import os
import shutil
import subprocess
from typing import Dict, Any, Tuple
from PIL import ImageGrab
import psutil

class SystemTools:
    """
    Direct system operations for the Windows 11 host:
    PowerShell runner, desktop screenshot capture, and hardware diagnostics.
    """

    @staticmethod
    async def run_powershell(command: str, cwd: str = "F:\\", timeout: int = 180) -> Tuple[int, str, str]:
        """
        Executes a command via PowerShell with timeout.
        """
        def _exec():
            return subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command],
                cwd=cwd if os.path.exists(cwd) else "F:\\",
                capture_output=True,
                text=True,
                timeout=timeout,
                encoding="utf-8",
                errors="replace"
            )

        try:
            res = await asyncio.to_thread(_exec)
            return res.returncode, res.stdout.strip(), res.stderr.strip()
        except subprocess.TimeoutExpired:
            return -1, "", f"Execution timed out after {timeout} seconds."
        except Exception as e:
            return -1, "", str(e)

    @staticmethod
    async def capture_screenshot(quality: int = 85) -> bytes:
        """
        Captures the primary monitor screen and returns JPEG bytes.
        Attaches the current thread to the active input desktop session.
        """
        def _snap():
            try:
                import ctypes
                user32 = ctypes.windll.user32
                DESKTOP_ALL = 0x01FF
                hdesk = user32.OpenInputDesktop(0, False, DESKTOP_ALL)
                if hdesk:
                    user32.SetThreadDesktop(hdesk)

                img = ImageGrab.grab(all_screens=True)
                if img.width > 1920:
                    scale = 1920 / img.width
                    new_size = (1920, int(img.height * scale))
                    img = img.resize(new_size)
                buf = io.BytesIO()
                img.convert("RGB").save(buf, format="JPEG", quality=quality, optimize=True)
                return buf.getvalue()
            except Exception as e:
                # If desktop is locked/headless, generate a clean fallback info card
                from PIL import Image, ImageDraw
                img = Image.new("RGB", (800, 300), color=(30, 30, 30))
                draw = ImageDraw.Draw(img)
                draw.rectangle([(10, 10), (790, 290)], outline=(80, 80, 80), width=2)
                text = f"Screen capture error:\n{str(e)}\n\n(Session might be locked or running without active desktop)"
                draw.text((40, 100), text, fill=(220, 220, 220))
                buf = io.BytesIO()
                img.save(buf, format="JPEG", quality=quality)
                return buf.getvalue()

        return await asyncio.to_thread(_snap)

    @staticmethod
    def get_system_metrics() -> Dict[str, Any]:
        """
        Returns CPU, RAM, and Disk space for C: and F:.
        """
        cpu_percent = psutil.cpu_percent(interval=None)
        mem = psutil.virtual_memory()

        disks = {}
        for d in ["C:", "F:"]:
            if os.path.exists(d):
                usage = shutil.disk_usage(d)
                disks[d] = {
                    "total_gb": round(usage.total / (1024**3), 1),
                    "free_gb": round(usage.free / (1024**3), 1),
                    "percent_free": round((usage.free / usage.total) * 100, 1)
                }

        return {
            "cpu_percent": cpu_percent,
            "ram_used_gb": round((mem.total - mem.available) / (1024**3), 1),
            "ram_total_gb": round(mem.total / (1024**3), 1),
            "ram_percent": mem.percent,
            "disks": disks
        }

    @staticmethod
    async def get_git_diff(workspace: str) -> str:
        """
        Gets short git status and diff for the workspace directory.
        """
        code, out, _ = await SystemTools.run_powershell("git status -s; git diff --stat", cwd=workspace, timeout=10)
        return out if code == 0 and out else "No git changes or not a git repository."
