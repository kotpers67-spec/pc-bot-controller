import asyncio
import json
import logging
import os
import shutil
import time
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union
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
        Path("F:/Projects/antigravity-account-switcher/publish/antigravity-switch.exe"),
        Path("F:/Projects/antigravity-account-switcher/publish/cli/antigravity-switch.exe"),
        Path("F:/Projects/antigravity-account-switcher/publish/win-x64/antigravity-switch.exe"),
    ])

    for cand in candidates:
        if cand.is_file():
            return cand

    which_path = shutil.which("antigravity-switch") or shutil.which("antigravity-switch.exe")
    if which_path:
        return Path(which_path)

    return None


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
    ):
        self.switch_bin: Optional[Path] = find_antigravity_switch_bin(switch_bin)
        self.state_file: Path = Path(state_file) if state_file else self.DEFAULT_STATE_FILE
        self.debounce_sec: float = debounce_sec
        self._last_switch_time: float = 0.0
        self._last_switched_email: Optional[str] = None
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

    async def list_accounts(self) -> List[AccountInfo]:
        """
        Retrieves all registered Antigravity accounts via 'antigravity-switch account list --json'.
        """
        code, stdout, stderr = await self._run_switch_cli(["account", "list", "--json"])
        if code != 0 and not stdout:
            logger.error("antigravity-switch account list failed (code %d): %s", code, stderr)
            return []
        return self.parse_account_list(stdout)

    async def get_active_account(self) -> Optional[AccountInfo]:
        """
        Retrieves the currently active account via 'antigravity-switch status --json'.
        """
        code, stdout, stderr = await self._run_switch_cli(["status", "--json"])
        if code != 0 and not stdout:
            logger.error("antigravity-switch status failed (code %d): %s", code, stderr)
            return None
        active = self.parse_status(stdout)
        if active:
            return active

        # Fallback: inspect list_accounts for an active flag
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
    ) -> Optional[AccountInfo]:
        """
        Selects the next eligible standby account for rotation.
        Accounts in cooldown are skipped unless force=True and all standby accounts are in cooldown.
        Priority ordering:
        1. priority ascending (0 = highest)
        2. quota_exhausted_count ascending
        3. last_used_at ascending
        """
        standby_candidates = [
            acc for acc in accounts
            if not acc.is_active and str(acc.status).lower() != "active"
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

    async def switch_account(self, email: str) -> bool:
        """
        Switches the active account to the specified email using 'antigravity-switch switch -e <email> --json'.
        Implements debouncing to avoid overloading the Electron supervisor.
        """
        if not email or not email.strip():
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

            code, stdout, stderr = await self._run_switch_cli(
                ["switch", "-e", target_email, "--json"]
            )

            try:
                res = json.loads(stdout)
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
                    err_msg = res.get("errorMessage") if isinstance(res, dict) else stderr
                    logger.error("switch_account failed for %s: %s", target_email, err_msg)
                    return False
            except Exception as e:
                logger.error(
                    "Failed to parse switch_account output for %s: %s (code=%d, stdout=%s, stderr=%s)",
                    target_email,
                    e,
                    code,
                    stdout,
                    stderr,
                )
                return False

    async def rotate_next(self, force: bool = False) -> Optional[AccountInfo]:
        """
        Selects the next ready standby account and executes the switch.
        Returns the activated AccountInfo if successful, otherwise None.
        """
        accounts = await self.list_accounts()
        candidate = self.select_next_candidate(accounts, force=force)
        if not candidate:
            logger.warning("rotate_next: no eligible standby account found")
            return None

        logger.info("rotate_next: selected candidate %s for rotation", candidate.email)
        success = await self.switch_account(candidate.email)
        if success:
            candidate.is_active = True
            candidate.status = AccountStatus.ACTIVE
            return candidate
        return None
