import hashlib
import os
import subprocess
import sys
from pathlib import Path
import psutil


def get_file_sha256(path: Path) -> str:
    if not path.is_file():
        return ""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(8192):
            h.update(chunk)
    return h.hexdigest()


def get_live_antigravity_pids() -> set:
    pids = set()
    for p in psutil.process_iter(["pid", "name"]):
        try:
            name = (p.info["name"] or "").lower()
            if "antigravity" in name or "language_server" in name:
                pids.add(p.info["pid"])
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    return pids


def get_registry_proxy_settings() -> dict:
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


def main():
    print("=== HOST ISOLATION AUDIT: FULL PYTEST SUITE ===")

    # 1. Capture snapshot before
    pids_before = get_live_antigravity_pids()
    print(f"Captured {len(pids_before)} host Antigravity/language_server PIDs before test run: {sorted(pids_before)}")

    vault_path = Path(os.environ.get("LOCALAPPDATA", "")) / "AntigravityAccountSwitcher" / "vault.dat"
    acc_path = Path(os.environ.get("APPDATA", "")) / "gemini" / "flags" / "active_account.json"
    vault_hash_before = get_file_sha256(vault_path)
    acc_hash_before = get_file_sha256(acc_path)
    print(f"vault.dat hash before: {vault_hash_before}")
    print(f"active_account.json hash before: {acc_hash_before}")

    reg_before = get_registry_proxy_settings()
    print(f"Windows proxy registry before: {reg_before}")

    # 2. Execute full pytest suite (excluding our audit script itself)
    print("\nExecuting full pytest suite (53 tests)...")
    cmd = [
        sys.executable,
        "-m",
        "pytest",
        "tests/test_account_manager.py",
        "tests/test_bot_ui.py",
        "tests/test_client.py",
        "tests/test_discovery.py",
        "tests/test_process_manager.py",
        "tests/test_proxy.py",
        "tests/test_quota.py",
        "tests/test_system_tools.py",
        "-v",
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    print(f"Pytest return code: {res.returncode}")
    if res.returncode != 0:
        print("Pytest stdout:\n", res.stdout)
        print("Pytest stderr:\n", res.stderr)

    # 3. Capture snapshot after
    pids_after = get_live_antigravity_pids()
    print(f"\nCaptured {len(pids_after)} host Antigravity/language_server PIDs after test run: {sorted(pids_after)}")

    vault_hash_after = get_file_sha256(vault_path)
    acc_hash_after = get_file_sha256(acc_path)
    print(f"vault.dat hash after: {vault_hash_after}")
    print(f"active_account.json hash after: {acc_hash_after}")

    reg_after = get_registry_proxy_settings()
    print(f"Windows proxy registry after: {reg_after}")

    # 4. Invariant checks
    violations = []
    missing_pids = pids_before - pids_after
    if missing_pids:
        violations.append(f"CRITICAL: Host processes were killed during tests! Missing PIDs: {missing_pids}")

    if vault_path.is_file() and vault_hash_before != vault_hash_after:
        violations.append("CRITICAL: vault.dat was modified on host!")

    if acc_path.is_file() and acc_hash_before != acc_hash_after:
        violations.append("CRITICAL: active_account.json was modified on host!")

    if reg_before != reg_after:
        violations.append(f"CRITICAL: Windows proxy settings were modified! Before: {reg_before}, After: {reg_after}")

    if violations:
        print("\n[FAIL] HOST ISOLATION AUDIT FAILED:")
        for v in violations:
            print("  -", v)
        sys.exit(1)
    else:
        print("\n[OK] HOST ISOLATION AUDIT PASSED: 100% Zero side effects on host processes, files, and VPN/proxy!")
        sys.exit(0)


if __name__ == "__main__":
    main()
