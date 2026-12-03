"""
Service for managing the PC desk LED strip & real-time Ambilight.
Communicates with pc_sync agent on 127.0.0.1:28132 (which bridges to ESP32-C3 on COM3).
"""

from __future__ import annotations

import logging
import os
import socket
import subprocess
import time
import threading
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

# Predefined high-quality color presets
PRESETS: Dict[str, Tuple[int, int, int]] = {
    "WARM_WHITE": (255, 147, 41),     # Уютный ламповый теплый свет (2200K)
    "WARM": (255, 147, 41),
    "NEUTRAL_WHITE": (255, 214, 170), # Нейтральный рабочий свет (4000K)
    "NEUTRAL": (255, 214, 170),
    "CYBERPUNK": (180, 0, 255),       # Неоновый фиолетовый
    "OCEAN": (0, 150, 255),           # Глубокий бирюзовый океан
    "CRIMSON": (255, 10, 40),         # Игровой рубиновый
    "EMERALD": (10, 255, 80),         # Спокойный изумруд
    "SUNSET": (255, 75, 10),          # Закатный оранжевый
}


def _send_command(cmd: str, timeout: float = 2.0, auto_start: bool = True) -> Optional[str]:
    """Sends a single-line command to the pc_sync agent and returns the stripped response."""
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
    """Starts the local pc_sync agent that bridges bot commands to ESP32."""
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
    """
    Queries current light and sync status from pc_sync agent.
    Returns:
        dict: {
            "available": bool,
            "running": bool,
            "suspended": bool,
            "ambilight": bool,
            "strip_off": bool,
            "mode": str,
            "color": (r, g, b),
            "port": str,
            "raw": str
        }
    """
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

    # Parse key=value pairs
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

    # Infer mode if not set explicitly
    if state.get("mode") in ("static", "unknown", None):
        if state["strip_off"]:
            state["mode"] = "off"
        elif state["ambilight"]:
            state["mode"] = "ambilight"

    return state


def enable_ambilight() -> bool:
    """Enables real-time Ambilight sync (screen color mirroring)."""
    resp = _send_command("AMBILIGHT_ON")
    return bool(resp and "OK" in resp)


def disable_ambilight() -> bool:
    """Disables Ambilight and reverts to static color."""
    resp = _send_command("AMBILIGHT_OFF")
    return bool(resp and "OK" in resp)


def toggle_ambilight() -> bool:
    """Toggles Ambilight on / off."""
    resp = _send_command("AMBILIGHT_TOGGLE")
    return bool(resp and "OK" in resp)


def set_static_color(r: int, g: int, b: int) -> bool:
    """Sets static color on the LED strip (USB/ESP32/BLE) and syncs OpenRGB if enabled."""
    stop_custom_effect()
    r = max(0, min(255, int(r)))
    g = max(0, min(255, int(g)))
    b = max(0, min(255, int(b)))
    if _SYNC_OPENRGB:
        _sync_openrgb_color(r, g, b)
    if _LIGHT_BACKEND == "ble":
        return _send_color_to_backend(r, g, b, "ble")
    if _LIGHT_BACKEND == "usb":
        usb_ok = _send_usb_serial_command(f"SET_COLOR {r} {g} {b}")
        esp_ok = bool(_send_command(f"SET_COLOR {r} {g} {b}", auto_start=False))
        return usb_ok or esp_ok or _SYNC_OPENRGB
    resp = _send_command(f"SET_COLOR {r} {g} {b}")
    return bool(resp and "OK" in resp) or _SYNC_OPENRGB


def set_mode(mode_name: str) -> bool:
    """
    Sets dynamic effect mode: 'rainbow', 'audio', 'breathe', 'fire', 'ambilight', 'static'.
    Sends SET_MODE <mode> command via socket 127.0.0.1:28132.
    """
    stop_custom_effect()
    norm = mode_name.strip().upper()
    if norm == "AMBILIGHT":
        resp = _send_command("SET_MODE AMBILIGHT")
        if resp and "OK" in resp:
            return True
        return enable_ambilight()

    # Try SET_MODE <mode>
    resp = _send_command(f"SET_MODE {norm}")
    if resp and "OK" in resp:
        return True

    # Fallback to MODE <mode> syntax
    resp = _send_command(f"MODE {norm}")
    return bool(resp and "OK" in resp)


def set_static_preset(preset_name: str, brightness: int = 100) -> bool:
    """
    Sets a static color preset on the LED strip & OpenRGB with optional brightness scaling (5..100%).
    """
    key = preset_name.strip().upper()
    alias_map = {
        "WARM": "WARM_WHITE",
        "NEUTRAL": "NEUTRAL_WHITE",
    }
    canonical = alias_map.get(key, key)
    try:
        br = max(5, min(100, int(brightness))) / 100.0
    except Exception:
        br = 1.0

    rgb = PRESETS.get(canonical) or PRESETS.get(key)
    if rgb and (br < 0.999 or _LIGHT_BACKEND in ("ble", "usb")):
        sr = max(0, min(255, int(round(rgb[0] * br))))
        sg = max(0, min(255, int(round(rgb[1] * br))))
        sb = max(0, min(255, int(round(rgb[2] * br))))
        return set_static_color(sr, sg, sb)

    if _LIGHT_BACKEND == "ble":
        return False

    # Try PRESET <preset> first (pc_sync validates against STATIC_PRESETS)
    resp = _send_command(f"PRESET {canonical}")
    if resp and "OK" in resp:
        if rgb and _SYNC_OPENRGB:
            _sync_openrgb_color(rgb[0], rgb[1], rgb[2])
        return True

    # Try sending SET_MODE <preset>
    resp = _send_command(f"SET_MODE {canonical}")
    if resp and "OK" in resp:
        if rgb and _SYNC_OPENRGB:
            _sync_openrgb_color(rgb[0], rgb[1], rgb[2])
        return True

    # Fallback to direct RGB setting
    if rgb:
        return set_static_color(rgb[0], rgb[1], rgb[2])

    return False


def _send_power_to_ble(on: bool) -> bool:
    try:
        from src.services.ble_light_service import _run_mta_sync, set_ble_power
        res = _run_mta_sync(lambda: set_ble_power(on))
        return bool(res and res.get("success"))
    except Exception:
        return False


def turn_strip_on() -> bool:
    """Powers on the LED strip and syncs OpenRGB if enabled."""
    if _SYNC_OPENRGB:
        _sync_openrgb_color(139, 92, 246)
    if _LIGHT_BACKEND == "ble":
        return _send_power_to_ble(True)
    if _LIGHT_BACKEND == "usb":
        usb_ok = _send_usb_serial_command("STRIP_ON")
        esp_ok = bool(_send_command("STRIP_ON", auto_start=False))
        return usb_ok or esp_ok or _SYNC_OPENRGB
    resp = _send_command("STRIP_ON")
    return bool(resp and "OK" in resp) or _SYNC_OPENRGB


def turn_strip_off() -> bool:
    """Powers off the LED strip and syncs OpenRGB if enabled."""
    stop_custom_effect()
    if _SYNC_OPENRGB:
        _sync_openrgb_color(0, 0, 0)
    if _LIGHT_BACKEND == "ble":
        return _send_power_to_ble(False)
    if _LIGHT_BACKEND == "usb":
        usb_ok = _send_usb_serial_command("STRIP_OFF")
        esp_ok = bool(_send_command("STRIP_OFF", auto_start=False))
        return usb_ok or esp_ok or _SYNC_OPENRGB
    resp = _send_command("STRIP_OFF")
    return bool(resp and "OK" in resp) or _SYNC_OPENRGB


_EFFECT_LOCK = threading.Lock()
_EFFECT_STOP = threading.Event()
_EFFECT_THREAD: Optional[threading.Thread] = None
_LIGHT_BACKEND = "usb"
_SYNC_OPENRGB = True


def _sync_openrgb_color(r: int, g: int, b: int) -> bool:
    try:
        from src.services.openrgb_service import set_all_color
        res = set_all_color(r, g, b)
        return bool(res.get("success"))
    except Exception:
        return False


def _send_usb_serial_command(cmd: str) -> bool:
    """Прямая отправка команды по USB-COM (без внешнего pc_sync) на ESP32/Arduino ленту."""
    import os
    if os.name != "nt":
        return False
    try:
        import subprocess
        ps = (
            "Get-CimInstance Win32_SerialPort -ErrorAction SilentlyContinue | "
            "Where-Object { $_.Description -match 'CH340|CP210|USB|UART|ESP|Arduino|Serial' -and $_.DeviceID -ne 'COM4' } | "
            "Select-Object -First 1 -ExpandProperty DeviceID"
        )
        out = subprocess.check_output(
            ["powershell", "-NoProfile", "-Command", ps],
            text=True,
            timeout=2,
            creationflags=0x08000000,
        ).strip()
        if not out or not out.upper().startswith("COM"):
            return False
        port_path = f"\\\\.\\{out.upper()}"
        with open(port_path, "wb", buffering=0) as ser:
            ser.write((cmd.strip() + "\n").encode("utf-8"))
        return True
    except Exception:
        return False


def get_sync_openrgb() -> bool:
    return _SYNC_OPENRGB


def set_sync_openrgb(enabled: bool) -> bool:
    global _SYNC_OPENRGB
    _SYNC_OPENRGB = bool(enabled)
    return _SYNC_OPENRGB


def get_light_backend() -> str:
    return _LIGHT_BACKEND


def set_light_backend(backend: str) -> str:
    global _LIGHT_BACKEND
    norm = str(backend or "usb").strip().lower()
    if norm not in ("usb", "esp32", "ble"):
        norm = "usb"
    _LIGHT_BACKEND = norm
    return _LIGHT_BACKEND


def stop_custom_effect() -> None:
    global _EFFECT_THREAD
    with _EFFECT_LOCK:
        _EFFECT_STOP.set()
        t = _EFFECT_THREAD
        _EFFECT_THREAD = None
    if t and t.is_alive() and threading.current_thread() != t:
        t.join(timeout=0.5)


def _send_color_to_backend(r: int, g: int, b: int, backend: str) -> bool:
    if _SYNC_OPENRGB:
        _sync_openrgb_color(r, g, b)
    if backend == "ble":
        try:
            from src.services.ble_light_service import set_ble_color_sync
            res = set_ble_color_sync(r, g, b)
            return bool(res.get("success"))
        except Exception:
            return _SYNC_OPENRGB
    if backend == "usb":
        u = _send_usb_serial_command(f"SET_COLOR {r} {g} {b}")
        e = _send_command(f"SET_COLOR {r} {g} {b}", timeout=0.6, auto_start=False)
        return u or bool(e and "OK" in e) or _SYNC_OPENRGB
    resp = _send_command(f"SET_COLOR {r} {g} {b}", timeout=1.0, auto_start=False)
    return bool(resp and "OK" in resp) or _SYNC_OPENRGB


def start_custom_effect(
    mode: str,
    color1: Tuple[int, int, int],
    color2: Tuple[int, int, int],
    speed: int = 65,
    brightness: int = 90,
    backend: Optional[str] = None,
) -> Dict[str, Any]:
    global _EFFECT_THREAD
    norm = str(mode or "BREATHE").strip().upper()
    if norm == "AUDIO":
        return {"success": False, "error": "Для режима «Светомузыка» цвета не настраиваются — он реагирует на звук ПК."}

    target = set_light_backend(backend) if backend else _LIGHT_BACKEND
    spd = max(10, min(100, int(speed)))
    br = max(10, min(100, int(brightness))) / 100.0
    c1 = tuple(max(0, min(255, int(v))) for v in color1)
    c2 = tuple(max(0, min(255, int(v))) for v in color2)

    stop_custom_effect()

    if norm == "STATIC":
        r = int(c1[0] * br)
        g = int(c1[1] * br)
        b = int(c1[2] * br)
        ok = _send_color_to_backend(r, g, b, target)
        return {"success": ok, "mode": "STATIC", "backend": target, "error": None if ok else "Не удалось отправить цвет на устройство."}

    # Also notify ESP32 if directly requested and connected
    if target == "esp32" and norm in ("RAINBOW", "LOAD", "FIRE", "AMBILIGHT"):
        set_mode(norm)

    # Software animated BREATHE / PULSE / RAINBOW / FIRE / LOAD / AMBILIGHT synced across OpenRGB + USB/BLE
    import colorsys as _colorsys
    import math as _math
    _EFFECT_STOP.clear()

    def _anim_loop():
        t0 = time.monotonic()
        step_sleep = 0.45 if target == "ble" else 0.08
        freq = 0.35 + (spd / 100.0) * 1.4
        while not _EFFECT_STOP.is_set():
            dt = time.monotonic() - t0
            wave = 0.5 * (1.0 + _math.sin(2.0 * _math.pi * freq * dt))
            if norm == "RAINBOW":
                hue = (dt * (0.08 + spd / 400.0)) % 1.0
                rf, gf, bf = _colorsys.hsv_to_rgb(hue, 1.0, br)
                r, g, b = int(rf * 255), int(gf * 255), int(bf * 255)
            elif norm == "FIRE":
                flick = 0.55 + 0.45 * _math.sin(dt * 9.0) * _math.cos(dt * 4.3)
                r = int(255 * br * min(1.0, flick + 0.2))
                g = int(75 * br * flick)
                b = int(8 * br * flick)
            elif norm == "LOAD":
                try:
                    import psutil
                    cpu = psutil.cpu_percent(interval=None) / 100.0
                except Exception:
                    cpu = 0.3
                r = int(255 * min(1.0, cpu * 1.4) * br)
                g = int(220 * max(0.0, 1.0 - cpu * 1.2) * br)
                b = int(40 * br)
            elif norm == "BREATHE":
                factor = (0.12 + 0.88 * wave) * br
                r = int(c1[0] * factor)
                g = int(c1[1] * factor)
                b = int(c1[2] * factor)
            else:  # PULSE / AMBILIGHT fallback gradient
                r = int((c1[0] + (c2[0] - c1[0]) * wave) * br)
                g = int((c1[1] + (c2[1] - c1[1]) * wave) * br)
                b = int((c1[2] + (c2[2] - c1[2]) * wave) * br)
            _send_color_to_backend(r, g, b, target)
            _EFFECT_STOP.wait(step_sleep)

    t = threading.Thread(target=_anim_loop, daemon=True)
    with _EFFECT_LOCK:
        _EFFECT_THREAD = t
    t.start()
    return {"success": True, "mode": norm, "backend": target, "sync_openrgb": _SYNC_OPENRGB}
