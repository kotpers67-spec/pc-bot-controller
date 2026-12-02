\
\
\
from __future__ import annotations
import base64
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
from typing import Iterable
DPAPI_PREFIX = "dpapi:"
ENCRYPTED_ENV_KEYS = ("TELEGRAM_BOT_TOKEN", "GEMINI_API_KEY")
class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]
def encrypt_secret(plaintext: str) -> str:
    if not plaintext:
        return ""
    s = str(plaintext).strip()
    if s.startswith(DPAPI_PREFIX):
        return s
    if os.name != "nt":
        return s
    try:
        raw = s.encode("utf-8")
        blob_in = _DATA_BLOB(len(raw), ctypes.create_string_buffer(raw, len(raw)))
        blob_out = _DATA_BLOB()
        ok = ctypes.windll.crypt32.CryptProtectData(
            ctypes.byref(blob_in),
            "PCBotControllerSecret",
            None,
            None,
            None,
            0x01,                             
            ctypes.byref(blob_out),
        )
        if not ok:
            return s
        try:
            encrypted = ctypes.string_at(blob_out.pbData, blob_out.cbData)
            return DPAPI_PREFIX + base64.b64encode(encrypted).decode("ascii")
        finally:
            ctypes.windll.kernel32.LocalFree(blob_out.pbData)
    except Exception:
        return s
def decrypt_secret(value: str) -> str:
    if not value:
        return ""
    s = str(value).strip()
    if not s.startswith(DPAPI_PREFIX):
        return s
    if os.name != "nt":
        return s
    try:
        payload = base64.b64decode(s[len(DPAPI_PREFIX):])
        blob_in = _DATA_BLOB(len(payload), ctypes.create_string_buffer(payload, len(payload)))
        blob_out = _DATA_BLOB()
        ok = ctypes.windll.crypt32.CryptUnprotectData(
            ctypes.byref(blob_in),
            None,
            None,
            None,
            None,
            0x01,
            ctypes.byref(blob_out),
        )
        if not ok:
            return s
        try:
            plain = ctypes.string_at(blob_out.pbData, blob_out.cbData)
            return plain.decode("utf-8")
        finally:
            ctypes.windll.kernel32.LocalFree(blob_out.pbData)
    except Exception:
        return s
def migrate_env_secrets(env_path: Path, keys: Iterable[str] = ENCRYPTED_ENV_KEYS) -> bool:
    if not env_path.is_file():
        return False
    target_keys = set(keys)
    lines = env_path.read_text(encoding="utf-8", errors="ignore").splitlines()
    changed = False
    new_lines = []
    for raw in lines:
        s = raw.strip()
        if not s or s.startswith("#") or "=" not in s:
            new_lines.append(raw)
            continue
        k, v = s.split("=", 1)
        k_clean = k.strip()
        v_clean = v.strip()
        if (v_clean.startswith('"') and v_clean.endswith('"')) or (v_clean.startswith("'") and v_clean.endswith("'")):
            v_clean = v_clean[1:-1]
        if k_clean in target_keys and v_clean and not v_clean.startswith(DPAPI_PREFIX):
            enc = encrypt_secret(v_clean)
            if enc != v_clean:
                new_lines.append(f"{k_clean}={enc}")
                changed = True
                continue
        new_lines.append(raw)
    if changed:
        tmp = env_path.with_suffix(".env.tmp")
        tmp.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
        os.replace(tmp, env_path)
    return changed
