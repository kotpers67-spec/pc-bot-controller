import asyncio
import os
import subprocess
import sys
from pathlib import Path
import pytest

from src.core.process_manager import (
    AntigravityProcessManager,
    AntigravityProcessInfo,
    ProcessStatus,
)


def test_process_status_enum_and_model_validation():
    """
    Verifies ProcessStatus enum values, model validation, and computed properties
    without any mocks.
    """
    assert ProcessStatus.STOPPED == "STOPPED"
    assert ProcessStatus.STARTING == "STARTING"
    assert ProcessStatus.RUNNING == "RUNNING"
    assert ProcessStatus.STOPPING == "STOPPING"
    assert ProcessStatus.DEGRADED == "DEGRADED"

    # Stopped info
    stopped_info = AntigravityProcessInfo(status=ProcessStatus.STOPPED)
    assert stopped_info.is_stopped is True
    assert stopped_info.is_running is False
    assert stopped_info.is_degraded is False
    assert stopped_info.base_url is None
    assert stopped_info.pids == []

    # Running info
    running_info = AntigravityProcessInfo(
        status=ProcessStatus.RUNNING,
        main_pid=1234,
        language_server_pid=5678,
        rpc_port=54000,
        csrf_token="test-token-12345",
        app_data_dir="antigravity",
    )
    assert running_info.is_running is True
    assert running_info.is_stopped is False
    assert running_info.is_degraded is False
    assert running_info.base_url == "https://127.0.0.1:54000"
    assert running_info.pids == [1234, 5678]

    # Serialization roundtrip
    dumped = running_info.model_dump()
    assert dumped["status"] == "RUNNING"
    assert dumped["main_pid"] == 1234
    assert dumped["rpc_port"] == 54000

    loaded = AntigravityProcessInfo.model_validate(dumped)
    assert loaded == running_info


@pytest.mark.asyncio
async def test_process_manager_get_status_live():
    """
    Verifies live environment inspection: Antigravity IDE and Language Server
    detection, port resolution, and ConnectRPC healthcheck.
    """
    manager = AntigravityProcessManager()
    status = await manager.get_status()

    # The local Antigravity environment is running on the workstation
    assert status.status == ProcessStatus.RUNNING
    assert status.main_pid is not None and status.main_pid > 0
    assert status.language_server_pid is not None and status.language_server_pid > 0
    assert status.rpc_port is not None and status.rpc_port > 0
    assert status.csrf_token is not None and len(status.csrf_token) > 8
    assert status.is_running is True
    assert status.base_url is not None
    assert status.base_url.startswith("https://127.0.0.1:")


@pytest.mark.asyncio
async def test_process_manager_stopped_detection_zero_mocks():
    """
    Verifies that when target processes do not exist on the OS,
    get_status() correctly returns STOPPED status without mocks.
    """
    manager = AntigravityProcessManager(
        main_process_name="non_existent_app_process_897123.exe",
        language_server_name="non_existent_ls_process_897123.exe",
    )
    status = await manager.get_status()

    assert status.status == ProcessStatus.STOPPED
    assert status.main_pid is None
    assert status.language_server_pid is None
    assert status.rpc_port is None
    assert status.csrf_token is None
    assert status.is_stopped is True
    assert status.is_running is False


@pytest.mark.asyncio
async def test_process_manager_degraded_detection_zero_mocks():
    """
    Verifies that when the main process is running but language server
    is absent / unresponsive, get_status() detects DEGRADED state.
    """
    # Spawn a real OS process simulating a main application without language_server
    sub = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(15)"])
    try:
        proc_name = Path(sys.executable).name
        manager = AntigravityProcessManager(
            main_process_name=proc_name,
            language_server_name="non_existent_ls_process_777123.exe",
        )
        status = await manager.get_status()
        assert status.status == ProcessStatus.DEGRADED
        assert status.is_degraded is True
        assert status.main_pid is not None
        assert status.language_server_pid is None
    finally:
        sub.kill()
        sub.wait()


@pytest.mark.asyncio
async def test_stop_process_tree_zero_mocks():
    """
    Verifies two-phase process termination on a real OS process tree.
    Spawns real parent and child processes and confirms they are killed via taskkill / psutil.
    """
    # Spawn a parent process that spawns a child process
    code = (
        "import subprocess, sys, time; "
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
        "time.sleep(60)"
    )
    parent = subprocess.Popen([sys.executable, "-c", code])
    parent_pid = parent.pid

    try:
        assert AntigravityProcessManager.is_pid_running(parent_pid) is True

        manager = AntigravityProcessManager()
        stopped = await manager.stop_process_tree(parent_pid, graceful_timeout=1.0, force=True)

        assert stopped is True
        assert AntigravityProcessManager.is_pid_running(parent_pid) is False
    finally:
        if AntigravityProcessManager.is_pid_running(parent_pid):
            try:
                parent.kill()
            except Exception:
                pass


@pytest.mark.asyncio
async def test_process_manager_stop_target_pid_zero_mocks():
    """
    Verifies stop() with target_main_pid properly stops the target process
    and clears discovery cache without affecting other processes.
    """
    sub = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    sub_pid = sub.pid

    try:
        assert AntigravityProcessManager.is_pid_running(sub_pid) is True

        manager = AntigravityProcessManager(
            main_process_name="non_existent_proc_11111.exe",
            language_server_name="non_existent_proc_22222.exe",
        )
        stopped = await manager.stop(graceful_timeout=1.0, force=True, target_main_pid=sub_pid)

        assert stopped is True
        assert AntigravityProcessManager.is_pid_running(sub_pid) is False
    finally:
        if AntigravityProcessManager.is_pid_running(sub_pid):
            try:
                sub.kill()
            except Exception:
                pass


@pytest.mark.asyncio
async def test_process_manager_launch_already_running_zero_mocks():
    """
    Verifies that calling launch() when Antigravity is already running
    returns the running status immediately without duplicate launches.
    """
    manager = AntigravityProcessManager()
    info = await manager.launch(timeout_sec=5.0)

    assert info.status == ProcessStatus.RUNNING
    assert info.main_pid is not None
    assert info.language_server_pid is not None
    assert info.rpc_port is not None


def test_process_inspection_filtering():
    """
    Verifies process inspection: ensures main Antigravity.exe is distinguished from
    helper processes and AntigravityAccountSwitcher is excluded.
    """
    manager = AntigravityProcessManager()
    main_proc = manager.find_antigravity_main_process()
    assert main_proc is not None
    cmdline = main_proc.cmdline()
    # Main process must NOT contain --type=
    assert not any(arg.startswith("--type=") for arg in cmdline)

    all_procs = manager.find_all_antigravity_processes()
    names = [p.name().lower() for p in all_procs]
    # Ensures no account switcher in matched processes
    for name in names:
        assert "account" not in name
