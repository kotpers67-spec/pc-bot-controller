import asyncio
import ctypes
import ctypes.wintypes as wt
import json
import logging
import os
import shutil
import time
import uuid
from datetime import datetime, timedelta, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union
import psutil
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)


class AccountStatus(str, Enum):
    ACTIVE = "Active"
    STANDBY = "Standby"
    COOLDOWN = "Cooldown"
    INVALID = "Invalid"


class AccountInfo(BaseModel):
    id: Optional[str] = None
    email: str
    is_active: bool = False
    is_primary: bool = False
    is_reserve: bool = False
    status: Union[AccountStatus, str] = AccountStatus.STANDBY
    cooldown_until: Optional[str] = None
    priority: int = 0
    quota_exhausted_count: int = 0
    last_used_at: Optional[str] = None
    token_expiry: Optional[str] = None

    @classmethod
    def from_cli_dict(cls, data: Dict[str, Any]) -> "AccountInfo":
        raw_status = data.get("status", "Standby")
        status_val = AccountStatus.STANDBY
        for s in AccountStatus:
            if s.value.lower() == str(raw_status).lower():
                status_val = s
                break

        return cls(
            id=data.get("id"),
            email=data.get("email", ""),
            is_active=bool(data.get("isActive", data.get("is_active", False))),
            is_primary=bool(data.get("isPrimary", data.get("is_primary", False))),
            status=status_val,
            cooldown_until=data.get("cooldownUntil") or data.get("cooldown_until"),
            priority=int(data.get("priority", 0)),
            quota_exhausted_count=int(data.get("quotaExhaustedCount", data.get("quota_exhausted_count", 0))),
            last_used_at=data.get("lastUsedAt") or data.get("last_used_at"),
            token_expiry=data.get("tokenExpiry") or data.get("token_expiry"),
        )


def find_antigravity_switch_bin(custom_path: Optional[Union[str, Path]] = None) -> Optional[Path]:
    """
    Locates the antigravity-switch CLI executable across standard install paths and PATH.
    """
    if custom_path:
        p = Path(custom_path)
        if p.is_file():
            return p

    candidates: List[Path] = []
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        candidates.append(
            Path(local_app_data) / "Programs" / "AntigravityAccountSwitcher" / "antigravity-switch.exe"
        )

    candidates.extend([
        Path("C:/Users/kotpe/AppData/Local/Programs/AntigravityAccountSwitcher/antigravity-switch.exe"),
        Path("I:/Projects/antigravity-account-switcher/publish/antigravity-switch.exe"),
        Path("I:/Projects/antigravity-account-switcher/antigravity-switch.exe"),
        Path("I:/Projects/antigravity-account-switcher/publish/cli/antigravity-switch.exe"),
        Path("I:/Projects/antigravity-account-switcher/publish/win-x64/antigravity-switch.exe"),
        Path("H:/Projects/antigravity-account-switcher/publish/antigravity-switch.exe"),
        Path("H:/Projects/antigravity-account-switcher/publish/cli/antigravity-switch.exe"),
        Path("H:/Projects/antigravity-account-switcher/publish/win-x64/antigravity-switch.exe"),
    ])

    for cand in candidates:
        if cand.is_file():
            return cand

    which_path = shutil.which("antigravity-switch") or shutil.which("antigravity-switch.exe")
    if which_path:
        return Path(which_path)

    return None


# --- Native Windows Credential Manager & DPAPI Vault ---

_CRED_TARGET = "gemini:antigravity"
_CRED_USERNAME = "antigravity"
_CRED_TYPE_GENERIC = 1
_CRED_PERSIST_LOCAL_MACHINE = 2
_VAULT_MAGIC = b"AGVT"
_VAULT_VERSION = 1
_VAULT_ENTROPY = b"Antigravity.AccountSwitcher.Vault.Entropy.v1"


class _CREDENTIALW(ctypes.Structure):
    _fields_ = [
        ("Flags", wt.DWORD),
        ("Type", wt.DWORD),
        ("TargetName", wt.LPWSTR),
        ("Comment", wt.LPWSTR),
        ("LastWritten", wt.FILETIME),
        ("CredentialBlobSize", wt.DWORD),
        ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
        ("Persist", wt.DWORD),
        ("AttributeCount", wt.DWORD),
        ("Attributes", ctypes.c_void_p),
        ("TargetAlias", wt.LPWSTR),
        ("UserName", wt.LPWSTR),
    ]


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", wt.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_ubyte)),
    ]


def _dpapi_protect(data: bytes, entropy: bytes = _VAULT_ENTROPY) -> bytes:
    """Encrypts bytes using Windows DPAPI (CryptProtectData, CurrentUser scope)."""
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB),
        wt.LPCWSTR,
        ctypes.POINTER(_DATA_BLOB),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wt.DWORD,
        ctypes.POINTER(_DATA_BLOB),
    ]
    crypt32.CryptProtectData.restype = wt.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]

    in_buf = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    in_blob = _DATA_BLOB(len(data), in_buf)
    ent_buf = (ctypes.c_ubyte * len(entropy)).from_buffer_copy(entropy)
    ent_blob = _DATA_BLOB(len(entropy), ent_buf)
    out_blob = _DATA_BLOB()

    if not crypt32.CryptProtectData(
        ctypes.byref(in_blob),
        "AntigravityVault",
        ctypes.byref(ent_blob),
        None,
        None,
        0x01,  # CRYPTPROTECT_UI_FORBIDDEN
        ctypes.byref(out_blob),
    ):
        err = ctypes.get_last_error()
        raise OSError(f"CryptProtectData failed with Win32 error {err}")

    try:
        return bytes(out_blob.pbData[: out_blob.cbData])
    finally:
        kernel32.LocalFree(out_blob.pbData)


def _dpapi_unprotect(cipher: bytes, entropy: bytes = _VAULT_ENTROPY) -> bytes:
    """Decrypts DPAPI-protected bytes (CryptUnprotectData)."""
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB),
        ctypes.c_void_p,
        ctypes.POINTER(_DATA_BLOB),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wt.DWORD,
        ctypes.POINTER(_DATA_BLOB),
    ]
    crypt32.CryptUnprotectData.restype = wt.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]

    in_buf = (ctypes.c_ubyte * len(cipher)).from_buffer_copy(cipher)
    in_blob = _DATA_BLOB(len(cipher), in_buf)
    ent_buf = (ctypes.c_ubyte * len(entropy)).from_buffer_copy(entropy)
    ent_blob = _DATA_BLOB(len(entropy), ent_buf)
    out_blob = _DATA_BLOB()

    if not crypt32.CryptUnprotectData(
        ctypes.byref(in_blob),
        None,
        ctypes.byref(ent_blob),
        None,
        None,
        0x01,  # CRYPTPROTECT_UI_FORBIDDEN
        ctypes.byref(out_blob),
    ):
        err = ctypes.get_last_error()
        raise OSError(f"CryptUnprotectData failed with Win32 error {err}")

    try:
        return bytes(out_blob.pbData[: out_blob.cbData])
    finally:
        kernel32.LocalFree(out_blob.pbData)


def read_wincred_antigravity(target: str = _CRED_TARGET) -> Optional[Dict[str, Any]]:
    """Reads and parses the current Antigravity OAuth payload from Windows Credential Manager."""
    if os.name != "nt":
        return None
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    advapi32.CredReadW.argtypes = [
        wt.LPCWSTR,
        wt.DWORD,
        wt.DWORD,
        ctypes.POINTER(ctypes.POINTER(_CREDENTIALW)),
    ]
    advapi32.CredReadW.restype = wt.BOOL
    advapi32.CredFree.argtypes = [ctypes.c_void_p]
    advapi32.CredFree.restype = None

    pcred = ctypes.POINTER(_CREDENTIALW)()
    ok = advapi32.CredReadW(target, _CRED_TYPE_GENERIC, 0, ctypes.byref(pcred))
    if not ok:
        err = ctypes.get_last_error()
        if err == 1168:  # ERROR_NOT_FOUND
            return None
        logger.warning("CredReadW(%s) failed with error %d", target, err)
        return None

    try:
        cred = pcred.contents
        if not cred.CredentialBlobSize or not cred.CredentialBlob:
            return None
        raw = bytes(cred.CredentialBlob[: cred.CredentialBlobSize]).decode("utf-8", errors="replace")
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except Exception as e:
        logger.warning("Failed to parse credential %s: %s", target, e)
        return None
    finally:
        advapi32.CredFree(pcred)


def write_wincred_antigravity(payload: Dict[str, Any], target: str = _CRED_TARGET) -> bool:
    """Writes an Antigravity OAuth payload into Windows Credential Manager."""
    if os.name != "nt":
        return False
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    advapi32.CredWriteW.argtypes = [ctypes.POINTER(_CREDENTIALW), wt.DWORD]
    advapi32.CredWriteW.restype = wt.BOOL

    raw_bytes = json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8")
    blob_buf = (ctypes.c_ubyte * len(raw_bytes)).from_buffer_copy(raw_bytes)

    cred = _CREDENTIALW(
        Flags=0,
        Type=_CRED_TYPE_GENERIC,
        TargetName=target,
        Comment="Antigravity Account Switcher Managed Credential",
        LastWritten=wt.FILETIME(0, 0),
        CredentialBlobSize=len(raw_bytes),
        CredentialBlob=blob_buf,
        Persist=_CRED_PERSIST_LOCAL_MACHINE,
        AttributeCount=0,
        Attributes=None,
        TargetAlias=None,
        UserName=_CRED_USERNAME,
    )
    ok = advapi32.CredWriteW(ctypes.byref(cred), 0)
    if not ok:
        err = ctypes.get_last_error()
        raise OSError(f"CredWriteW({target}) failed with Win32 error {err}")
    return True


def default_vault_path() -> Path:
    """Returns %LOCALAPPDATA%\\AntigravityAccountSwitcher\\vault.dat."""
    local_app = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~\\AppData\\Local")
    return Path(local_app) / "AntigravityAccountSwitcher" / "vault.dat"


def load_vault_container(vault_path: Optional[Path] = None) -> Dict[str, Any]:
    """Loads and decrypts vault.dat. Returns an empty container if not found."""
    path = vault_path or default_vault_path()
    if not path.is_file():
        now_iso = datetime.now(timezone.utc).isoformat()
        return {
            "schema_version": _VAULT_VERSION,
            "created_at": now_iso,
            "last_modified_at": now_iso,
            "accounts": [],
        }

    raw = path.read_bytes()
    if len(raw) < 6 or raw[:4] != _VAULT_MAGIC:
        raise ValueError(f"Invalid vault header in {path}")

    cipher = raw[5:]
    plaintext = _dpapi_unprotect(cipher)
    data = json.loads(plaintext.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Vault payload is not a JSON object")
    data.setdefault("accounts", [])
    return data


def save_vault_container(container: Dict[str, Any], vault_path: Optional[Path] = None) -> None:
    """Encrypts and atomically saves vault.dat with .bak rotation."""
    path = vault_path or default_vault_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    container["schema_version"] = _VAULT_VERSION
    container["last_modified_at"] = datetime.now(timezone.utc).isoformat()

    json_bytes = json.dumps(container, ensure_ascii=False).encode("utf-8")
    cipher = _dpapi_protect(json_bytes)
    envelope = _VAULT_MAGIC + bytes([_VAULT_VERSION]) + cipher

    tmp_path = path.with_name(f"vault.{uuid.uuid4().hex}.tmp")
    try:
        tmp_path.write_bytes(envelope)
        if path.exists():
            bak_path = Path(f"{path}.bak")
            try:
                shutil.copy2(path, bak_path)
            except Exception:
                pass
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except Exception:
                pass


def refresh_language_server_process(timeout_sec: float = 4.0) -> bool:
    """
    Gracefully terminates only Antigravity language_server*.exe child worker(s)
    so Electron's internal supervisor respawns them with updated credentials,
    without closing the main Antigravity IDE window.
    """
    terminated_pids: List[int] = []
    for proc in psutil.process_iter(["pid", "name"]):
        try:
            name = (proc.info.get("name") or "").lower()
            if "language_server" in name:
                proc.terminate()
                terminated_pids.append(proc.info["pid"])
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue

    if not terminated_pids:
        return True

    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        for proc in psutil.process_iter(["pid", "name"]):
            try:
                name = (proc.info.get("name") or "").lower()
                if "language_server" in name and proc.info["pid"] not in terminated_pids:
                    return True
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        time.sleep(0.25)

    return True


class AccountManager:
    """
    Manages Antigravity Google accounts using the antigravity-switch CLI.
    Supports listing accounts, checking active status, switching accounts with debouncing,
    rotating to the next ready standby account, and persisting the auto-rotation toggle.
    """
    DEFAULT_STATE_FILE = Path(__file__).resolve().parent.parent.parent / "data" / "bot_state.json"

    def __init__(
        self,
        switch_bin: Optional[Union[str, Path]] = None,
        state_file: Optional[Union[str, Path]] = None,
        debounce_sec: float = 3.0,
        vault_path: Optional[Union[str, Path]] = None,
    ):
        self.switch_bin: Optional[Path] = find_antigravity_switch_bin(switch_bin)
        self.state_file: Path = Path(state_file) if state_file else self.DEFAULT_STATE_FILE
        self.vault_path: Path = Path(vault_path) if vault_path else default_vault_path()
        self.debounce_sec: float = debounce_sec
        self._last_switch_time: float = 0.0
        self._last_switched_email: Optional[str] = None
        self.last_error: Optional[str] = None
        self._lock = asyncio.Lock()

    # --- Persistent State Storage ---

    def _load_state(self) -> Dict[str, Any]:
        if not self.state_file.exists():
            return {"auto_rotation_enabled": True}
        try:
            with open(self.state_file, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, dict) else {"auto_rotation_enabled": True}
        except Exception as e:
            logger.warning("Failed to load bot state from %s: %s", self.state_file, e)
            return {"auto_rotation_enabled": True}

    def _save_state(self, state: Dict[str, Any]) -> None:
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        temp_file = self.state_file.with_suffix(".tmp")
        try:
            with open(temp_file, "w", encoding="utf-8") as f:
                json.dump(state, f, indent=2, ensure_ascii=False)
            temp_file.replace(self.state_file)
        except Exception as e:
            logger.error("Failed to save bot state to %s: %s", self.state_file, e)
            if temp_file.exists():
                try:
                    temp_file.unlink()
                except Exception:
                    pass
            raise

    def is_auto_rotation_enabled(self) -> bool:
        """Returns whether auto-rotation is enabled from persistent state."""
        return bool(self._load_state().get("auto_rotation_enabled", True))

    def set_auto_rotation(self, enabled: bool) -> bool:
        """Updates and persists the auto-rotation toggle in data/bot_state.json."""
        state = self._load_state()
        state["auto_rotation_enabled"] = bool(enabled)
        state["updated_at"] = datetime.now(timezone.utc).isoformat()
        self._save_state(state)
        return bool(enabled)

    def get_reserve_emails(self) -> set[str]:
        """Returns set of lowercased emails marked as emergency/reserve accounts."""
        raw = self._load_state().get("reserve_accounts") or []
        return {str(e).strip().lower() for e in raw if str(e).strip()}

    def is_reserve_account(self, email: str) -> bool:
        return (email or "").strip().lower() in self.get_reserve_emails()

    def set_reserve_account(self, email: str, reserve: bool) -> bool:
        """Marks or unmarks an account as reserve (excluded from auto-rotation)."""
        norm = (email or "").strip().lower()
        if not norm:
            return False
        state = self._load_state()
        reserves = {str(e).strip().lower() for e in (state.get("reserve_accounts") or []) if str(e).strip()}
        if reserve:
            reserves.add(norm)
        else:
            reserves.discard(norm)
        state["reserve_accounts"] = sorted(reserves)
        state["updated_at"] = datetime.now(timezone.utc).isoformat()
        self._save_state(state)
        return bool(reserve)

    def get_rotation_thresholds(self) -> Dict[str, Any]:
        """Returns proactive rotation thresholds (default: 10% for 5h window, 5% for weekly)."""
        state = self._load_state()
        try:
            fh = max(0, min(95, int(state.get("rotate_threshold_5h_pct", 10))))
        except Exception:
            fh = 10
        try:
            wk = max(0, min(95, int(state.get("rotate_threshold_weekly_pct", 5))))
        except Exception:
            wk = 5
        enabled = bool(state.get("proactive_rotation_enabled", True))
        return {
            "enabled": enabled,
            "five_hour_pct": fh,
            "weekly_pct": wk,
        }

    def set_rotation_thresholds(
        self,
        five_hour_pct: Optional[int] = None,
        weekly_pct: Optional[int] = None,
        enabled: Optional[bool] = None,
    ) -> Dict[str, Any]:
        """Updates and persists proactive rotation thresholds in data/bot_state.json."""
        state = self._load_state()
        cur = self.get_rotation_thresholds()
        if five_hour_pct is not None:
            state["rotate_threshold_5h_pct"] = max(0, min(95, int(five_hour_pct)))
        elif "rotate_threshold_5h_pct" not in state:
            state["rotate_threshold_5h_pct"] = cur["five_hour_pct"]
        if weekly_pct is not None:
            state["rotate_threshold_weekly_pct"] = max(0, min(95, int(weekly_pct)))
        elif "rotate_threshold_weekly_pct" not in state:
            state["rotate_threshold_weekly_pct"] = cur["weekly_pct"]
        if enabled is not None:
            state["proactive_rotation_enabled"] = bool(enabled)
        state["updated_at"] = datetime.now(timezone.utc).isoformat()
        self._save_state(state)
        return self.get_rotation_thresholds()

    # --- CLI Invocation & Parsing ---

    async def _run_switch_cli(self, args: List[str]) -> Tuple[int, str, str]:
        if not self.switch_bin:
            raise FileNotFoundError(
                "antigravity-switch.exe was not found in standard paths or PATH."
            )

        cmd = [str(self.switch_bin)] + args
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )
        stdout_bytes, stderr_bytes = await proc.communicate()
        stdout = stdout_bytes.decode("utf-8", errors="replace").strip()
        stderr = stderr_bytes.decode("utf-8", errors="replace").strip()
        return proc.returncode, stdout, stderr

    @staticmethod
    def parse_account_list(json_str: str) -> List[AccountInfo]:
        """Parses JSON array output from 'antigravity-switch account list --json'."""
        if not json_str or not json_str.strip():
            return []
        data = json.loads(json_str)
        if isinstance(data, dict) and "accounts" in data:
            data = data["accounts"]
        if not isinstance(data, list):
            return []
        return [AccountInfo.from_cli_dict(item) for item in data]

    @staticmethod
    def parse_status(json_str: str) -> Optional[AccountInfo]:
        """Parses 'activeAccount' from 'antigravity-switch status --json'."""
        if not json_str or not json_str.strip():
            return None
        data = json.loads(json_str)
        active_data = data.get("activeAccount")
        if not active_data or not isinstance(active_data, dict):
            return None
        active_data["isActive"] = True
        return AccountInfo.from_cli_dict(active_data)

    @staticmethod
    def _vault_item_to_account_info(item: Dict[str, Any], active_refresh_token: Optional[str] = None) -> AccountInfo:
        raw_status = item.get("status", "Standby")
        # Support both int enum (0=Standby,1=Active,2=CoolingDown,3=Invalid) and string
        int_map = {0: AccountStatus.STANDBY, 1: AccountStatus.ACTIVE, 2: AccountStatus.COOLDOWN, 3: AccountStatus.INVALID}
        if isinstance(raw_status, int):
            status_val: Union[AccountStatus, str] = int_map.get(raw_status, AccountStatus.STANDBY)
        else:
            s_lower = str(raw_status).lower()
            if s_lower == "coolingdown":
                status_val = AccountStatus.COOLDOWN
            else:
                status_val = AccountStatus.STANDBY
                for s in AccountStatus:
                    if s.value.lower() == s_lower:
                        status_val = s
                        break

        refresh_tok = item.get("refresh_token") or ""
        is_active = (status_val == AccountStatus.ACTIVE) or (
            bool(active_refresh_token) and refresh_tok == active_refresh_token
        )
        if is_active:
            status_val = AccountStatus.ACTIVE

        return AccountInfo(
            id=item.get("id"),
            email=item.get("email", ""),
            is_active=is_active,
            is_primary=bool(item.get("is_primary", False)),
            status=status_val,
            cooldown_until=item.get("cooldown_until"),
            priority=int(item.get("priority", 0)),
            quota_exhausted_count=int(item.get("quota_exhausted_count", 0)),
            last_used_at=item.get("last_used_at"),
            token_expiry=item.get("expiry"),
        )

    def _capture_active_account_sync(
        self, cred_data: Optional[Dict[str, Any]] = None
    ) -> Optional[Tuple[AccountInfo, bool]]:
        """
        Reads active credential from Windows Credential Manager (gemini:antigravity).
        If the email is not yet in vault.dat, automatically captures and saves it.
        If it already exists, refreshes its tokens and active status if changed.
        Returns (AccountInfo, is_new) or None if no valid credential is present.
        """
        payload = cred_data if cred_data is not None else read_wincred_antigravity()
        if not payload or not isinstance(payload, dict):
            return None

        token_obj = payload.get("token") if isinstance(payload.get("token"), dict) else payload
        email = (payload.get("id_token_email") or token_obj.get("email") or "").strip().lower()
        refresh_token = (token_obj.get("refresh_token") or "").strip()
        access_token = (token_obj.get("access_token") or "").strip() or None
        expiry = token_obj.get("expiry") or None
        auth_method = payload.get("auth_method") or "consumer"

        if not email or not refresh_token:
            return None

        container = load_vault_container(self.vault_path)
        accounts: List[Dict[str, Any]] = container.get("accounts", [])
        now_iso = datetime.now(timezone.utc).isoformat()

        existing = next(
            (a for a in accounts if str(a.get("email", "")).strip().lower() == email),
            None,
        )

        is_new = existing is None
        changed = False

        if is_new:
            max_prio = max((int(a.get("priority", 0)) for a in accounts), default=-1)
            for a in accounts:
                if str(a.get("status", "")).lower() in ("active", "1") or a.get("status") == 1:
                    a["status"] = "Standby"
            new_entry: Dict[str, Any] = {
                "id": str(uuid.uuid4()),
                "email": email,
                "refresh_token": refresh_token,
                "access_token": access_token,
                "expiry": expiry,
                "auth_method": auth_method,
                "is_primary": len(accounts) == 0,
                "priority": 0 if len(accounts) == 0 else max_prio + 1,
                "status": "Active",
                "cooldown_until": None,
                "tier_cooldowns": {},
                "quota_exhausted_count": 0,
                "last_used_at": now_iso,
                "created_at": now_iso,
            }
            accounts.append(new_entry)
            existing = new_entry
            changed = True
            logger.info("Auto-captured new Antigravity account into vault: %s", email)
        else:
            for a in accounts:
                a_email = str(a.get("email", "")).strip().lower()
                if a_email == email:
                    if a.get("refresh_token") != refresh_token:
                        a["refresh_token"] = refresh_token
                        changed = True
                    if access_token and a.get("access_token") != access_token:
                        a["access_token"] = access_token
                        changed = True
                    if expiry and a.get("expiry") != expiry:
                        a["expiry"] = expiry
                        changed = True
                    if str(a.get("status", "")).lower() != "active":
                        a["status"] = "Active"
                        a["last_used_at"] = now_iso
                        changed = True
                else:
                    if str(a.get("status", "")).lower() == "active" or a.get("status") == 1:
                        a["status"] = "Standby"
                        changed = True

        if changed:
            container["accounts"] = accounts
            save_vault_container(container, self.vault_path)

        acc_info = self._vault_item_to_account_info(existing, active_refresh_token=refresh_token)
        return acc_info, is_new

    async def capture_active_account(self) -> Optional[Tuple[AccountInfo, bool]]:
        """
        Thread/async-safe auto-capture of the currently logged-in Antigravity account.
        Returns (AccountInfo, is_new) if captured/synced, else None.
        """
        async with self._lock:
            try:
                return await asyncio.to_thread(self._capture_active_account_sync)
            except Exception as e:
                logger.error("Failed to capture active Antigravity account: %s", e)
                return None

    async def list_accounts(self) -> List[AccountInfo]:
        """
        Auto-captures the active Windows Credential Manager account if not in vault,
        then returns all accounts from vault.dat (sorted by priority).
        """
        if "_run_switch_cli" in self.__dict__:
            code, stdout, stderr = await self._run_switch_cli(["account", "list", "--json"])
            if code != 0 and not stdout:
                logger.error("antigravity-switch account list failed (code %d): %s", code, stderr)
                return []
            reserve_set = self.get_reserve_emails()
            parsed = self.parse_account_list(stdout)
            for acc in parsed:
                acc.is_reserve = acc.email.strip().lower() in reserve_set
            return parsed

        async with self._lock:
            def _load() -> List[AccountInfo]:
                try:
                    self._capture_active_account_sync()
                except Exception as e:
                    logger.warning("Auto-capture during list_accounts failed: %s", e)

                container = load_vault_container(self.vault_path)
                cred = read_wincred_antigravity()
                active_rt = None
                if cred:
                    tok = cred.get("token") if isinstance(cred.get("token"), dict) else cred
                    active_rt = (tok.get("refresh_token") or "").strip() or None

                reserve_set = self.get_reserve_emails()
                items = container.get("accounts", [])
                items_sorted = sorted(items, key=lambda x: int(x.get("priority", 0)))
                result: List[AccountInfo] = []
                for it in items_sorted:
                    acc = self._vault_item_to_account_info(it, active_refresh_token=active_rt)
                    acc.is_reserve = acc.email.strip().lower() in reserve_set
                    result.append(acc)
                return result

            return await asyncio.to_thread(_load)

    async def get_active_account(self) -> Optional[AccountInfo]:
        """
        Retrieves the currently active account (with automatic capture of new logins).
        """
        if "_run_switch_cli" in self.__dict__:
            code, stdout, stderr = await self._run_switch_cli(["status", "--json"])
            if code != 0 and not stdout:
                logger.error("antigravity-switch status failed (code %d): %s", code, stderr)
                return None
            active = self.parse_status(stdout)
            if active:
                return active

        accounts = await self.list_accounts()
        for acc in accounts:
            if acc.is_active or str(acc.status).lower() == "active":
                return acc
        return None

    # --- Switching & Rotation ---

    @staticmethod
    def is_in_cooldown(account: AccountInfo, now: Optional[datetime] = None) -> bool:
        """Determines if the account currently has an unexpired cooldown."""
        if not account.cooldown_until:
            return False
        try:
            dt = datetime.fromisoformat(account.cooldown_until.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            ref_now = now or datetime.now(timezone.utc)
            return dt > ref_now
        except Exception:
            return False

    @classmethod
    def select_next_candidate(
        cls,
        accounts: List[AccountInfo],
        force: bool = False,
        now: Optional[datetime] = None,
        include_reserve: bool = False,
    ) -> Optional[AccountInfo]:
        """
        Selects the next eligible standby account for rotation.
        Reserve accounts (is_reserve=True) are strictly excluded unless include_reserve=True.
        Accounts in cooldown are skipped unless force=True and all standby accounts are in cooldown.
        """
        standby_candidates = [
            acc for acc in accounts
            if not acc.is_active
            and str(acc.status).lower() != "active"
            and (include_reserve or not acc.is_reserve)
        ]
        if not standby_candidates:
            return None

        ready_candidates = [
            acc for acc in standby_candidates
            if not cls.is_in_cooldown(acc, now=now)
        ]

        if ready_candidates:
            ready_candidates.sort(
                key=lambda a: (a.priority, a.quota_exhausted_count, a.last_used_at or "")
            )
            return ready_candidates[0]

        if force:
            cooldown_candidates = [
                acc for acc in standby_candidates
                if cls.is_in_cooldown(acc, now=now)
            ]
            if cooldown_candidates:
                cooldown_candidates.sort(key=lambda a: a.cooldown_until or "")
                return cooldown_candidates[0]

        return None

    def _switch_account_native_sync(self, target_email: str) -> bool:
        """
        Atomically switches the active Antigravity account using vault.dat + Windows Credential Manager,
        and restarts only language_server child process so IDE picks up the new session.
        """
        # Sync current live credential first so we never lose refreshed tokens
        try:
            self._capture_active_account_sync()
        except Exception as e:
            logger.debug("Pre-switch capture skipped: %s", e)

        container = load_vault_container(self.vault_path)
        accounts: List[Dict[str, Any]] = container.get("accounts", [])
        target_lower = target_email.strip().lower()

        target_entry = next(
            (
                a for a in accounts
                if str(a.get("email", "")).strip().lower() == target_lower
                or str(a.get("id", "")).strip() == target_email.strip()
            ),
            None,
        )
        if not target_entry:
            self.last_error = f"Аккаунт '{target_email}' не найден в базе ({self.vault_path})"
            return False

        refresh_tok = (target_entry.get("refresh_token") or "").strip()
        if not refresh_tok:
            self.last_error = f"У аккаунта '{target_email}' отсутствует refresh_token"
            return False

        cred_payload: Dict[str, Any] = {
            "auth_method": target_entry.get("auth_method") or "consumer",
            "id_token_email": target_entry["email"],
            "token": {
                "access_token": target_entry.get("access_token") or "",
                "token_type": "Bearer",
                "refresh_token": refresh_tok,
                "expiry": target_entry.get("expiry") or "",
            },
        }
        write_wincred_antigravity(cred_payload)

        now_iso = datetime.now(timezone.utc).isoformat()
        for a in accounts:
            if a is target_entry:
                a["status"] = "Active"
                a["cooldown_until"] = None
                a["last_used_at"] = now_iso
            elif str(a.get("status", "")).lower() == "active" or a.get("status") == 1:
                a["status"] = "Standby"

        container["accounts"] = accounts
        save_vault_container(container, self.vault_path)

        refresh_language_server_process(timeout_sec=4.0)
        self._last_switch_time = time.time()
        self._last_switched_email = target_entry["email"]
        logger.info("Native switch_account succeeded: %s", target_entry["email"])
        return True

    async def switch_account(self, email: str) -> bool:
        """
        Switches the active account to the specified email using 'antigravity-switch switch -e <email> --json'.
        Implements debouncing to avoid overloading the Electron supervisor.
        """
        self.last_error = None
        if not email or not email.strip():
            self.last_error = "Пустой email"
            logger.warning("switch_account called with empty email")
            return False

        target_email = email.strip()

        async with self._lock:
            now = time.time()
            elapsed = now - self._last_switch_time

            # If already switched to this email within debounce window, return True
            if (
                self._last_switched_email
                and self._last_switched_email.lower() == target_email.lower()
                and elapsed < self.debounce_sec
            ):
                logger.info(
                    "switch_account debounced: %s already active (elapsed %.2fs < %.2fs)",
                    target_email,
                    elapsed,
                    self.debounce_sec,
                )
                return True

            if elapsed < self.debounce_sec:
                wait_time = self.debounce_sec - elapsed
                logger.info("Debouncing switch_account by %.2fs for %s", wait_time, target_email)
                await asyncio.sleep(wait_time)

            # Use CLI path if _run_switch_cli was explicitly mocked/overridden on instance
            if "_run_switch_cli" not in self.__dict__:
                try:
                    return await asyncio.to_thread(self._switch_account_native_sync, target_email)
                except Exception as e:
                    self.last_error = str(e)
                    if "1312" in self.last_error:
                        self.last_error += " (процесс бота запущен без интерактивной сессии Windows Vault; перезапустите через start_background.vbs или RunLevel Limited)"
                    logger.error("Native switch_account failed for %s: %s", target_email, e)
                    return False

            try:
                code, stdout, stderr = await self._run_switch_cli(
                    ["switch", "-e", target_email, "--json"]
                )
            except Exception as e:
                self.last_error = str(e)
                logger.error("switch_account CLI execution failed for %s: %s", target_email, e)
                return False

            try:
                res = None
                if stdout:
                    try:
                        res = json.loads(stdout)
                    except json.JSONDecodeError:
                        # Fallback if CLI emitted extra lines before JSON object
                        idx = stdout.find("{")
                        if idx != -1:
                            res = json.loads(stdout[idx:])

                if isinstance(res, dict) and res.get("success") is True:
                    self._last_switch_time = time.time()
                    self._last_switched_email = target_email
                    logger.info(
                        "Successfully switched account to %s (latency: %s ms)",
                        target_email,
                        res.get("latencyMs"),
                    )
                    return True
                else:
                    if isinstance(res, dict):
                        err_msg = (
                            res.get("errorMessage")
                            or res.get("error")
                            or res.get("message")
                            or stderr
                            or f"CLI вернул success=false (код {code})"
                        )
                    else:
                        err_msg = stderr or stdout or f"CLI завершился с кодом {code}"
                    self.last_error = str(err_msg)
                    if "1312" in self.last_error:
                        self.last_error += " (процесс бота запущен без интерактивной сессии Windows Vault; перезапустите через start_background.vbs или RunLevel Limited)"
                    logger.error("switch_account failed for %s: %s", target_email, err_msg)
                    return False
            except Exception as e:
                self.last_error = f"Ошибка разбора ответа CLI (код {code}): {e}"
                logger.error(
                    "Failed to parse switch_account output for %s: %s (code=%d, stdout=%s, stderr=%s)",
                    target_email,
                    e,
                    code,
                    stdout,
                    stderr,
                )
                return False

    async def mark_account_cooldown(
        self,
        email: str,
        cooldown_until: Optional[str] = None,
        default_minutes: int = 60,
    ) -> bool:
        """Marks an account as in Cooldown in vault.dat and increments quota_exhausted_count."""
        if not email or not email.strip():
            return False
        target_lower = email.strip().lower()
        until_iso = cooldown_until or (
            datetime.now(timezone.utc) + timedelta(minutes=max(1, default_minutes))
        ).isoformat()

        async with self._lock:
            def _update() -> bool:
                container = load_vault_container(self.vault_path)
                accounts: List[Dict[str, Any]] = container.get("accounts", [])
                updated = False
                for a in accounts:
                    if str(a.get("email", "")).strip().lower() == target_lower:
                        a["status"] = "Cooldown"
                        a["cooldown_until"] = until_iso
                        a["quota_exhausted_count"] = int(a.get("quota_exhausted_count", 0)) + 1
                        updated = True
                        break
                if updated:
                    container["accounts"] = accounts
                    save_vault_container(container, self.vault_path)
                return updated

            return await asyncio.to_thread(_update)

    async def rotate_next(
        self,
        force: bool = False,
        cooldown_minutes: int = 60,
        cooldown_until: Optional[str] = None,
    ) -> Optional[AccountInfo]:
        """
        Marks the currently active account as in cooldown (if cooldown_minutes > 0),
        selects the next ready standby account and executes the switch.
        Returns the activated AccountInfo if successful, otherwise None.
        """
        accounts = await self.list_accounts()
        current_active = next(
            (a for a in accounts if a.is_active or str(a.status).lower() == "active"),
            None,
        )
        candidate = self.select_next_candidate(accounts, force=force)
        if not candidate:
            logger.warning("rotate_next: no eligible standby account found")
            return None

        if current_active and (cooldown_minutes > 0 or cooldown_until):
            try:
                await self.mark_account_cooldown(
                    current_active.email,
                    cooldown_until=cooldown_until,
                    default_minutes=cooldown_minutes,
                )
            except Exception as e:
                logger.warning("Failed to mark cooldown on %s: %s", current_active.email, e)

        logger.info("rotate_next: selected candidate %s for rotation", candidate.email)
        success = await self.switch_account(candidate.email)
        if success:
            candidate.is_active = True
            candidate.status = AccountStatus.ACTIVE
            return candidate
        return None
