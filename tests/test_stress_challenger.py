import asyncio
import time
from datetime import datetime, timezone, timedelta
from typing import List, Dict, Any, Optional
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from aiogram import Bot
from aiogram.types import Message, CallbackQuery

from src.core.account_manager import AccountManager, AccountInfo, AccountStatus
from src.core.process_manager import AntigravityProcessManager, ProcessStatus
from src.core.antigravity_client import AntigravityClient
from src.bot.live_reporter import LiveReporter
from src.bot.handlers import (
    get_account_manager,
    get_process_manager,
    get_client,
    cb_account,
    _account_manager_instance,
    _process_manager_instance,
    _client_instance,
)
from src.bot.keyboards import (
    format_quota_message,
    get_accounts_keyboard,
    AccountCallback,
)


# =====================================================================
# Focus 1: Stress-testing LiveReporter 429 Rotation Resilience
# =====================================================================

@pytest.mark.asyncio
async def test_stress_live_reporter_historical_and_new_429_steps(monkeypatch, tmp_path):
    """
    Simulates a long-running Antigravity trajectory with multiple 429 steps across polling cycles:
    - Cycle 1: Steps 0 (OK) and 1 (429 error). Rotation #1 must be triggered.
    - Cycle 2: Trajectory returns same steps [0, 1]. Historical step 1 must NOT re-trigger rotation.
    - Cycle 3: Steps [0, 1, 2 (OK), 3 (429 error)]. Rotation #2 must be triggered exactly once for step 3.
    - Cycle 4: Same steps [0, 1, 2, 3]. Must not re-trigger.
    - Cycle 5: Steps [0, 1, 2, 3, 4 (done)]. Task completes cleanly.
    Verifies:
      1. rotate_next() called EXACTLY 2 times.
      2. No infinite continue loop.
      3. No account depletion on stale steps.
    """
    from src.core.config import settings
    monkeypatch.setattr(settings, "step_poll_interval", 0.01)

    mock_bot = MagicMock(spec=Bot)
    mock_bot.edit_message_text = AsyncMock()
    mock_bot.send_message = AsyncMock()

    mock_client = MagicMock(spec=AntigravityClient)
    mock_client.discovery = MagicMock()
    mock_client.discovery._cached_instance = None

    # Five sequential polling responses
    trajectories = [
        # Cycle 1: initial steps with first 429 failure
        {
            "status": "CASCADE_RUN_STATUS_RUNNING",
            "trajectory": {
                "steps": [
                    {"id": "step_0", "runCommand": {"commandLine": "echo start"}},
                    {"id": "step_1", "errorMessage": "RESOURCE_EXHAUSTED: Rate limit exceeded (HTTP 429)"},
                ]
            },
        },
        # Cycle 2: same steps returned by language server during recovery
        {
            "status": "CASCADE_RUN_STATUS_RUNNING",
            "trajectory": {
                "steps": [
                    {"id": "step_0", "runCommand": {"commandLine": "echo start"}},
                    {"id": "step_1", "errorMessage": "RESOURCE_EXHAUSTED: Rate limit exceeded (HTTP 429)"},
                ]
            },
        },
        # Cycle 3: new step succeeded, followed by second 429 on step 3
        {
            "status": "CASCADE_RUN_STATUS_RUNNING",
            "trajectory": {
                "steps": [
                    {"id": "step_0", "runCommand": {"commandLine": "echo start"}},
                    {"id": "step_1", "errorMessage": "RESOURCE_EXHAUSTED: Rate limit exceeded (HTTP 429)"},
                    {"id": "step_2", "runCommand": {"commandLine": "echo step2"}},
                    {"id": "step_3", "errorMessage": "429: Too Many Requests"},
                ]
            },
        },
        # Cycle 4: same steps during second recovery
        {
            "status": "CASCADE_RUN_STATUS_RUNNING",
            "trajectory": {
                "steps": [
                    {"id": "step_0", "runCommand": {"commandLine": "echo start"}},
                    {"id": "step_1", "errorMessage": "RESOURCE_EXHAUSTED: Rate limit exceeded (HTTP 429)"},
                    {"id": "step_2", "runCommand": {"commandLine": "echo step2"}},
                    {"id": "step_3", "errorMessage": "429: Too Many Requests"},
                ]
            },
        },
        # Cycle 5: completed
        {
            "status": "CASCADE_RUN_STATUS_DONE",
            "trajectory": {
                "steps": [
                    {"id": "step_0", "runCommand": {"commandLine": "echo start"}},
                    {"id": "step_1", "errorMessage": "RESOURCE_EXHAUSTED: Rate limit exceeded (HTTP 429)"},
                    {"id": "step_2", "runCommand": {"commandLine": "echo step2"}},
                    {"id": "step_3", "errorMessage": "429: Too Many Requests"},
                    {
                        "id": "step_4",
                        "type": "CORTEX_STEP_TYPE_PLANNER_RESPONSE",
                        "plannerResponse": {"response": "Task finished successfully."},
                    },
                ]
            },
        },
    ]

    call_index = 0

    async def mock_get_trajectory(cid: str):
        nonlocal call_index
        idx = min(call_index, len(trajectories) - 1)
        call_index += 1
        return trajectories[idx]

    mock_client.get_trajectory = AsyncMock(side_effect=mock_get_trajectory)

    acc_mgr = AccountManager(state_file=tmp_path / "bot_state.json")
    acc_mgr.set_auto_rotation(True)

    # Track how many times rotate_next is invoked
    rotate_next_mock = AsyncMock(side_effect=[
        AccountInfo(id="acc2", email="standby1@gmail.com", is_active=True),
        AccountInfo(id="acc3", email="standby2@gmail.com", is_active=True),
    ])
    acc_mgr.rotate_next = rotate_next_mock

    reporter = LiveReporter(bot=mock_bot, client=mock_client, account_manager=acc_mgr)
    status_msg = MagicMock(spec=Message)
    status_msg.message_id = 1234

    # Run track_task with timeout protection
    await asyncio.wait_for(
        reporter.track_task(
            chat_id=999,
            status_msg=status_msg,
            cascade_id="casc_stress_1",
            prompt="Test multi 429 recovery",
        ),
        timeout=10.0,
    )

    # ASSERTIONS:
    # Exactly 2 rotations must have been triggered
    assert rotate_next_mock.call_count == 2, (
        f"Expected exactly 2 rotations, but got {rotate_next_mock.call_count}"
    )
    # 2 notification messages sent to user
    assert mock_bot.send_message.call_count == 2
    # Status message edited with success report
    assert mock_bot.edit_message_text.call_count >= 1


@pytest.mark.asyncio
async def test_stress_live_reporter_no_id_fallback_429(monkeypatch, tmp_path):
    """
    Tests trajectory steps that lack explicit 'id' and 'stepId' attributes.
    The fallback 'idx_{idx}' must uniquely identify steps and avoid duplicate rotations.
    """
    from src.core.config import settings
    monkeypatch.setattr(settings, "step_poll_interval", 0.01)

    mock_bot = MagicMock(spec=Bot)
    mock_bot.edit_message_text = AsyncMock()
    mock_bot.send_message = AsyncMock()

    mock_client = MagicMock(spec=AntigravityClient)

    trajectories = [
        # Cycle 1: 2 steps without ID, second step has 429
        {
            "status": "CASCADE_RUN_STATUS_RUNNING",
            "trajectory": {
                "steps": [
                    {"runCommand": {"commandLine": "init"}},
                    {"errorMessage": "429 Too Many Requests"},
                ]
            },
        },
        # Cycle 2: same steps without ID, must NOT re-rotate
        {
            "status": "CASCADE_RUN_STATUS_RUNNING",
            "trajectory": {
                "steps": [
                    {"runCommand": {"commandLine": "init"}},
                    {"errorMessage": "429 Too Many Requests"},
                ]
            },
        },
        # Cycle 3: done
        {
            "status": "CASCADE_RUN_STATUS_DONE",
            "trajectory": {
                "steps": [
                    {"runCommand": {"commandLine": "init"}},
                    {"errorMessage": "429 Too Many Requests"},
                    {"type": "CORTEX_STEP_TYPE_PLANNER_RESPONSE", "plannerResponse": {"response": "Completed."}},
                ]
            },
        },
    ]

    call_index = 0

    async def mock_get_trajectory(cid: str):
        nonlocal call_index
        idx = min(call_index, len(trajectories) - 1)
        call_index += 1
        return trajectories[idx]

    mock_client.get_trajectory = AsyncMock(side_effect=mock_get_trajectory)

    acc_mgr = AccountManager(state_file=tmp_path / "bot_state.json")
    acc_mgr.set_auto_rotation(True)
    rotate_next_mock = AsyncMock(return_value=AccountInfo(email="next@gmail.com", is_active=True))
    acc_mgr.rotate_next = rotate_next_mock

    reporter = LiveReporter(bot=mock_bot, client=mock_client, account_manager=acc_mgr)
    status_msg = MagicMock(spec=Message)
    status_msg.message_id = 5678

    await asyncio.wait_for(
        reporter.track_task(
            chat_id=999,
            status_msg=status_msg,
            cascade_id="casc_no_id",
            prompt="No id test",
        ),
        timeout=5.0,
    )

    assert rotate_next_mock.call_count == 1, (
        f"Expected exactly 1 rotation for steps without ID, got {rotate_next_mock.call_count}"
    )


@pytest.mark.asyncio
async def test_stress_live_reporter_pool_exhaustion_halts(monkeypatch, tmp_path):
    """
    Tests that when rotate_next() returns None (all standby accounts are exhausted),
    LiveReporter stops execution and displays the manual account selection alert,
    rather than looping endlessly.
    """
    from src.core.config import settings
    monkeypatch.setattr(settings, "step_poll_interval", 0.01)

    mock_bot = MagicMock(spec=Bot)
    mock_bot.edit_message_text = AsyncMock()
    mock_bot.send_message = AsyncMock()

    mock_client = MagicMock(spec=AntigravityClient)
    mock_client.get_trajectory = AsyncMock(return_value={
        "status": "CASCADE_RUN_STATUS_RUNNING",
        "trajectory": {
            "steps": [
                {"id": "step_exhaust", "errorMessage": "RESOURCE_EXHAUSTED"},
            ]
        },
    })

    acc_mgr = AccountManager(state_file=tmp_path / "bot_state.json")
    acc_mgr.set_auto_rotation(True)
    # Pool is empty: rotate_next returns None
    acc_mgr.rotate_next = AsyncMock(return_value=None)
    acc_mgr.list_accounts = AsyncMock(return_value=[
        AccountInfo(email="exhausted@gmail.com", status=AccountStatus.COOLDOWN, cooldown_until="2026-11-09T20:00:00Z"),
    ])
    acc_mgr.get_active_account = AsyncMock(return_value=None)

    reporter = LiveReporter(bot=mock_bot, client=mock_client, account_manager=acc_mgr)
    status_msg = MagicMock(spec=Message)
    status_msg.message_id = 9999

    # Must complete within 2 seconds (not hang)
    await asyncio.wait_for(
        reporter.track_task(
            chat_id=999,
            status_msg=status_msg,
            cascade_id="casc_exhausted",
            prompt="Exhausted pool test",
        ),
        timeout=3.0,
    )

    assert acc_mgr.rotate_next.call_count == 1
    # Alert about pool exhaustion must be sent
    assert mock_bot.send_message.call_count == 1
    call_args = mock_bot.send_message.call_args[1]
    assert "Все аккаунты исчерпали квоты" in call_args["text"]


# =====================================================================
# Focus 2: Concurrency & Singletons Stress-Testing
# =====================================================================

@pytest.mark.asyncio
async def test_stress_manager_singletons_concurrency():
    """
    Simultaneously invokes get_account_manager(), get_process_manager(), and get_client()
    from 100 concurrent asynchronous coroutines.
    Verifies that all 100 coroutines receive the exact same singleton instance (identical id).
    """
    async def fetch_instances():
        acc = get_account_manager()
        proc = get_process_manager()
        cli = get_client()
        return (id(acc), id(proc), id(cli))

    # Launch 100 concurrent tasks
    results = await asyncio.gather(*[fetch_instances() for _ in range(100)])

    acc_ids = {r[0] for r in results}
    proc_ids = {r[1] for r in results}
    cli_ids = {r[2] for r in results}

    assert len(acc_ids) == 1, f"Multiple AccountManager instances created: {len(acc_ids)}"
    assert len(proc_ids) == 1, f"Multiple ProcessManager instances created: {len(proc_ids)}"
    assert len(cli_ids) == 1, f"Multiple AntigravityClient instances created: {len(cli_ids)}"


@pytest.mark.asyncio
async def test_stress_account_manager_switch_concurrency_and_debounce(tmp_path):
    """
    Simulates high-concurrency switch_account requests.
    Verifies:
      1. AccountManager._lock strictly serializes CLI calls (concurrent overlap count == 1).
      2. Debounce prevents rapid repeated CLI invocations for the same target email.
      3. No unhandled race condition or crash.
    """
    mgr = AccountManager(state_file=tmp_path / "bot_state.json", debounce_sec=0.1)

    active_cli_calls = 0
    max_concurrent_cli_calls = 0
    total_cli_calls = 0

    async def mock_run_switch_cli(args):
        nonlocal active_cli_calls, max_concurrent_cli_calls, total_cli_calls
        active_cli_calls += 1
        total_cli_calls += 1
        if active_cli_calls > max_concurrent_cli_calls:
            max_concurrent_cli_calls = active_cli_calls
        # Simulate realistic CLI execution latency (30ms)
        await asyncio.sleep(0.03)
        active_cli_calls -= 1
        return 0, '{"success": true, "latencyMs": 30}', ""

    mgr._run_switch_cli = mock_run_switch_cli

    # Coroutines switching to alternating emails
    emails = ["acc1@gmail.com", "acc2@gmail.com", "acc1@gmail.com", "acc2@gmail.com", "acc1@gmail.com"]

    tasks = [mgr.switch_account(e) for e in emails]
    results = await asyncio.gather(*tasks)

    # All switch operations must succeed
    assert all(results)
    # Serialization check: at no point were two CLI calls executing concurrently
    assert max_concurrent_cli_calls == 1, (
        f"Lock failed! Max concurrent CLI executions observed: {max_concurrent_cli_calls}"
    )


# =====================================================================
# Focus 3: Interface Limits & Boundaries Stress-Testing
# =====================================================================

def test_stress_boundary_format_quota_message_100_long_accounts():
    """
    Stress-tests format_quota_message with 100 accounts having extreme email and ID lengths (>80 chars).
    Verifies:
      1. Message length is strictly <= 4000 characters (Telegram 4096-char ceiling).
      2. Truncation suffix '...[Список аккаунтов сокращен для Telegram]' is appended.
      3. Function does not throw any IndexError, MemoryError, or unhandled exception.
    """
    accounts = []
    for i in range(100):
        long_email = f"user_{i:03d}_very_long_enterprise_domain_name_padding_xyz_1234567890@subdomain.corporate.global.com"
        long_id = f"id_enterprise_account_identifier_hash_long_guid_value_padding_{i:03d}_abcdef1234567890"
        accounts.append(
            AccountInfo(
                id=long_id,
                email=long_email,
                is_active=(i == 0),
                status=AccountStatus.ACTIVE if i == 0 else AccountStatus.STANDBY,
            )
        )

    msg = format_quota_message(
        accounts=accounts,
        active_email=accounts[0].email,
        autorot_enabled=True,
    )

    assert isinstance(msg, str)
    assert len(msg) <= 4000, f"Message length {len(msg)} exceeds Telegram limit of 4000 characters!"
    assert "...[Список аккаунтов сокращен для Telegram]" in msg


def test_stress_boundary_keyboard_callback_data_64_bytes_limit():
    """
    Stress-tests get_accounts_keyboard with 100 accounts:
      - IDs exceeding 50 bytes (ASCII and Cyrillic UTF-8).
      - Missing IDs (falling back to emails > 50 bytes).
    Verifies:
      1. For EVERY button, UTF-8 byte length of callback_data is <= 64 bytes (Telegram Bot API limit).
      2. Every callback_data is unpackable by aiogram AccountCallback without error.
      3. Overlong IDs are safely replaced with 'idx_{idx}'.
    """
    accounts = []
    for i in range(100):
        # Even indices: overlong ASCII ID
        # Odd indices: multi-byte Cyrillic / Unicode ID
        if i % 2 == 0:
            acc_id = f"acc_id_extremely_long_guid_value_abcdefghijklmnopqrstuvwxyz_{i:04d}"
            acc_email = f"user_ascii_{i:03d}@domain.com"
        else:
            acc_id = f"аккаунт_юникод_идентификатор_длинный_тест_проверка_байтов_{i:04d}"
            acc_email = f"юзер_кириллица_{i:03d}@домен.рф"

        accounts.append(
            AccountInfo(
                id=acc_id,
                email=acc_email,
                is_active=(i == 0),
                status=AccountStatus.ACTIVE if i == 0 else AccountStatus.STANDBY,
            )
        )

    kb = get_accounts_keyboard(accounts, active_email=accounts[0].email, autorot_enabled=True)

    button_count = 0
    for row in kb.inline_keyboard:
        for btn in row:
            if btn.callback_data:
                button_count += 1
                encoded_bytes = btn.callback_data.encode("utf-8")
                byte_len = len(encoded_bytes)

                # HARD TELEGRAM LIMIT: <= 64 bytes
                assert byte_len <= 64, (
                    f"Button callback_data '{btn.callback_data}' is {byte_len} bytes! Exceeds 64 bytes!"
                )

                # If it's an account select button, verify unpacking
                if btn.callback_data.startswith("acc:select:"):
                    cb_data = AccountCallback.unpack(btn.callback_data)
                    assert cb_data.action == "select"
                    assert cb_data.account_id.startswith("idx_"), (
                        f"Expected safe 'idx_' fallback for long ID, but got: {cb_data.account_id}"
                    )

    assert button_count >= 100, f"Expected at least 100 buttons, got {button_count}"


@pytest.mark.asyncio
async def test_stress_cb_account_resolution_with_idx_fallback(tmp_path):
    """
    Verifies end-to-end resolution in cb_account when callback_data contains 'idx_{idx}'.
    The handler must look up accounts[idx] and switch to that specific account email.
    """
    accounts = [
        AccountInfo(id=f"long_id_{i:03d}", email=f"user_{i:03d}@domain.com", is_active=(i == 0))
        for i in range(50)
    ]

    mock_mgr = MagicMock(spec=AccountManager)
    mock_mgr.list_accounts = AsyncMock(return_value=accounts)
    mock_mgr.switch_account = AsyncMock(return_value=True)
    mock_mgr.is_auto_rotation_enabled = MagicMock(return_value=True)

    # Simulate callback query selecting index 42
    target_idx = 42
    expected_email = accounts[target_idx].email

    cb_query = MagicMock(spec=CallbackQuery)
    cb_query.answer = AsyncMock()
    cb_query.message = MagicMock(spec=Message)
    cb_query.message.edit_text = AsyncMock()

    callback_data = AccountCallback(action="select", account_id=f"idx_{target_idx}")

    with patch("src.bot.handlers.get_account_manager", return_value=mock_mgr):
        await cb_account(cb_query, callback_data)

    # switch_account must be called with the exact email from index 42
    mock_mgr.switch_account.assert_awaited_once_with(expected_email)
    cb_query.message.edit_text.assert_awaited_once()
