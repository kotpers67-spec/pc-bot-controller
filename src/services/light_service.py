\
\
\
from __future__ import annotations
import logging
import os
import socket
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
logger = logging.getLogger(__name__)
SYNC_HOST = "127.0.0.1"
SYNC_PORT = 28132
PC_SYNC_PROJECT = Path(r"I:\Projects\esp32_bt_pc_sync")
PC_SYNC_SCRIPT = PC_SYNC_PROJECT / "windows" / "pc_sync.py"
PC_SYNC_START_SCRIPT = PC_SYNC_PROJECT / "start_pc_sync.ps1"
PC_SYNC_PYTHONW_CANDIDATES = [
    Path(r"I:\Development\Toolchains\codex-dependencies\python\pythonw.exe"),
    Path(r"C:\Users\kotpe\AppData\Local\Programs\Python\Python312\pythonw.exe"),
]
PRESETS: Dict[str, Tuple[int, int, int]] = {
    "WARM_WHITE": (255, 147, 41),                                          
    "WARM": (255, 147, 41),
    "NEUTRAL_WHITE": (255, 214, 170),                                   
    "NEUTRAL": (255, 214, 170),
    "CYBERPUNK": (180, 0, 255),                            
    "OCEAN": (0, 150, 255),                                     
    "CRIMSON": (255, 10, 40),                            
    "EMERALD": (10, 255, 80),                            
    "SUNSET": (255, 75, 10),                              
}
def _send_command(cmd: str, timeout: float = 2.0, auto_start: bool = True) -> Optional[str]:
    def _once() -> Optional[str]:
        try:
            with socket.create_connection((SYNC_HOST, SYNC_PORT), timeout=timeout) as s:
                s.sendall(f"{cmd.strip()}\n".encode("ascii"))
                resp = s.recv(1024).decode("ascii", errors="ignore").strip()
                return resp
        except Exception as exc:
            logger.debug("Error communicating with pc_sync on port %d: %s", SYNC_PORT, exc)
            return None
    resp = _once()
    if resp is None and auto_start and ensure_pc_sync_running():
        resp = _once()
    return resp
_last_pc_sync_start_attempt = 0.0
def is_pc_sync_port_open(host: str = SYNC_HOST, port: int = SYNC_PORT, timeout: float = 0.8) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False
def _find_pc_sync_pythonw() -> Optional[Path]:
    for candidate in PC_SYNC_PYTHONW_CANDIDATES:
        if candidate.is_file():
            return candidate
    return None
def start_pc_sync_agent() -> bool:
    if is_pc_sync_port_open():
        return True
    if PC_SYNC_START_SCRIPT.is_file():
        try:
            subprocess.Popen(
                ["powershell", "-ExecutionPolicy", "Bypass", "-File", str(PC_SYNC_START_SCRIPT)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                close_fds=(os.name != "nt"),
            )
        except Exception as exc:
            logger.warning("Failed to launch pc_sync via start script: %s", exc)
    if not is_pc_sync_port_open():
        pythonw = _find_pc_sync_pythonw()
        if pythonw and PC_SYNC_SCRIPT.is_file():
            try:
                subprocess.Popen(
                    [str(pythonw), str(PC_SYNC_SCRIPT)],
                    cwd=str(PC_SYNC_SCRIPT.parent),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    close_fds=(os.name != "nt"),
                )
            except Exception as exc:
                logger.warning("Failed to launch pc_sync directly: %s", exc)
    deadline = time.time() + 4.0
    while time.time() < deadline:
        if is_pc_sync_port_open():
            logger.info("pc_sync agent is available on %s:%d", SYNC_HOST, SYNC_PORT)
            return True
        time.sleep(0.2)
    return is_pc_sync_port_open()
def ensure_pc_sync_running() -> bool:
    global _last_pc_sync_start_attempt
    if is_pc_sync_port_open():
        return True
    now = time.time()
    if now - _last_pc_sync_start_attempt < 15.0:
        return False
    _last_pc_sync_start_attempt = now
    return start_pc_sync_agent()
def get_light_status() -> Dict[str, Any]:
\
\
\
\
\
\
\
\
\
\
\
\
\
\
    raw = _send_command("STATUS")
    if (not raw or not raw.startswith("OK STATUS")) and ensure_pc_sync_running():
        raw = _send_command("STATUS")
    default_state = {
        "available": False,
        "running": False,
        "suspended": False,
        "ambilight": False,
        "strip_off": True,
        "color": (128, 0, 128),
        "mode": "static",
        "port": "COM3",
        "raw": raw or "UNREACHABLE",
    }
    if not raw or not raw.startswith("OK STATUS"):
        return default_state
    state = dict(default_state)
    state["available"] = True
    for part in raw.split():
        if "=" in part:
            k, v = part.split("=", 1)
            if k == "RUNNING":
                state["running"] = v == "1"
            elif k == "SUSPENDED":
                state["suspended"] = v == "1"
            elif k == "AMBILIGHT":
                state["ambilight"] = v == "1"
            elif k == "MODE":
                state["mode"] = v.lower()
            elif k == "STRIP_OFF":
                state["strip_off"] = v == "1"
            elif k == "PORT":
                state["port"] = v
            elif k == "COLOR":
                try:
                    r, g, b = [int(x) for x in v.split(",")[:3]]
                    state["color"] = (r, g, b)
                except Exception:
                    pass
    if state.get("mode") in ("static", "unknown", None):
        if state["strip_off"]:
            state["mode"] = "off"
        elif state["ambilight"]:
            state["mode"] = "ambilight"
    return state
def enable_ambilight() -> bool:
    resp = _send_command("AMBILIGHT_ON")
    return bool(resp and "OK" in resp)
def disable_ambilight() -> bool:
    resp = _send_command("AMBILIGHT_OFF")
    return bool(resp and "OK" in resp)
def toggle_ambilight() -> bool:
    resp = _send_command("AMBILIGHT_TOGGLE")
    return bool(resp and "OK" in resp)
def set_static_color(r: int, g: int, b: int) -> bool:
    r = max(0, min(255, int(r)))
    g = max(0, min(255, int(g)))
    b = max(0, min(255, int(b)))
    resp = _send_command(f"SET_COLOR {r} {g} {b}")
    return bool(resp and "OK" in resp)
def set_mode(mode_name: str) -> bool:
\
\
\
    norm = mode_name.strip().upper()
    if norm == "AMBILIGHT":
        resp = _send_command("SET_MODE AMBILIGHT")
        if resp and "OK" in resp:
            return True
        return enable_ambilight()
    resp = _send_command(f"SET_MODE {norm}")
    if resp and "OK" in resp:
        return True
    resp = _send_command(f"MODE {norm}")
    return bool(resp and "OK" in resp)
def set_static_preset(preset_name: str) -> bool:
\
\
\
    key = preset_name.strip().upper()
    alias_map = {
        "WARM": "WARM_WHITE",
        "NEUTRAL": "NEUTRAL_WHITE",
    }
    canonical = alias_map.get(key, key)
    resp = _send_command(f"PRESET {canonical}")
    if resp and "OK" in resp:
        return True
    resp = _send_command(f"SET_MODE {canonical}")
    if resp and "OK" in resp:
        return True
    rgb = PRESETS.get(canonical) or PRESETS.get(key)
    if rgb:
        return set_static_color(rgb[0], rgb[1], rgb[2])
    return False
def turn_strip_on() -> bool:
    resp = _send_command("STRIP_ON")
    return bool(resp and "OK" in resp)
def turn_strip_off() -> bool:
    resp = _send_command("STRIP_OFF")
    return bool(resp and "OK" in resp)
