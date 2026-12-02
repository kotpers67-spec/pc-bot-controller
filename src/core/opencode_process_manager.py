\
\
\
\
\
\
\
from __future__ import annotations
from enum import Enum
import asyncio
import logging
import os
import subprocess
import time
from pathlib import Path
from typing import List, Optional
import psutil
from pydantic import BaseModel
logger = logging.getLogger(__name__)
_EXE_NAMES = {"opencode.exe"}
_CANDIDATE_EXE_PATHS: List[Path] = [
    Path(os.environ.get("LOCALAPPDATA", r"C:\Users\kotpe\AppData\Local"))
    / "Programs" / "ai.opencode.desktop" / "OpenCode.exe",
    Path(r"C:\Program Files\OpenCode\OpenCode.exe"),
    Path(r"C:\Program Files (x86)\OpenCode\OpenCode.exe"),
    Path(os.environ.get("LOCALAPPDATA", r"C:\Users\kotpe\AppData\Local"))
    / "Programs" / "opencode" / "OpenCode.exe",
]
class OpenCodeStatus(str, Enum):
    STOPPED = "STOPPED"
    STARTING = "STARTING"
    RUNNING = "RUNNING"
    STOPPING = "STOPPING"
class OpenCodeProcessInfo(BaseModel):
    status: OpenCodeStatus
    main_pid: Optional[int] = None
    process_count: int = 0
    exe_path: Optional[str] = None
    installed: bool = False
    @property
    def is_running(self) -> bool:
        return (
            self.status in (OpenCodeStatus.RUNNING, OpenCodeStatus.STARTING)
            or self.main_pid is not None
        )
    @property
    def is_stopped(self) -> bool:
        return self.status == OpenCodeStatus.STOPPED
class OpenCodeProcessManager:
    def __init__(self, exe_path: Optional[str] = None):
        self._explicit_exe = Path(exe_path) if exe_path else None
        self._transition_status: Optional[OpenCodeStatus] = None
        self._transition_timestamp: float = 0.0
    @staticmethod
    def is_pid_running(pid: int) -> bool:
        try:
            proc = psutil.Process(pid)
            return proc.is_running() and proc.status() != psutil.STATUS_ZOMBIE
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            return False
    def find_all_processes(self) -> List[psutil.Process]:
        found: List[psutil.Process] = []
        for proc in psutil.process_iter(["pid", "name"]):
            try:
                name = (proc.info.get("name") or "").strip().lower()
                if name in _EXE_NAMES:
                    found.append(proc)
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue
        return found
    def find_main_process(self) -> Optional[psutil.Process]:
        candidates: List[psutil.Process] = []
        for proc in self.find_all_processes():
            try:
                cmdline = proc.cmdline() or []
                if any(arg.startswith("--type=") for arg in cmdline):
                    continue
                candidates.append(proc)
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue
        if not candidates:
            return None
        try:
            candidates.sort(key=lambda p: p.create_time())
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
        return candidates[0]
    def resolve_exe_path(self) -> Optional[Path]:
        if self._explicit_exe and self._explicit_exe.is_file():
            return self._explicit_exe
        for candidate in _CANDIDATE_EXE_PATHS:
            if candidate.is_file():
                return candidate
        main = self.find_main_process()
        if main is not None:
            try:
                exe = Path(main.exe())
                if exe.is_file():
                    return exe
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
        try:
            from src.services.app_launcher_service import find_executable
            discovered = find_executable(["OpenCode.exe", "OpenCode"])
            if discovered:
                return discovered
        except Exception:
            pass
        return None
    async def get_status(self) -> OpenCodeProcessInfo:
        main_proc = await asyncio.to_thread(self.find_main_process)
        all_procs = await asyncio.to_thread(self.find_all_processes)
        exe = await asyncio.to_thread(self.resolve_exe_path)
        exe_str = str(exe) if exe else None
        installed = bool(exe)
        if main_proc is None:
            now = time.time()
            if (
                self._transition_status == OpenCodeStatus.STOPPING
                and (now - self._transition_timestamp) < 15.0
            ):
                status = OpenCodeStatus.STOPPING
            else:
                status = OpenCodeStatus.STOPPED
            return OpenCodeProcessInfo(
                status=status,
                main_pid=None,
                process_count=len(all_procs),
                exe_path=exe_str,
                installed=installed,
            )
        now = time.time()
        if (
            self._transition_status == OpenCodeStatus.STARTING
            and (now - self._transition_timestamp) < 20.0
        ):
            status = OpenCodeStatus.STARTING
        elif (
            self._transition_status == OpenCodeStatus.STOPPING
            and (now - self._transition_timestamp) < 15.0
        ):
            status = OpenCodeStatus.STOPPING
        else:
            status = OpenCodeStatus.RUNNING
        return OpenCodeProcessInfo(
            status=status,
            main_pid=main_proc.pid,
            process_count=len(all_procs),
            exe_path=exe_str,
            installed=installed,
        )
    async def launch(self, timeout_sec: float = 25.0) -> OpenCodeProcessInfo:
        current = await self.get_status()
        if current.is_running:
            logger.info("OpenCode is already running (PID: %s)", current.main_pid)
            return current
        exe = await asyncio.to_thread(self.resolve_exe_path)
        if exe is None:
            logger.error("OpenCode executable not found in known locations")
            return await self.get_status()
        logger.info("Launching OpenCode from %s", exe)
        self._transition_status = OpenCodeStatus.STARTING
        self._transition_timestamp = time.time()
        def _spawn() -> None:
            creationflags = 0
            if os.name == "nt":
                creationflags = (
                    getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
                    | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
                )
            subprocess.Popen(
                [str(exe)],
                cwd=str(exe.parent),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                creationflags=creationflags,
            )
        try:
            await asyncio.to_thread(_spawn)
        except Exception as exc:
            logger.error("Failed to launch OpenCode: %s", exc)
            self._transition_status = None
            return await self.get_status()
        loop = asyncio.get_event_loop()
        started = loop.time()
        while (loop.time() - started) < timeout_sec:
            await asyncio.sleep(1.0)
            main_proc = await asyncio.to_thread(self.find_main_process)
            if main_proc is not None:
                self._transition_status = None
                logger.info("OpenCode launched successfully (PID: %s)", main_proc.pid)
                return await self.get_status()
        self._transition_status = None
        logger.warning("OpenCode launch timed out after %.1f seconds", timeout_sec)
        return await self.get_status()
    @staticmethod
    def _graceful_kill_pid(pid: int) -> None:
        if os.name == "nt":
            try:
                subprocess.run(
                    ["taskkill", "/PID", str(pid)],
                    capture_output=True,
                    timeout=5.0,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
                )
            except Exception as exc:
                logger.debug("taskkill graceful failed for PID %d: %s", pid, exc)
        else:
            try:
                psutil.Process(pid).terminate()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
    @staticmethod
    def _force_kill_tree_pid(pid: int) -> None:
        if os.name == "nt":
            try:
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(pid)],
                    capture_output=True,
                    timeout=8.0,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
                )
            except Exception as exc:
                logger.debug("taskkill /F /T failed for PID %d: %s", pid, exc)
        try:
            parent = psutil.Process(pid)
            for child in parent.children(recursive=True):
                try:
                    child.kill()
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass
            parent.kill()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    async def stop(self, graceful_timeout: float = 5.0, force: bool = True) -> bool:
        self._transition_status = OpenCodeStatus.STOPPING
        self._transition_timestamp = time.time()
        try:
            main_proc = await asyncio.to_thread(self.find_main_process)
            main_pid = main_proc.pid if main_proc else None
            if main_pid is not None and self.is_pid_running(main_pid):
                logger.info("Graceful stop of OpenCode main PID %d", main_pid)
                await asyncio.to_thread(self._graceful_kill_pid, main_pid)
                loop = asyncio.get_event_loop()
                deadline = loop.time() + graceful_timeout
                while loop.time() < deadline:
                    if not self.is_pid_running(main_pid):
                        break
                    await asyncio.sleep(0.3)
            if main_pid is not None and self.is_pid_running(main_pid):
                if not force:
                    logger.info("Force kill disabled; OpenCode PID %d still running", main_pid)
                    return False
                logger.warning("OpenCode main PID %d lingering; force killing tree", main_pid)
                await asyncio.to_thread(self._force_kill_tree_pid, main_pid)
                await asyncio.sleep(0.5)
            leftovers = await asyncio.to_thread(self.find_all_processes)
            for proc in leftovers:
                try:
                    proc.kill() if force else proc.terminate()
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass
            remaining = await asyncio.to_thread(self.find_all_processes)
            stopped = len(remaining) == 0
            if stopped:
                logger.info("All OpenCode processes stopped.")
            else:
                logger.warning("Some OpenCode processes still linger: %s", remaining)
            return stopped
        finally:
            self._transition_status = None
    async def restart(self, timeout_sec: float = 30.0) -> OpenCodeProcessInfo:
        await self.stop(graceful_timeout=min(5.0, timeout_sec / 3), force=True)
        await asyncio.sleep(1.0)
        return await self.launch(timeout_sec=timeout_sec)
