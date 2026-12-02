\
\
\
\
\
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
]
def get_ciadpi_executable() -> Optional[Path]:
    for path in CIADPI_CANDIDATE_PATHS:
        if path.is_file():
            return path
    return None
DEFAULT_CIADPI_ARGS = [
    "--split", "1",
    "--disorder", "3+s",
    "--mod-http=h,d",
    "--auto=torst",
    "--tlsrec", "1+s",
]
def get_ciadpi_args(port: int = DEFAULT_PROXY_PORT) -> list[str]:
    extra = os.getenv("BYEDPI_ARGS", "").strip()
    dpi_args = extra.split() if extra else list(DEFAULT_CIADPI_ARGS)
    return ["-i", DEFAULT_PROXY_HOST, "-p", str(port), *dpi_args]
def is_proxy_port_open(host: str = DEFAULT_PROXY_HOST, port: int = DEFAULT_PROXY_PORT, timeout: float = 1.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except (OSError, socket.error):
        return False
def is_ciadpi_process_running() -> bool:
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
\
\
\
    if is_proxy_port_open(host=DEFAULT_PROXY_HOST, port=port):
        logger.info("[PROXY] Local SOCKS5 proxy is already listening on %s:%d", DEFAULT_PROXY_HOST, port)
        return True
    ciadpi_exe = get_ciadpi_executable()
    if not ciadpi_exe:
        logger.error("[PROXY] ciadpi.exe not found in any candidate locations: %s", [str(p) for p in CIADPI_CANDIDATE_PATHS])
        return False
    cmd = [str(ciadpi_exe), *get_ciadpi_args(port)]
    creation_flags = 0
    if os.name == "nt":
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
\
\
\
\
    if is_proxy_port_open(host=DEFAULT_PROXY_HOST, port=port):
        return True
    return start_local_proxy(port=port)
def stop_local_proxy() -> bool:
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
def restart_local_proxy(port: int = DEFAULT_PROXY_PORT) -> bool:
    logger.warning("[PROXY] Restarting stalled ciadpi.exe on port %d...", port)
    stop_local_proxy()
    return start_local_proxy(port=port)
def get_local_proxy_url(port: int = DEFAULT_PROXY_PORT) -> str:
    return f"socks5://{DEFAULT_PROXY_HOST}:{port}"
