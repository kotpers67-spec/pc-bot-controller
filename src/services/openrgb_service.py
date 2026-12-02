\
\
\
\
\
\
\
\
from __future__ import annotations
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import shutil
import socket
import struct
import subprocess
import threading
from typing import Any, Dict, List, Optional, Tuple
logger = logging.getLogger(__name__)
OPENRGB_HOST = os.getenv("OPENRGB_HOST", "127.0.0.1")
OPENRGB_PORT = int(os.getenv("OPENRGB_PORT", "6742"))
OPENRGB_TIMEOUT = 1.5
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
_STATE_FILE = _PROJECT_ROOT / "data" / "bot_state.json"
_STATE_LOCK = threading.Lock()
_ORGB_MAGIC = b"ORGB"
_PKT_REQUEST_CONTROLLER_COUNT = 0
_PKT_REQUEST_CONTROLLER_DATA = 1
_PKT_REQUEST_PROTOCOL_VERSION = 40
_PKT_SET_CLIENT_NAME = 50
_PKT_UPDATE_LEDS = 1050
_PKT_SET_CUSTOM_MODE = 1100
_OPENRGB_EXE_CANDIDATES: List[Path] = [
    _PROJECT_ROOT / "tools" / "OpenRGB" / "OpenRGB.exe",
    Path(r"C:\Program Files\OpenRGB\OpenRGB.exe"),
    Path(r"C:\Program Files (x86)\OpenRGB\OpenRGB.exe"),
    Path(r"H:\Tools\OpenRGB\OpenRGB.exe"),
    Path(r"I:\Tools\OpenRGB\OpenRGB.exe"),
    Path(os.environ.get("LOCALAPPDATA", r"C:\Users\kotpe\AppData\Local"))
    / "Programs" / "OpenRGB" / "OpenRGB.exe",
]
_OPENRGB_DOWNLOAD_URLS: List[str] = [
    "https://codeberg.org/OpenRGB/OpenRGB/releases/download/release_1.1/OpenRGB_1.1_Windows_64_8e16de2.zip",
    "https://codeberg.org/OpenRGB/OpenRGB/releases/download/release_1.0/OpenRGB_1.0_Windows_64_81bbe18.zip",
]
def _read_bot_state() -> Dict[str, Any]:
    if not _STATE_FILE.exists():
        return {}
    try:
        with open(_STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception as exc:
        logger.warning("Failed to read bot_state.json: %s", exc)
        return {}
def _write_bot_state(updates: Dict[str, Any]) -> bool:
    with _STATE_LOCK:
        state = _read_bot_state()
        state.update(updates)
        state["updated_at"] = datetime.now(timezone.utc).isoformat()
        try:
            _STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
            tmp_file = _STATE_FILE.with_suffix(".tmp")
            with open(tmp_file, "w", encoding="utf-8") as f:
                json.dump(state, f, indent=2, ensure_ascii=False)
            tmp_file.replace(_STATE_FILE)
            return True
        except Exception as exc:
            logger.error("Failed to write bot_state.json: %s", exc)
            return False
def is_openrgb_auto_off_enabled() -> bool:
    with _STATE_LOCK:
        state = _read_bot_state()
    return bool(state.get("openrgb_auto_off", True))
def set_openrgb_auto_off(enabled: bool) -> bool:
    return _write_bot_state({"openrgb_auto_off": bool(enabled)})
def find_openrgb_cli() -> Optional[Path]:
    env_path = os.getenv("OPENRGB_EXE_PATH", "").strip()
    if env_path:
        p = Path(env_path)
        if p.is_file():
            return p
    for candidate in _OPENRGB_EXE_CANDIDATES:
        if candidate.is_file():
            return candidate
    which_exe = shutil.which("OpenRGB") or shutil.which("OpenRGB.exe")
    if which_exe:
        return Path(which_exe)
    try:
        from src.services.app_launcher_service import find_executable
        discovered = find_executable(["OpenRGB.exe", "OpenRGB"])
        if discovered:
            return discovered
    except Exception:
        pass
    return None
def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("OpenRGB SDK socket closed unexpectedly")
        buf.extend(chunk)
    return bytes(buf)
def _send_packet(sock: socket.socket, device_idx: int, pkt_id: int, payload: bytes = b"") -> None:
    header = struct.pack("<4sIII", _ORGB_MAGIC, device_idx, pkt_id, len(payload))
    sock.sendall(header + payload)
def _recv_packet(sock: socket.socket) -> Tuple[int, int, bytes]:
    header = _recv_exact(sock, 16)
    magic, dev_idx, pkt_id, data_len = struct.unpack("<4sIII", header)
    if magic != _ORGB_MAGIC:
        raise ValueError(f"Invalid OpenRGB magic header: {magic!r}")
    payload = _recv_exact(sock, data_len) if data_len > 0 else b""
    return dev_idx, pkt_id, payload
def _skip_str(data: bytes, offset: int) -> int:
    (length,) = struct.unpack_from("<H", data, offset)
    return offset + 2 + length
def _parse_led_count(payload: bytes, protocol_version: int) -> int:
    offset = 4 + 4                                            
    offset = _skip_str(payload, offset)        
    if protocol_version >= 1:
        offset = _skip_str(payload, offset)          
    offset = _skip_str(payload, offset)               
    offset = _skip_str(payload, offset)           
    offset = _skip_str(payload, offset)          
    offset = _skip_str(payload, offset)            
    (num_modes,) = struct.unpack_from("<H", payload, offset)
    offset += 2 + 4                                            
    for _ in range(num_modes):
        offset = _skip_str(payload, offset)             
        offset += 16
        if protocol_version >= 3:
            offset += 8                                        
        offset += 12
        if protocol_version >= 3:
            offset += 4                 
        offset += 8
        (num_mode_colors,) = struct.unpack_from("<H", payload, offset)
        offset += 2 + num_mode_colors * 4
    (num_zones,) = struct.unpack_from("<H", payload, offset)
    offset += 2
    for _ in range(num_zones):
        offset = _skip_str(payload, offset)             
        offset += 16
        (matrix_len,) = struct.unpack_from("<H", payload, offset)
        offset += 2 + matrix_len
        if protocol_version >= 4:
            (num_segments,) = struct.unpack_from("<H", payload, offset)
            offset += 2
            for _ in range(num_segments):
                offset = _skip_str(payload, offset)                
                offset += 12                                       
    (num_leds,) = struct.unpack_from("<H", payload, offset)
    return int(num_leds)
def _sdk_connect(host: str = OPENRGB_HOST, port: int = OPENRGB_PORT, timeout: float = OPENRGB_TIMEOUT) -> Tuple[socket.socket, int]:
    sock = socket.create_connection((host, port), timeout=timeout)
    sock.settimeout(timeout)
    _send_packet(sock, 0, _PKT_REQUEST_PROTOCOL_VERSION, struct.pack("<I", 2))
    try:
        _, pkt_id, payload = _recv_packet(sock)
        if pkt_id == _PKT_REQUEST_PROTOCOL_VERSION and len(payload) >= 4:
            server_ver = struct.unpack_from("<I", payload, 0)[0]
            proto_ver = min(2, server_ver)
        else:
            proto_ver = 0
    except Exception:
        proto_ver = 0
    _send_packet(sock, 0, _PKT_SET_CLIENT_NAME, b"TelegramPCController\x00")
    return sock, proto_ver
def _sdk_set_all_color(r: int, g: int, b: int) -> Tuple[bool, int, Optional[str]]:
    r = max(0, min(255, int(r)))
    g = max(0, min(255, int(g)))
    b = max(0, min(255, int(b)))
    sock = None
    try:
        sock, proto_ver = _sdk_connect()
        _send_packet(sock, 0, _PKT_REQUEST_CONTROLLER_COUNT)
        _, _, count_payload = _recv_packet(sock)
        (device_count,) = struct.unpack_from("<I", count_payload, 0)
        req_data = struct.pack("<I", proto_ver) if proto_ver >= 1 else b""
        for dev_idx in range(device_count):
            _send_packet(sock, dev_idx, _PKT_REQUEST_CONTROLLER_DATA, req_data)
            _, _, dev_payload = _recv_packet(sock)
            try:
                num_leds = _parse_led_count(dev_payload, proto_ver)
            except Exception as parse_err:
                logger.warning("OpenRGB LED count parse error on dev %d: %s", dev_idx, parse_err)
                num_leds = 64
            if num_leds <= 0:
                continue
            _send_packet(sock, dev_idx, _PKT_SET_CUSTOM_MODE)
            colors_bytes = struct.pack("<BBBB", r, g, b, 0) * num_leds
            data_size = 4 + 2 + len(colors_bytes)
            update_payload = struct.pack("<IH", data_size, num_leds) + colors_bytes
            _send_packet(sock, dev_idx, _PKT_UPDATE_LEDS, update_payload)
        return True, int(device_count), None
    except Exception as exc:
        return False, 0, str(exc)
    finally:
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass
def _cli_set_all_color(r: int, g: int, b: int) -> Tuple[bool, Optional[str]]:
    exe = find_openrgb_cli()
    if not exe:
        return False, "OpenRGB.exe not found"
    hex_color = f"{max(0, min(255, int(r))):02X}{max(0, min(255, int(g))):02X}{max(0, min(255, int(b))):02X}"
    try:
        res = subprocess.run(
            [str(exe), "--mode", "static", "--color", hex_color],
            capture_output=True,
            text=True,
            timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
        )
        if res.returncode == 0:
            return True, None
        return False, (res.stderr or res.stdout or f"Exit code {res.returncode}").strip()
    except Exception as exc:
        return False, str(exc)
def get_status() -> Dict[str, Any]:
    sdk_connected = False
    device_count = 0
    sock = None
    try:
        sock, _ = _sdk_connect(timeout=0.8)
        _send_packet(sock, 0, _PKT_REQUEST_CONTROLLER_COUNT)
        _, _, count_payload = _recv_packet(sock)
        (device_count,) = struct.unpack_from("<I", count_payload, 0)
        sdk_connected = True
    except Exception:
        sdk_connected = False
    finally:
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass
    cli_path = find_openrgb_cli()
    return {
        "available": sdk_connected or (cli_path is not None),
        "sdk_connected": sdk_connected,
        "cli_available": cli_path is not None,
        "cli_path": str(cli_path) if cli_path else None,
        "device_count": int(device_count),
        "auto_off_enabled": is_openrgb_auto_off_enabled(),
        "host": OPENRGB_HOST,
        "port": OPENRGB_PORT,
    }
def set_all_color(r: int, g: int, b: int) -> Dict[str, Any]:
    ok, devices, sdk_err = _sdk_set_all_color(r, g, b)
    if ok:
        return {"success": True, "method": "sdk", "devices": devices, "error": None}
    cli_ok, cli_err = _cli_set_all_color(r, g, b)
    if cli_ok:
        return {"success": True, "method": "cli", "devices": 0, "error": None}
    if find_openrgb_cli() is None:
        friendly = "OpenRGB не найден на ПК. Нажмите «Скачать OpenRGB» для автоматической установки."
    else:
        friendly = f"OpenRGB не отвечает (SDK порт {OPENRGB_PORT} закрыт). Нажмите «Запустить SDK OpenRGB»."
    return {
        "success": False,
        "method": "none",
        "devices": 0,
        "error": friendly,
        "raw_error": f"SDK: {sdk_err}; CLI: {cli_err}",
    }
def start_openrgb_server() -> Dict[str, Any]:
    import time
    exe = find_openrgb_cli()
    if not exe:
        return {
            "success": False,
            "error": "OpenRGB.exe не найден. Нажмите «Скачать OpenRGB» для автоматической установки.",
        }
    st = get_status()
    if st.get("sdk_connected"):
        return {"success": True, "message": "SDK-сервер OpenRGB уже запущен.", **st}
    try:
        subprocess.Popen(
            [str(exe), "--server", "--startminimized"],
            cwd=str(exe.parent),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
        )
    except Exception as exc:
        return {"success": False, "error": f"Не удалось запустить OpenRGB.exe: {exc}"}
    for _ in range(12):
        time.sleep(0.5)
        st = get_status()
        if st.get("sdk_connected"):
            return {"success": True, "message": "SDK-сервер OpenRGB запущен и подключён.", **st}
    return {
        "success": True,
        "message": "OpenRGB запущен, но SDK-порт ещё инициализируется. Повторите через пару секунд.",
        **get_status(),
    }
def install_openrgb() -> Dict[str, Any]:
    import urllib.request
    import zipfile
    existing = find_openrgb_cli()
    if existing:
        srv = start_openrgb_server()
        return {
            "success": True,
            "already_installed": True,
            "path": str(existing),
            "message": f"OpenRGB уже установлен: {existing}",
            **srv,
        }
    target_dir = _PROJECT_ROOT / "tools" / "OpenRGB"
    target_dir.mkdir(parents=True, exist_ok=True)
    zip_path = target_dir / "OpenRGB_Portable.zip"
    last_err = None
    downloaded = False
    for url in _OPENRGB_DOWNLOAD_URLS:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "PCBotController/1.0"})
            with urllib.request.urlopen(req, timeout=45) as resp, open(zip_path, "wb") as out:
                shutil.copyfileobj(resp, out)
            if zip_path.stat().st_size > 1_000_000:
                downloaded = True
                break
        except Exception as exc:
            last_err = str(exc)
    if not downloaded:
        return {
            "success": False,
            "error": f"Не удалось скачать OpenRGB автоматически (проверьте интернет/VPN): {last_err}",
        }
    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            zf.extractall(target_dir)
    except Exception as exc:
        return {"success": False, "error": f"Ошибка распаковки архива OpenRGB: {exc}"}
    finally:
        try:
            zip_path.unlink(missing_ok=True)
        except Exception:
            pass
    exe_found = None
    for p in target_dir.rglob("OpenRGB.exe"):
        exe_found = p
        break
    if not exe_found:
        return {"success": False, "error": "Архив распакован, но OpenRGB.exe внутри не найден."}
    if exe_found.parent != target_dir:
        for item in exe_found.parent.iterdir():
            dst = target_dir / item.name
            if not dst.exists():
                shutil.move(str(item), str(dst))
        exe_found = target_dir / "OpenRGB.exe"
    srv = start_openrgb_server()
    return {
        "success": True,
        "path": str(exe_found),
        "message": "OpenRGB успешно скачан, установлен и запущен!",
        **srv,
    }
def turn_all_off() -> Dict[str, Any]:
    return set_all_color(0, 0, 0)
def auto_off_on_screen_sleep() -> bool:
\
\
\
    if not is_openrgb_auto_off_enabled():
        return False
    res = turn_all_off()
    if res.get("success"):
        logger.info("OpenRGB auto-off triggered via %s (devices=%s)", res.get("method"), res.get("devices"))
        return True
    logger.debug("OpenRGB auto-off skipped/unavailable: %s", res.get("error"))
    return False
