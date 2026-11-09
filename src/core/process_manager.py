"""
Antigravity Process Manager
Handles lifecycle management of Antigravity IDE and Language Server:
- Real-time status detection (STOPPED, STARTING, RUNNING, STOPPING, DEGRADED)
- Process tree inspection (Main Antigravity.exe and child language_server.exe)
- ConnectRPC health verification via AntigravityDiscovery
- Controlled launch with readiness polling
- Two-phase graceful and forced termination on Windows (taskkill / taskkill /F /T)
- Orphaned process sweep
"""

from enum import Enum
import asyncio
import logging
import os
import subprocess
import time
from typing import Optional, List, Dict, Any

import psutil
from pydantic import BaseModel

from src.core.discovery import AntigravityDiscovery, AntigravityInstanceInfo

logger = logging.getLogger(__name__)


class ProcessStatus(str, Enum):
    STOPPED = "STOPPED"
    STARTING = "STARTING"
    RUNNING = "RUNNING"
    STOPPING = "STOPPING"
    DEGRADED = "DEGRADED"


class AntigravityProcessInfo(BaseModel):
    status: ProcessStatus
    main_pid: Optional[int] = None
    language_server_pid: Optional[int] = None
    rpc_port: Optional[int] = None
    csrf_token: Optional[str] = None
    app_data_dir: Optional[str] = None

    @property
    def is_running(self) -> bool:
        return self.status == ProcessStatus.RUNNING

    @property
    def is_stopped(self) -> bool:
        return self.status == ProcessStatus.STOPPED

    @property
    def is_degraded(self) -> bool:
        return self.status == ProcessStatus.DEGRADED

    @property
    def base_url(self) -> Optional[str]:
        if self.rpc_port:
            return f"https://127.0.0.1:{self.rpc_port}"
        return None

    @property
    def pids(self) -> List[int]:
        res = []
        if self.main_pid:
            res.append(self.main_pid)
        if self.language_server_pid and self.language_server_pid != self.main_pid:
            res.append(self.language_server_pid)
        return res


class AntigravityProcessManager:
    """
    Manages Antigravity IDE application and Language Server processes on Windows/OS.
    """

    def __init__(
        self,
        discovery: Optional[AntigravityDiscovery] = None,
        main_process_name: str = "Antigravity.exe",
        language_server_name: str = "language_server.exe",
    ):
        self._discovery = discovery or AntigravityDiscovery()
        self._main_process_name = main_process_name
        self._language_server_name = language_server_name
        self._transition_status: Optional[ProcessStatus] = None
        self._transition_timestamp: float = 0.0

    @staticmethod
    def is_pid_running(pid: int) -> bool:
        """
        Checks whether a process with the given PID is actively running.
        """
        try:
            proc = psutil.Process(pid)
            return proc.is_running() and proc.status() != psutil.STATUS_ZOMBIE
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            return False

    def find_antigravity_main_process(self) -> Optional[psutil.Process]:
        """
        Locates the main Antigravity.exe process (excluding Electron sub-processes like GPU/utility/renderer).
        """
        candidates: List[psutil.Process] = []
        target_name = self._main_process_name.lower()
        for proc in psutil.process_iter(['pid', 'name', 'cmdline', 'create_time']):
            try:
                name = (proc.info.get('name') or '').strip().lower()
                if name == target_name:
                    cmdline = proc.info.get('cmdline') or []
                    # Electron helper processes always contain --type=...
                    is_sub = any(arg.startswith('--type=') for arg in cmdline)
                    if not is_sub:
                        candidates.append(proc)
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue

        if candidates:
            # Sort by creation time (root process is created first)
            try:
                candidates.sort(key=lambda p: p.create_time())
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
            return candidates[0]

        # Fallback: check parent of language_server
        raw_ls_pid = self.find_language_server_raw_pid()
        if raw_ls_pid:
            try:
                ls_proc = psutil.Process(raw_ls_pid)
                ppid = ls_proc.ppid()
                if ppid and ppid > 0 and self.is_pid_running(ppid):
                    parent = psutil.Process(ppid)
                    pname = (parent.name() or '').lower()
                    if target_name in pname:
                        return parent
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass

        return None

    def find_all_antigravity_processes(self) -> List[psutil.Process]:
        """
        Finds all processes associated with Antigravity.exe (main and helpers) and language_server.exe.
        Excludes other unrelated applications (e.g. AntigravityAccountSwitcher).
        """
        found = []
        target_main = self._main_process_name.lower()
        target_ls = self._language_server_name.lower()
        for proc in psutil.process_iter(['pid', 'name']):
            try:
                name = (proc.info.get('name') or '').strip().lower()
                # Strict check to avoid matching AntigravityAccountSwitcher
                if name == target_main or name == target_ls or (target_ls in name and 'account' not in name):
                    found.append(proc)
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue
        return found

    def find_language_server_raw_pid(self) -> Optional[int]:
        """
        Finds raw PID of running language_server.exe without health verification.
        """
        target_ls = self._language_server_name.lower()
        for proc in psutil.process_iter(['pid', 'name']):
            try:
                name = (proc.info.get('name') or '').strip().lower()
                if name == target_ls or target_ls in name:
                    return proc.info['pid']
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        return None

    async def get_status(self) -> AntigravityProcessInfo:
        """
        Inspects running processes using psutil, finds main Antigravity.exe and
        child language_server.exe, resolves listening ports and CSRF token using
        discovery.py, and verifies ConnectRPC health.
        """
        main_proc = await asyncio.to_thread(self.find_antigravity_main_process)
        main_pid = main_proc.pid if main_proc else None

        raw_ls_pid = await asyncio.to_thread(self.find_language_server_raw_pid)

        # Fallback parent check: if main_pid is None but raw_ls_pid is running
        if main_pid is None and raw_ls_pid is not None:
            try:
                ls_proc = psutil.Process(raw_ls_pid)
                ppid = ls_proc.ppid()
                if ppid and self.is_pid_running(ppid):
                    pname = (psutil.Process(ppid).name() or '').lower()
                    if self._main_process_name.lower() in pname:
                        main_pid = ppid
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass

        # Case 1: Neither main process nor language server is running -> STOPPED
        if main_pid is None and raw_ls_pid is None:
            return AntigravityProcessInfo(
                status=ProcessStatus.STOPPED,
                main_pid=None,
                language_server_pid=None,
                rpc_port=None,
                csrf_token=None,
                app_data_dir=None,
            )

        now = time.time()
        # Case 2: Main process is running, but language server is missing
        if main_pid is not None and raw_ls_pid is None:
            if self._transition_status == ProcessStatus.STARTING and (now - self._transition_timestamp) < 30.0:
                status = ProcessStatus.STARTING
            elif self._transition_status == ProcessStatus.STOPPING and (now - self._transition_timestamp) < 15.0:
                status = ProcessStatus.STOPPING
            else:
                status = ProcessStatus.DEGRADED
            return AntigravityProcessInfo(
                status=status,
                main_pid=main_pid,
                language_server_pid=None,
                rpc_port=None,
                csrf_token=None,
                app_data_dir=None,
            )

        # Case 3: Language server is running without main process (orphaned LS)
        if main_pid is None and raw_ls_pid is not None:
            if self._transition_status == ProcessStatus.STOPPING and (now - self._transition_timestamp) < 15.0:
                status = ProcessStatus.STOPPING
            else:
                status = ProcessStatus.DEGRADED
            return AntigravityProcessInfo(
                status=status,
                main_pid=None,
                language_server_pid=raw_ls_pid,
                rpc_port=None,
                csrf_token=None,
                app_data_dir=None,
            )

        # Case 4: Both main process and language server are detected
        # Verify ConnectRPC health via discovery
        instance: Optional[AntigravityInstanceInfo] = await self._discovery.get_instance(force_refresh=True)

        if instance is not None and instance.pid == raw_ls_pid:
            return AntigravityProcessInfo(
                status=ProcessStatus.RUNNING,
                main_pid=main_pid,
                language_server_pid=instance.pid,
                rpc_port=instance.port,
                csrf_token=instance.csrf_token,
                app_data_dir=instance.app_data_dir,
            )

        # Both processes exist, but ConnectRPC is not yet responding
        if self._transition_status == ProcessStatus.STARTING and (now - self._transition_timestamp) < 30.0:
            status = ProcessStatus.STARTING
        elif self._transition_status == ProcessStatus.STOPPING and (now - self._transition_timestamp) < 15.0:
            status = ProcessStatus.STOPPING
        else:
            status = ProcessStatus.DEGRADED

        return AntigravityProcessInfo(
            status=status,
            main_pid=main_pid,
            language_server_pid=raw_ls_pid,
            rpc_port=None,
            csrf_token=None,
            app_data_dir=None,
        )

    async def launch(self, timeout_sec: float = 30.0) -> AntigravityProcessInfo:
        """
        Triggers launch of Antigravity desktop application via discovery,
        polls for readiness, and returns updated AntigravityProcessInfo.
        """
        current_status = await self.get_status()
        if current_status.status == ProcessStatus.RUNNING:
            logger.info("Antigravity is already running (PID: %s, Port: %s)", current_status.main_pid, current_status.rpc_port)
            return current_status

        logger.info("Triggering launch of Antigravity (timeout=%.1f sec)...", timeout_sec)
        self._transition_status = ProcessStatus.STARTING
        self._transition_timestamp = time.time()

        launched = await asyncio.to_thread(self._discovery.launch_antigravity)
        if not launched:
            logger.error("discovery.launch_antigravity() returned False")
            self._transition_status = None
            return await self.get_status()

        # Poll loop waiting for health readiness
        loop = asyncio.get_event_loop()
        start_time = loop.time()
        poll_interval = 1.5

        while (loop.time() - start_time) < timeout_sec:
            await asyncio.sleep(poll_interval)
            status_info = await self.get_status()
            if status_info.status == ProcessStatus.RUNNING:
                self._transition_status = None
                logger.info("Antigravity successfully launched and ready: %s", status_info)
                return status_info

        self._transition_status = None
        logger.warning("Antigravity launch timed out after %.1f seconds", timeout_sec)
        return await self.get_status()

    @staticmethod
    def _graceful_kill_pid(pid: int) -> None:
        """
        Attempts graceful shutdown of a process.
        On Windows, invokes 'taskkill /PID <pid>' to post WM_CLOSE to top-level windows.
        Falls back to psutil proc.terminate().
        """
        if os.name == "nt":
            try:
                subprocess.run(
                    ["taskkill", "/PID", str(pid)],
                    capture_output=True,
                    timeout=3.0,
                )
            except Exception as e:
                logger.debug("taskkill graceful failed for PID %d: %s", pid, e)
        else:
            try:
                proc = psutil.Process(pid)
                proc.terminate()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass

    @staticmethod
    def _force_kill_tree_pid(pid: int) -> None:
        """
        Forcefully terminates a process and all its child processes.
        On Windows, invokes 'taskkill /F /T /PID <pid>'.
        Also falls back to psutil recursive kill.
        """
        if os.name == "nt":
            try:
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(pid)],
                    capture_output=True,
                    timeout=5.0,
                )
            except Exception as e:
                logger.debug("taskkill /F /T failed for PID %d: %s", pid, e)

        # Psutil tree sweep fallback
        try:
            parent = psutil.Process(pid)
            children = parent.children(recursive=True)
            for child in children:
                try:
                    child.kill()
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass
            parent.kill()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass

    async def stop_process_tree(
        self,
        pid: int,
        graceful_timeout: float = 5.0,
        force: bool = True,
    ) -> bool:
        """
        Stops a specific process tree using two-phase graceful and forced termination.
        Returns True if the target process is terminated, False otherwise.
        """
        if not self.is_pid_running(pid):
            return True

        # Phase 1: Graceful stop
        logger.info("Initiating graceful stop of PID %d", pid)
        await asyncio.to_thread(self._graceful_kill_pid, pid)

        # Wait up to graceful_timeout
        loop = asyncio.get_event_loop()
        deadline = loop.time() + graceful_timeout
        while loop.time() < deadline:
            if not self.is_pid_running(pid):
                return True
            await asyncio.sleep(0.3)

        # Phase 2: Force termination if still running
        if force:
            logger.warning("PID %d lingering after graceful timeout; force killing tree", pid)
            await asyncio.to_thread(self._force_kill_tree_pid, pid)
            await asyncio.sleep(0.3)
            return not self.is_pid_running(pid)

        return False

    async def stop(
        self,
        graceful_timeout: float = 5.0,
        force: bool = True,
        target_main_pid: Optional[int] = None,
    ) -> bool:
        """
        Initiates graceful stop (e.g. taskkill /PID <main_pid>), waits up to graceful_timeout;
        if processes still linger, uses force (taskkill /F /T /PID <main_pid>),
        cleans up orphaned language_server.exe processes, and invalidates discovery cache.
        Returns True if all Antigravity processes have stopped, False otherwise.
        """
        self._transition_status = ProcessStatus.STOPPING
        self._transition_timestamp = time.time()
        try:
            main_pid = target_main_pid
            if main_pid is None:
                main_proc = await asyncio.to_thread(self.find_antigravity_main_process)
                if main_proc:
                    main_pid = main_proc.pid

            # Phase 1: Graceful stop of main process
            if main_pid is not None and self.is_pid_running(main_pid):
                logger.info("Attempting graceful termination of main process PID %d", main_pid)
                await asyncio.to_thread(self._graceful_kill_pid, main_pid)

                # Wait up to graceful_timeout
                loop = asyncio.get_event_loop()
                deadline = loop.time() + graceful_timeout
                while loop.time() < deadline:
                    if not self.is_pid_running(main_pid):
                        break
                    await asyncio.sleep(0.3)

            # Phase 2: Forced termination of main tree if still lingering
            if main_pid is not None and self.is_pid_running(main_pid):
                if force:
                    logger.warning("Main process PID %d still lingering; force killing tree", main_pid)
                    await asyncio.to_thread(self._force_kill_tree_pid, main_pid)
                    await asyncio.sleep(0.5)
                else:
                    logger.info("Force kill disabled; main process PID %d still running", main_pid)
                    return False

            # Phase 3: Cleanup orphaned language_server and helper processes
            orphans = await asyncio.to_thread(self.find_all_antigravity_processes)
            for proc in orphans:
                try:
                    if force:
                        proc.kill()
                    else:
                        proc.terminate()
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass

            # Invalidate discovery cache
            if hasattr(self._discovery, "_cached_instance"):
                self._discovery._cached_instance = None

            # Verify no processes remain
            remaining = await asyncio.to_thread(self.find_all_antigravity_processes)
            all_stopped = (len(remaining) == 0)
            if all_stopped:
                logger.info("All Antigravity processes successfully stopped.")
            else:
                logger.warning("Some Antigravity processes still lingering: %s", remaining)
            return all_stopped
        finally:
            self._transition_status = None

    async def restart(self, timeout_sec: float = 30.0) -> AntigravityProcessInfo:
        """Перезапускает среду Antigravity: останавливает и запускает снова."""
        await self.stop(graceful_timeout=min(5.0, timeout_sec / 3), force=True)
        await asyncio.sleep(1.0)
        return await self.launch(timeout_sec=timeout_sec * 2 / 3)
