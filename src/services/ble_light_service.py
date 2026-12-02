\
\
\
\
from __future__ import annotations
import asyncio
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import threading
from typing import Any, Dict, List, Optional, Tuple
logger = logging.getLogger(__name__)
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
_STATE_FILE = _PROJECT_ROOT / "data" / "bot_state.json"
_STATE_LOCK = threading.Lock()
LED_NAME_HINTS = (
    "elk", "bledom", "melk", "bj_led", "bj-", "duoco", "sp105", "sp110", "sp611",
    "triones", "happy", "led", "rgb", "strip", "lamp", "govee", "ihoment",
    "magic", "lotus", "qhm", "zengge", "light", "cled", "ble_",
)
KNOWN_SERVICE_UUIDS = {
    "0000fff0-0000-1000-8000-00805f9b34fb": "elk_bledom",
    "0000ffd0-0000-1000-8000-00805f9b34fb": "triones",
    "0000ffd5-0000-1000-8000-00805f9b34fb": "triones",
    "0000ffe5-0000-1000-8000-00805f9b34fb": "magichome",
    "0000ffe0-0000-1000-8000-00805f9b34fb": "elk_bledom",
    "0000ee01-0000-1000-8000-00805f9b34fb": "bj_led",
    "00010203-0405-0607-0809-0a0b0c0d1910": "govee",
}
KNOWN_CHAR_UUIDS = {
    "0000fff3-0000-1000-8000-00805f9b34fb": "elk_bledom",
    "0000ffd9-0000-1000-8000-00805f9b34fb": "triones",
    "0000ffe9-0000-1000-8000-00805f9b34fb": "magichome",
    "0000ffe1-0000-1000-8000-00805f9b34fb": "elk_bledom",
    "0000ee02-0000-1000-8000-00805f9b34fb": "bj_led",
    "00010203-0405-0607-0809-0a0b0c0d2b11": "govee",
}
PROTOCOL_LABELS = {
    "magic_lantern": "Magic Lantern / LED LAMP (FFF0/FFF3)",
    "elk_bledom": "ELK-BLEDOM / MELK / DuoCo",
    "bj_led": "BJ_LED (китайская лента)",
    "triones": "Triones / HappyLighting",
    "magichome": "MagicHome / Zengge",
    "govee": "Govee / iHoment",
    "auto": "Автоподбор",
}
_last_scan_results: List[Dict[str, Any]] = []
def _read_state() -> Dict[str, Any]:
    if not _STATE_FILE.exists():
        return {}
    try:
        with open(_STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}
def _write_state(updates: Dict[str, Any]) -> None:
    with _STATE_LOCK:
        state = _read_state()
        state.update(updates)
        state["updated_at"] = datetime.now(timezone.utc).isoformat()
        try:
            _STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
            tmp = _STATE_FILE.with_suffix(".tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(state, f, indent=2, ensure_ascii=False)
            tmp.replace(_STATE_FILE)
        except Exception as exc:
            logger.error("Не удалось сохранить состояние BLE: %s", exc)
def get_saved_ble_device() -> Optional[Dict[str, Any]]:
    with _STATE_LOCK:
        dev = _read_state().get("ble_device")
        return dev if isinstance(dev, dict) else None
def save_ble_device(device: Dict[str, Any]) -> None:
    _write_state({"ble_device": device})
def _guess_protocol(name: str, service_uuids: List[str]) -> Tuple[str, bool]:
    low = (name or "").lower()
    for su in service_uuids:
        su_low = su.lower()
        if su_low in KNOWN_SERVICE_UUIDS:
            return KNOWN_SERVICE_UUIDS[su_low], True
    if any(k in low for k in ("bj_led", "bj-")):
        return "bj_led", True
    if any(k in low for k in ("elk", "bledom", "melk", "lotus", "duoco")):
        return "elk_bledom", True
    if any(k in low for k in ("triones", "happy", "lednet", "zengge")):
        return "triones", True
    if any(k in low for k in ("magic", "qhm")):
        return "magichome", True
    if any(k in low for k in ("govee", "ihoment")):
        return "govee", True
    is_likely = any(h in low for h in LED_NAME_HINTS)
    return ("elk_bledom" if is_likely else "auto"), is_likely
def _build_power_packet(protocol: str, on: bool) -> bytes:
    if protocol == "magic_lantern":
        if on:
            return bytes([0x7E, 0x04, 0x04, 0xF0, 0x00, 0x01, 0xFF, 0x00, 0xEF])
        return bytes([0x7E, 0x04, 0x04, 0x00, 0x00, 0x00, 0xFF, 0x00, 0xEF])
    if protocol == "bj_led":
        return bytes([0x69, 0x96, 0x02, 0x01, 0x01 if on else 0x00])
    if protocol == "triones":
        return bytes([0xCC, 0x23 if on else 0x24, 0x33])
    if protocol == "magichome":
        body = [0x71, 0x23 if on else 0x24, 0x0F]
        body.append(sum(body) & 0xFF)
        return bytes(body)
    if protocol == "govee":
        pkt = [0x33, 0x01, 0x01 if on else 0x00] + [0x00] * 16
        xor = 0
        for b in pkt:
            xor ^= b
        pkt.append(xor & 0xFF)
        return bytes(pkt)
    if on:
        return bytes([0x7E, 0x00, 0x04, 0xF0, 0x00, 0x01, 0xFF, 0x00, 0xEF])
    return bytes([0x7E, 0x00, 0x04, 0x00, 0x00, 0x00, 0xFF, 0x00, 0xEF])
def _build_color_packet(protocol: str, r: int, g: int, b: int) -> bytes:
    r = max(0, min(255, int(r)))
    g = max(0, min(255, int(g)))
    b = max(0, min(255, int(b)))
    if protocol == "magic_lantern":
        return bytes([0x7E, 0x07, 0x05, 0x03, r, g, b, 0x10, 0xEF])
    if protocol == "bj_led":
        return bytes([0x69, 0x96, 0x05, 0x02, r, g, b, 0xFF])
    if protocol == "triones":
        return bytes([0x56, r, g, b, 0x00, 0xF0, 0xAA])
    if protocol == "magichome":
        body = [0x31, r, g, b, 0x00, 0xF0, 0x0F]
        body.append(sum(body) & 0xFF)
        return bytes(body)
    if protocol == "govee":
        pkt = [0x33, 0x05, 0x02, r, g, b] + [0x00] * 13
        xor = 0
        for val in pkt:
            xor ^= val
        pkt.append(xor & 0xFF)
        return bytes(pkt)
    return bytes([0x7E, 0x00, 0x05, 0x03, r, g, b, 0x00, 0xEF])
def _run_mta_sync(coro_fn):
    import ctypes
    import os
    holder: Dict[str, Any] = {}
    def _worker():
        if os.name == "nt":
            try:
                ctypes.windll.ole32.CoInitializeEx(None, 0)                        
            except Exception:
                pass
        try:
            holder["result"] = asyncio.run(coro_fn())
        except Exception as exc:
            holder["error"] = exc
        finally:
            if os.name == "nt":
                try:
                    ctypes.windll.ole32.CoUninitialize()
                except Exception:
                    pass
    t = threading.Thread(target=_worker, daemon=True)
    t.start()
    t.join()
    if "error" in holder:
        raise holder["error"]
    return holder.get("result")
async def _run_mta_async(coro_fn):
    return await asyncio.to_thread(_run_mta_sync, coro_fn)
async def scan_ble_lights(timeout: float = 5.0, via: str = "pc") -> Dict[str, Any]:
    global _last_scan_results
    via_mode = (via or "pc").strip().lower()
    if via_mode == "esp32":
        def _esp32_scan() -> Dict[str, Any]:
            from src.services.light_service import _send_command, is_pc_sync_port_open
            if not is_pc_sync_port_open():
                return {
                    "success": False,
                    "devices": [],
                    "error": "ESP32 не подключена (агент pc_sync на порту 28132 недоступен). Подключите ESP32 или выберите «Bluetooth модуль ПК».",
                }
            resp = _send_command("BLE_SCAN", timeout=max(5.0, float(timeout) + 2.0), auto_start=False)
            if not resp:
                return {
                    "success": False,
                    "devices": [],
                    "error": "ESP32 не ответила на команду сканирования BLE_SCAN.",
                }
            low = resp.lower()
            if "unknown" in low or "invalid" in low or "err" in low and "ok" not in low:
                return {
                    "success": False,
                    "devices": [],
                    "error": "Прошивка вашей ESP32 не поддерживает BLE_SCAN (работает только проводное управление лентой). Выберите способ «Bluetooth модуль ПК».",
                }
            devices: List[Dict[str, Any]] = []
            try:
                raw_json = resp.split(" ", 1)[1] if resp.startswith("OK ") else resp
                parsed = json.loads(raw_json)
                if isinstance(parsed, list):
                    for d in parsed:
                        if not isinstance(d, dict):
                            continue
                        name = str(d.get("name") or "BLE устройство").strip()
                        addr = str(d.get("address") or d.get("mac") or "").strip()
                        rssi = d.get("rssi", -75)
                        proto, is_likely = _guess_protocol(name, [])
                        if addr:
                            devices.append({
                                "address": addr,
                                "name": name,
                                "rssi": rssi,
                                "protocol": proto,
                                "protocol_label": PROTOCOL_LABELS.get(proto, proto),
                                "is_likely_led": is_likely,
                                "service_uuids": [],
                                "via": "esp32",
                            })
            except Exception:
                pass
            devices.sort(key=lambda x: (not x["is_likely_led"], -(x["rssi"] or -99)))
            return {"success": True, "devices": devices, "count": len(devices), "via": "esp32"}
        res = await asyncio.to_thread(_esp32_scan)
        if res.get("success"):
            _last_scan_results = res.get("devices", [])
        return res
    try:
        from bleak import BleakScanner
    except ImportError:
        return {
            "success": False,
            "devices": [],
            "error": "Библиотека bleak не установлена. Перезапустите установку зависимостей.",
        }
    try:
        discovered = await _run_mta_async(lambda: BleakScanner.discover(timeout=timeout, return_adv=True))
    except Exception as exc:
        msg = str(exc)
        if "WinRT" in msg or "adapter" in msg.lower() or "bluetooth" in msg.lower():
            return {
                "success": False,
                "devices": [],
                "error": "Bluetooth-адаптер выключен или не найден на этом ПК. Включите Bluetooth в настройках Windows.",
            }
        return {"success": False, "devices": [], "error": f"Ошибка сканирования Bluetooth: {msg}"}
    items: List[Dict[str, Any]] = []
    for addr, (dev, adv) in discovered.items():
        name = (dev.name or getattr(adv, "local_name", None) or "Неизвестное устройство").strip()
        uuids = list(getattr(adv, "service_uuids", None) or [])
        rssi = getattr(adv, "rssi", None)
        proto, is_likely = _guess_protocol(name, uuids)
        items.append({
            "address": addr,
            "name": name,
            "rssi": rssi if rssi is not None else -99,
            "protocol": proto,
            "protocol_label": PROTOCOL_LABELS.get(proto, proto),
            "is_likely_led": is_likely,
            "service_uuids": uuids,
        })
    items.sort(key=lambda x: (not x["is_likely_led"], -(x["rssi"] or -99)))
    _last_scan_results = items
    hint = None
    if len(items) == 0:
        try:
            from src.services.light_service import get_light_status
            st = get_light_status()
            if st.get("available") and st.get("running") and st.get("port"):
                hint = f"Устройства не найдены, так как ESP32 ({st.get('port')}) сейчас удерживает BLE-подключение к ленте. Отключите ESP32 от USB, чтобы лента стала видна Bluetooth ПК и телефону."
        except Exception:
            pass
    return {"success": True, "devices": items, "count": len(items), "hint": hint}
async def probe_and_select(address: str, protocol_override: Optional[str] = None) -> Dict[str, Any]:
    try:
        from bleak import BleakClient
    except ImportError:
        return {"success": False, "error": "Библиотека bleak не установлена."}
    address = (address or "").strip()
    if not address:
        return {"success": False, "error": "Не указан MAC-адрес Bluetooth-устройства."}
    async def _probe_inner() -> Dict[str, Any]:
        async with BleakClient(address, timeout=8.0) as client:
            if not client.is_connected:
                return {"success": False, "error": "Не удалось подключиться к устройству по Bluetooth."}
            write_chars: List[Dict[str, Any]] = []
            detected_proto = None
            preferred_char = None
            for service in client.services:
                s_uuid = str(service.uuid).lower()
                if s_uuid in KNOWN_SERVICE_UUIDS and not detected_proto:
                    detected_proto = KNOWN_SERVICE_UUIDS[s_uuid]
                for ch in service.characteristics:
                    props = set(ch.properties or [])
                    if "write" in props or "write-without-response" in props:
                        c_uuid = str(ch.uuid).lower()
                        write_chars.append({
                            "uuid": str(ch.uuid),
                            "service_uuid": str(service.uuid),
                            "without_response": "write-without-response" in props,
                        })
                        if c_uuid in KNOWN_CHAR_UUIDS and not preferred_char:
                            preferred_char = write_chars[-1]
                            detected_proto = KNOWN_CHAR_UUIDS[c_uuid]
            if not write_chars:
                return {
                    "success": False,
                    "error": "У этого устройства не найдены управляемые характеристики (GATT Write). Возможно, это не LED-лента.",
                }
            chosen = preferred_char or write_chars[0]
            proto = (
                protocol_override
                if protocol_override and protocol_override != "auto"
                else (detected_proto or "elk_bledom")
            )
            name = address
            for item in _last_scan_results:
                if item.get("address", "").lower() == address.lower():
                    name = item.get("name", address)
                    break
            saved = {
                "address": address,
                "name": name,
                "protocol": proto,
                "protocol_label": PROTOCOL_LABELS.get(proto, proto),
                "char_uuid": chosen["uuid"],
                "without_response": chosen["without_response"],
                "available_chars": [c["uuid"] for c in write_chars],
            }
            save_ble_device(saved)
            return {"success": True, "device": saved}
    try:
        return await _run_mta_async(_probe_inner)
    except Exception as exc:
        return {
            "success": False,
            "error": f"Не удалось опросить Bluetooth-устройство ({address}): {exc}",
        }
async def _send_packet(packet: bytes, char_uuid: Optional[str] = None) -> Dict[str, Any]:
    saved = get_saved_ble_device()
    if not saved:
        return {
            "success": False,
            "error": "Bluetooth-лента не выбрана. Сначала нажмите «Сканировать Bluetooth» и выберите ленту.",
        }
    try:
        from bleak import BleakClient
    except ImportError:
        return {"success": False, "error": "Библиотека bleak не установлена."}
    address = saved["address"]
    target_char = char_uuid or saved.get("char_uuid")
    without_resp = bool(saved.get("without_response", True))
    async def _send_inner() -> Dict[str, Any]:
        async with BleakClient(address, timeout=7.0) as client:
            await client.write_gatt_char(target_char, packet, response=not without_resp)
        return {"success": True, "device": saved}
    try:
        return await _run_mta_async(_send_inner)
    except Exception as exc:
        return {
            "success": False,
            "error": f"Ошибка отправки команды на ленту «{saved.get('name', address)}»: {exc}",
        }
def set_ble_color_sync(r: int, g: int, b: int, protocol_override: Optional[str] = None) -> Dict[str, Any]:
    return _run_mta_sync(lambda: set_ble_color(r, g, b, protocol_override=protocol_override))
async def set_ble_power(on: bool, protocol_override: Optional[str] = None) -> Dict[str, Any]:
    saved = get_saved_ble_device()
    if not saved:
        return {
            "success": False,
            "error": "Bluetooth-лента не подключена. Нажмите «Сканировать Bluetooth».",
        }
    proto = protocol_override or saved.get("protocol", "elk_bledom")
    if proto != saved.get("protocol"):
        saved["protocol"] = proto
        saved["protocol_label"] = PROTOCOL_LABELS.get(proto, proto)
        save_ble_device(saved)
    pkt = _build_power_packet(proto, on)
    res = await _send_packet(pkt)
    if res.get("success"):
        res["power"] = on
    return res
async def set_ble_color(r: int, g: int, b: int, protocol_override: Optional[str] = None) -> Dict[str, Any]:
    saved = get_saved_ble_device()
    if not saved:
        return {
            "success": False,
            "error": "Bluetooth-лента не подключена. Нажмите «Сканировать Bluetooth».",
        }
    proto = protocol_override or saved.get("protocol", "elk_bledom")
    if proto != saved.get("protocol"):
        saved["protocol"] = proto
        saved["protocol_label"] = PROTOCOL_LABELS.get(proto, proto)
        save_ble_device(saved)
    pkt = _build_color_packet(proto, r, g, b)
    res = await _send_packet(pkt)
    if res.get("success"):
        res["color"] = [r, g, b]
    return res
def get_ble_status() -> Dict[str, Any]:
    try:
        import bleak              
        bleak_ok = True
    except ImportError:
        bleak_ok = False
    return {
        "available": bleak_ok,
        "selected": get_saved_ble_device(),
        "last_scan": _last_scan_results,
        "protocols": [
            {"id": k, "label": v}
            for k, v in PROTOCOL_LABELS.items()
            if k != "auto"
        ],
    }
