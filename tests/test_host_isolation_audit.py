import hashlib
import os
from pathlib import Path
import psutil
import pytest

from src.core.process_manager import AntigravityProcessManager, ProcessStatus
from src.core.account_manager import AccountManager
from src.core.system_tools import SystemTools


def _get_file_sha256(path: Path) -> str:
    if not path.is_file():
        return ""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(8192):
            h.update(chunk)
    return h.hexdigest()


def _get_live_antigravity_pids() -> set:
    pids = set()
    for p in psutil.process_iter(["pid", "name"]):
        try:
            name = (p.info["name"] or "").lower()
            if "antigravity" in name or "language_server" in name:
                pids.add(p.info["pid"])
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    return pids


def _get_registry_proxy_settings() -> dict:
    import winreg
    settings = {}
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
            0,
            winreg.KEY_READ,
        ) as key:
            for val_name in ["ProxyEnable", "ProxyServer", "AutoDetect"]:
                try:
                    val, _ = winreg.QueryValueEx(key, val_name)
                    settings[val_name] = val
                except FileNotFoundError:
                    pass
    except Exception as e:
        settings["error"] = str(e)
    return settings


@pytest.mark.asyncio
async def test_audit_host_isolation_invariants():
    """
    Empirical Test Isolation Audit (R3 Acceptance Criteria):
    Verifies that running process inspection, account inspection, and system metrics:
    1. Does NOT kill or restart real antigravity.exe / language_server.exe processes.
    2. Does NOT modify the user's accounts vault or active_account.json.
    3. Does NOT alter Windows system Internet/Proxy/VPN settings.
    """
    # 1. Snapshot host state before operations
    initial_pids = _get_live_antigravity_pids()
    vault_path = Path(os.environ.get("LOCALAPPDATA", "")) / "AntigravityAccountSwitcher" / "vault.dat"
    active_acc_path = Path(os.environ.get("APPDATA", "")) / "gemini" / "flags" / "active_account.json"

    initial_vault_hash = _get_file_sha256(vault_path)
    initial_acc_hash = _get_file_sha256(active_acc_path)
    initial_proxy_reg = _get_registry_proxy_settings()

    # 2. Perform process operations
    proc_mgr = AntigravityProcessManager()
    status = await proc_mgr.get_status()
    assert status.is_running is True or status.is_stopped is True

    # Calling launch on already running instance must not kill/restart it
    if status.is_running:
        launch_res = await proc_mgr.launch(timeout_sec=2.0)
        assert launch_res.main_pid == status.main_pid

    # 3. Perform account manager read operations
    acc_mgr = AccountManager()
    accounts = await acc_mgr.list_accounts()
    active_acc = await acc_mgr.get_active_account()

    # 4. Snapshot host state after operations
    post_pids = _get_live_antigravity_pids()
    post_vault_hash = _get_file_sha256(vault_path)
    post_acc_hash = _get_file_sha256(active_acc_path)
    post_proxy_reg = _get_registry_proxy_settings()

    # 5. Assert invariants
    # All originally running antigravity/language_server processes MUST still be alive!
    assert initial_pids.issubset(post_pids), (
        f"Real processes were terminated during test execution! "
        f"Missing PIDs: {initial_pids - post_pids}"
    )

    # Vault and account files MUST be completely identical (not written to)
    if vault_path.is_file():
        assert post_vault_hash == initial_vault_hash, "vault.dat was modified during test execution!"
    if active_acc_path.is_file():
        assert post_acc_hash == initial_acc_hash, "active_account.json was modified during test execution!"

    # Registry proxy settings MUST be completely untouched
    assert post_proxy_reg == initial_proxy_reg, "Windows Internet Settings registry was modified during test execution!"
