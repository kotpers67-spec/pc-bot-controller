import asyncio
import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
import pytest

from src.core.account_manager import (
    AccountInfo,
    AccountManager,
    AccountStatus,
    find_antigravity_switch_bin,
)


SAMPLE_ACCOUNT_LIST_JSON = json.dumps([
    {
        "id": "07ea3cdf-c780-4daf-a4a2-8afda64280d5",
        "email": "vaibkot30@gmail.com",
        "isPrimary": True,
        "isActive": True,
        "tokenExpiry": "2026-09-11T19:41:54.3474624+00:00",
        "status": "Active",
        "priority": 0,
        "cooldownUntil": None,
        "quotaExhaustedCount": 43,
        "lastUsedAt": "2026-11-08T17:09:38.2583679+00:00",
        "createdAt": "2026-09-11T18:42:28.6316893+00:00"
    },
    {
        "id": "f1c0f2d5-6c59-4592-9760-a29a938da454",
        "email": "kotproul@gmail.com",
        "isPrimary": False,
        "isActive": False,
        "tokenExpiry": "2026-09-12T19:42:02.9299716+00:00",
        "status": "Standby",
        "priority": 0,
        "cooldownUntil": "2026-11-08T15:51:49.5723398+00:00",
        "quotaExhaustedCount": 49,
        "lastUsedAt": "2026-11-08T15:00:01.1458516+00:00",
        "createdAt": "2026-09-11T19:49:00.621132+00:00"
    },
    {
        "id": "ee48e8f2-d870-41ca-8823-410826d5a319",
        "email": "santiyastudio@gmail.com",
        "isPrimary": False,
        "isActive": False,
        "tokenExpiry": "2026-09-11T21:13:53.5461309+00:00",
        "status": "Standby",
        "priority": 1,
        "cooldownUntil": "2026-11-08T16:59:09.2414723+00:00",
        "quotaExhaustedCount": 42,
        "lastUsedAt": "2026-11-08T17:03:15.3356377+00:00",
        "createdAt": "2026-09-11T18:04:54.5770603+00:00"
    }
])

SAMPLE_STATUS_JSON = json.dumps({
    "activeAccount": {
        "email": "vaibkot30@gmail.com",
        "isPrimary": True,
        "status": "Active",
        "tokenExpiry": "2026-09-11T19:41:54.3474624+00:00"
    },
    "credentialTarget": "gemini:antigravity",
    "credentialPresent": True,
    "totalAccounts": 3,
    "availableAccounts": 3,
    "coolingDownAccounts": 0,
    "invalidAccounts": 0
})


def test_account_info_and_status_models():
    assert AccountStatus.ACTIVE == "Active"
    assert AccountStatus.STANDBY == "Standby"
    assert AccountStatus.COOLDOWN == "Cooldown"

    acc = AccountInfo(email="test@example.com")
    assert acc.email == "test@example.com"
    assert acc.is_active is False
    assert acc.is_primary is False
    assert acc.status == AccountStatus.STANDBY

    from_dict = AccountInfo.from_cli_dict({
        "email": "user@gmail.com",
        "isActive": True,
        "isPrimary": True,
        "status": "active",
        "priority": 2,
        "quotaExhaustedCount": 5
    })
    assert from_dict.email == "user@gmail.com"
    assert from_dict.is_active is True
    assert from_dict.is_primary is True
    assert from_dict.status == AccountStatus.ACTIVE
    assert from_dict.priority == 2
    assert from_dict.quota_exhausted_count == 5


def test_parse_account_list_json():
    accounts = AccountManager.parse_account_list(SAMPLE_ACCOUNT_LIST_JSON)
    assert len(accounts) == 3

    vaib = accounts[0]
    assert vaib.email == "vaibkot30@gmail.com"
    assert vaib.is_active is True
    assert vaib.is_primary is True
    assert vaib.status == AccountStatus.ACTIVE
    assert vaib.cooldown_until is None

    kotproul = accounts[1]
    assert kotproul.email == "kotproul@gmail.com"
    assert kotproul.is_active is False
    assert kotproul.status == AccountStatus.STANDBY
    assert kotproul.cooldown_until == "2026-11-08T15:51:49.5723398+00:00"

    santiya = accounts[2]
    assert santiya.email == "santiyastudio@gmail.com"
    assert santiya.priority == 1
    assert santiya.status == AccountStatus.STANDBY

    # Edge cases
    assert AccountManager.parse_account_list("") == []
    assert AccountManager.parse_account_list("[]") == []
    assert AccountManager.parse_account_list('{"accounts": []}') == []


def test_parse_status_json():
    active = AccountManager.parse_status(SAMPLE_STATUS_JSON)
    assert active is not None
    assert active.email == "vaibkot30@gmail.com"
    assert active.is_active is True
    assert active.is_primary is True

    # Empty status or no activeAccount
    assert AccountManager.parse_status("") is None
    assert AccountManager.parse_status('{"activeAccount": null}') is None


def test_state_persistence_tmp_path(tmp_path: Path):
    state_file = tmp_path / "test_bot_state.json"
    manager = AccountManager(state_file=state_file)

    # Initial state defaults to True
    assert manager.is_auto_rotation_enabled() is True

    # Toggle to False
    res = manager.set_auto_rotation(False)
    assert res is False
    assert manager.is_auto_rotation_enabled() is False
    assert state_file.exists()

    # Verify JSON content on disk
    with open(state_file, "r", encoding="utf-8") as f:
        disk_state = json.load(f)
    assert disk_state.get("auto_rotation_enabled") is False
    assert "updated_at" in disk_state

    # Fresh manager reading existing file
    manager2 = AccountManager(state_file=state_file)
    assert manager2.is_auto_rotation_enabled() is False

    # Toggle back to True
    res2 = manager2.set_auto_rotation(True)
    assert res2 is True
    assert manager2.is_auto_rotation_enabled() is True
    assert manager.is_auto_rotation_enabled() is True


def test_select_next_candidate_rotation_logic():
    fixed_now = datetime(2026, 11, 8, 17, 0, 0, tzinfo=timezone.utc)

    # Scenario 1: Pick standby with lower priority / exhausted count
    acc_active = AccountInfo(email="active@gmail.com", is_active=True, status=AccountStatus.ACTIVE)
    acc_standby_high = AccountInfo(
        email="high@gmail.com", is_active=False, status=AccountStatus.STANDBY, priority=0, quota_exhausted_count=10
    )
    acc_standby_low = AccountInfo(
        email="low@gmail.com", is_active=False, status=AccountStatus.STANDBY, priority=0, quota_exhausted_count=2
    )
    acc_standby_p1 = AccountInfo(
        email="p1@gmail.com", is_active=False, status=AccountStatus.STANDBY, priority=1, quota_exhausted_count=0
    )

    candidate = AccountManager.select_next_candidate(
        [acc_active, acc_standby_high, acc_standby_low, acc_standby_p1],
        now=fixed_now
    )
    assert candidate is not None
    assert candidate.email == "low@gmail.com"

    # Scenario 2: Skip accounts in active cooldown
    cooldown_future = (fixed_now + timedelta(hours=1)).isoformat()
    cooldown_past = (fixed_now - timedelta(minutes=10)).isoformat()

    acc_in_cooldown = AccountInfo(
        email="cooling@gmail.com",
        is_active=False,
        status=AccountStatus.STANDBY,
        priority=0,
        quota_exhausted_count=0,
        cooldown_until=cooldown_future
    )
    acc_cooldown_expired = AccountInfo(
        email="ready@gmail.com",
        is_active=False,
        status=AccountStatus.STANDBY,
        priority=0,
        quota_exhausted_count=5,
        cooldown_until=cooldown_past
    )

    candidate2 = AccountManager.select_next_candidate(
        [acc_active, acc_in_cooldown, acc_cooldown_expired],
        now=fixed_now
    )
    assert candidate2 is not None
    assert candidate2.email == "ready@gmail.com"

    # Scenario 3: All standby accounts in cooldown
    candidate_none = AccountManager.select_next_candidate(
        [acc_active, acc_in_cooldown],
        force=False,
        now=fixed_now
    )
    assert candidate_none is None

    # Scenario 4: Force selection among cooldown accounts picks earliest expiry
    acc_cooldown_soon = AccountInfo(
        email="soon@gmail.com",
        is_active=False,
        status=AccountStatus.STANDBY,
        cooldown_until=(fixed_now + timedelta(minutes=15)).isoformat()
    )
    acc_cooldown_late = AccountInfo(
        email="late@gmail.com",
        is_active=False,
        status=AccountStatus.STANDBY,
        cooldown_until=(fixed_now + timedelta(hours=2)).isoformat()
    )
    candidate_forced = AccountManager.select_next_candidate(
        [acc_active, acc_cooldown_late, acc_cooldown_soon],
        force=True,
        now=fixed_now
    )
    assert candidate_forced is not None
    assert candidate_forced.email == "soon@gmail.com"


@pytest.mark.asyncio
async def test_debouncing_behavior():
    manager = AccountManager(debounce_sec=0.2)
    manager._last_switched_email = "test@gmail.com"
    manager._last_switch_time = time.time()

    # Re-switching to same email within debounce window returns True immediately
    start = time.time()
    res = await manager.switch_account("test@gmail.com")
    elapsed = time.time() - start
    assert res is True
    assert elapsed < 0.1, "Debounced duplicate switch should return almost immediately"


def test_binary_locator():
    bin_path = find_antigravity_switch_bin()
    assert bin_path is not None
    assert bin_path.is_file()
    assert bin_path.name.lower().startswith("antigravity-switch")


@pytest.mark.asyncio
async def test_live_account_manager_integration():
    """Zero-Mocks: tests real antigravity-switch execution and output parsing."""
    manager = AccountManager()
    assert manager.switch_bin is not None
    assert manager.switch_bin.is_file()

    accounts = await manager.list_accounts()
    assert isinstance(accounts, list)
    assert len(accounts) >= 1, "Expected at least 1 account in live vault"

    active = await manager.get_active_account()
    assert active is not None
    assert active.is_active is True
    assert active.email in [a.email for a in accounts]
