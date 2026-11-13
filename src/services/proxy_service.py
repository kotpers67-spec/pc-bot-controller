"""
Standalone Local SOCKS5 Proxy Service for Telegram Bot.
Manages the ByeDPI (ciadpi.exe) daemon running on 127.0.0.1:10800.
Provides 24/7 unblocked connectivity to api.telegram.org without requiring
active VPN tunnels (Amnezia or Happ) or external proxy credentials.
"""

import logging
import os
from pathlib import Path
import socket
import subprocess
import time
from typing import Optional

logger = logging.getLogger(__name__)

DEFAULT_PROXY_HOST = "127.0.0.1"
DEFAULT_PROXY_PORT = 10800
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
CIADPI_CANDIDATE_PATHS = [
    PROJECT_ROOT / "tools" / "byedpi" / "ciadpi.exe",
    PROJECT_ROOT / "src" / "tools" / "byedpi" / "ciadpi.exe",
    Path(r"F:\Projects\telegram-pc-controller\tools\byedpi\ciadpi.exe"),
]

def get_ciadpi_executable() -> Optional[Path]:
    """Finds the first existing ciadpi.exe binary among candidate paths."""
    for path in CIADPI_CANDIDATE_PATHS:
        if path.is_file():
            return path
    return None

# Standard DPI bypass flags optimized for Telegram Bot API
CIADPI_ARGS = [
    "-i", DEFAULT_PROXY_HOST,
    "-p", str(DEFAULT_PROXY_PORT),
    "--split", "1",
    "--disorder", "3+s",
    "--auto=torst",
    "--tlsrec", "1+s",
]


def is_proxy_port_open(host: str = DEFAULT_PROXY_HOST, port: int = DEFAULT_PROXY_PORT, timeout: float = 1.0) -> bool:
    """Checks whether the local SOCKS5 proxy port is actively listening and accepting connections."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except (OSError, socket.error):
        return False


def is_ciadpi_process_running() -> bool:
    """Checks via tasklist if ciadpi.exe is currently running."""
    try:
        res = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq ciadpi.exe", "/NH"],
            capture_output=True,
            text=True,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return "ciadpi.exe" in res.stdout.lower()
    except Exception as exc:
        logger.debug("Error checking ciadpi process status: %s", exc)
        return False


def start_local_proxy(port: int = DEFAULT_PROXY_PORT, wait_timeout: float = 4.0) -> bool:
    """
    Launches ciadpi.exe as a detached, windowless background process listening on port 10800.
    Returns True if the port becomes ready within wait_timeout seconds.
    """
    if is_proxy_port_open(host=DEFAULT_PROXY_HOST, port=port):
        logger.info("[PROXY] Local SOCKS5 proxy is already listening on %s:%d", DEFAULT_PROXY_HOST, port)
        return True

    ciadpi_exe = get_ciadpi_executable()
    if not ciadpi_exe:
        logger.error("[PROXY] ciadpi.exe not found in any candidate locations: %s", [str(p) for p in CIADPI_CANDIDATE_PATHS])
        return False

    cmd = [
        str(ciadpi_exe),
        "-i", DEFAULT_PROXY_HOST,
        "-p", str(port),
        "--split", "1",
        "--disorder", "3+s",
        "--auto=torst",
        "--tlsrec", "1+s",
    ]

    creation_flags = 0
    if os.name == "nt":
        # Windowless detached background process
        creation_flags = (
            getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            | getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
        )

    try:
        logger.info("[PROXY] Spawning standalone ciadpi SOCKS5 on port %d...", port)
        subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creation_flags,
            close_fds=(os.name != "nt"),
        )
    except Exception as exc:
        logger.error("[PROXY] Failed to start ciadpi.exe: %s", exc)
        return False

    deadline = time.time() + wait_timeout
    while time.time() < deadline:
        if is_proxy_port_open(host=DEFAULT_PROXY_HOST, port=port, timeout=0.5):
            logger.info("[PROXY] Standalone SOCKS5 proxy successfully bound to %s:%d", DEFAULT_PROXY_HOST, port)
            return True
        time.sleep(0.2)

    logger.warning("[PROXY] ciadpi spawned but port %d did not open within %.1fs", port, wait_timeout)
    return is_proxy_port_open(host=DEFAULT_PROXY_HOST, port=port)


def ensure_local_proxy_running(port: int = DEFAULT_PROXY_PORT) -> bool:
    """
    Idempotent healthcheck & self-healing:
    If port is open, returns True immediately.
    If closed or process died, automatically starts ciadpi.exe.
    """
    if is_proxy_port_open(host=DEFAULT_PROXY_HOST, port=port):
        return True
    return start_local_proxy(port=port)


def stop_local_proxy() -> bool:
    """Terminates all running ciadpi.exe processes."""
    try:
        subprocess.run(
            ["taskkill", "/F", "/IM", "ciadpi.exe"],
            capture_output=True,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        time.sleep(0.5)
        return not is_ciadpi_process_running()
    except Exception as exc:
        logger.error("[PROXY] Error stopping ciadpi: %s", exc)
        return False


def get_local_proxy_url(port: int = DEFAULT_PROXY_PORT) -> str:
    """Returns standard SOCKS5 URL for aiogram session."""
    return f"socks5://{DEFAULT_PROXY_HOST}:{port}"
