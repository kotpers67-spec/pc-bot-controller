import asyncio
from datetime import datetime, timezone, timedelta
from pathlib import Path
import pytest
from aiogram.types import InlineKeyboardMarkup, ReplyKeyboardMarkup
from aiogram.filters.callback_data import CallbackData

from unittest.mock import patch, AsyncMock, MagicMock
from src.core.account_manager import AccountManager, AccountInfo, AccountStatus
from src.core.antigravity_client import (
    format_cooldown_timer,
    QuotaBucketInfo,
    GroupQuotaInfo,
    ModelQuotaInfo,
)
from src.bot.keyboards import (
    PowerCallback,
    AutoRotCallback,
    AccountCallback,
    QuotaCallback,
    get_main_reply_keyboard,
    get_power_keyboard,
    get_power_confirm_keyboard,
    get_autorotate_keyboard,
    get_accounts_keyboard,
    get_quota_keyboard,
    format_quota_message,
    get_running_task_keyboard,
    get_completed_task_keyboard,
    get_disconnected_menu_keyboard,
    get_main_menu_keyboard,
)
from src.bot.handlers import (
    router,
    get_account_manager,
    get_process_manager,
    get_client,
)


def test_callback_data_packing_unpacking_and_size():
    """Validates that CallbackData models pack, unpack cleanly, and stay strictly <= 64 bytes."""
    # 1. PowerCallback
    for action in ["launch", "stop", "confirm_stop", "cancel", "restart"]:
        cb = PowerCallback(action=action)
        packed = cb.pack()
        assert len(packed.encode("utf-8")) <= 64
        unpacked = PowerCallback.unpack(packed)
        assert unpacked.action == action

    # 2. AutoRotCallback
    for action in ["toggle", "status"]:
        cb = AutoRotCallback(action=action)
        packed = cb.pack()
        assert len(packed.encode("utf-8")) <= 64
        unpacked = AutoRotCallback.unpack(packed)
        assert unpacked.action == action

    # 3. AccountCallback
    acc_samples = ["acc_01", "dev_team", "user.name.12345@domain.co.uk", "idx_0", "all"]
    for acc_id in acc_samples:
        cb = AccountCallback(action="select", account_id=acc_id)
        packed = cb.pack()
        assert len(packed.encode("utf-8")) <= 64
        unpacked = AccountCallback.unpack(packed)
        assert unpacked.action == "select"
        assert unpacked.account_id == acc_id

    # 4. QuotaCallback
    for action in ["view", "refresh"]:
        cb = QuotaCallback(action=action)
        packed = cb.pack()
        assert len(packed.encode("utf-8")) <= 64
        unpacked = QuotaCallback.unpack(packed)
        assert unpacked.action == action


def test_reply_keyboard_layout():
    """Validates that the main reply keyboard has 4 rows of 2 buttons matching specification."""
    kb: ReplyKeyboardMarkup = get_main_reply_keyboard()
    assert kb.resize_keyboard is True
    assert kb.persistent is True
    assert len(kb.keyboard) == 4

    expected = [
        ["🚀 Новая задача", "🔄 Сброс контекста"],
        ["📊 Статус", "📈 Квоты и лимиты"],
        ["👥 Аккаунты", "🔁 Авто-ротация"],
        ["📸 Скриншот", "💻 Нагрузка ПК"],
    ]

    for row_idx, row in enumerate(kb.keyboard):
        assert len(row) == 2
        for col_idx, btn in enumerate(row):
            assert btn.text == expected[row_idx][col_idx]


def test_power_keyboard_running_and_stopped():
    """Validates get_power_keyboard for both running and stopped environments."""
    # Running without active task
    kb_running = get_power_keyboard(is_running=True, has_active_task=False)
    assert len(kb_running.inline_keyboard) == 2
    row0 = kb_running.inline_keyboard[0]
    assert row0[0].text == "🛑 Выключить Antigravity"
    assert row0[1].text == "🔄 Перезапустить"
    assert PowerCallback.unpack(row0[0].callback_data).action == "stop"
    assert PowerCallback.unpack(row0[1].callback_data).action == "restart"

    # Running with active task
    kb_active = get_power_keyboard(is_running=True, has_active_task=True)
    assert "Остановить (задача активна!)" in kb_active.inline_keyboard[0][0].text

    # Stopped
    kb_stopped = get_power_keyboard(is_running=False)
    assert len(kb_stopped.inline_keyboard) == 2
    assert "Включить Antigravity" in kb_stopped.inline_keyboard[0][0].text
    assert PowerCallback.unpack(kb_stopped.inline_keyboard[0][0].callback_data).action == "launch"

    # All buttons <= 64 bytes
    for row in kb_running.inline_keyboard + kb_stopped.inline_keyboard:
        for btn in row:
            assert len(btn.callback_data.encode("utf-8")) <= 64


def test_power_confirm_keyboard():
    """Validates confirmation dialog keyboard before stopping Antigravity."""
    kb = get_power_confirm_keyboard(action="stop")
    assert len(kb.inline_keyboard) == 1
    row = kb.inline_keyboard[0]
    assert len(row) == 2
    assert "Да, остановить" in row[0].text
    assert "Отмена" in row[1].text
    assert PowerCallback.unpack(row[0].callback_data).action == "confirm_stop"
    assert PowerCallback.unpack(row[1].callback_data).action == "cancel"


def test_autorotate_keyboard():
    """Validates auto-rotation toggle keyboard text and callbacks."""
    kb_on = get_autorotate_keyboard(enabled=True)
    assert "🟢 ВКЛ" in kb_on.inline_keyboard[0][0].text
    assert AutoRotCallback.unpack(kb_on.inline_keyboard[0][0].callback_data).action == "toggle"

    kb_off = get_autorotate_keyboard(enabled=False)
    assert "🔴 ВЫКЛ" in kb_off.inline_keyboard[0][0].text
    assert AutoRotCallback.unpack(kb_off.inline_keyboard[0][0].callback_data).action == "toggle"


def test_accounts_keyboard_markers_and_callbacks():
    """Validates account status markers: active (✅), standby (⚪), cooldown (⏳)."""
    acc_active = AccountInfo(email="active@domain.com", is_active=True, status=AccountStatus.ACTIVE)
    acc_standby = AccountInfo(email="standby@domain.com", is_active=False, status=AccountStatus.STANDBY)
    future_time = (datetime.now(timezone.utc) + timedelta(minutes=15)).isoformat()
    acc_cd = AccountInfo(
        email="cooldown@domain.com",
        is_active=False,
        status=AccountStatus.COOLDOWN,
        cooldown_until=future_time,
    )

    accounts = [acc_active, acc_standby, acc_cd]
    kb = get_accounts_keyboard(accounts, active_email="active@domain.com", autorot_enabled=True)

    # First 3 rows should be accounts
    assert len(kb.inline_keyboard) == 5  # 3 accounts + 1 autorot row + 1 control row
    assert kb.inline_keyboard[0][0].text.startswith("✅ active@domain.com")
    assert kb.inline_keyboard[1][0].text.startswith("⚪ standby@domain.com")
    assert kb.inline_keyboard[2][0].text.startswith("⏳ cooldown@domain.com")

    # Verify unpack of account buttons
    for i in range(3):
        btn = kb.inline_keyboard[i][0]
        unpacked = AccountCallback.unpack(btn.callback_data)
        assert unpacked.action == "select"
        assert len(btn.callback_data.encode("utf-8")) <= 64

    # Verify autorotate toggle button
    assert "Авто-ротация: 🟢 ВКЛ" in kb.inline_keyboard[3][0].text

    # Verify bottom control row
    bottom_row = kb.inline_keyboard[4]
    assert len(bottom_row) == 2
    assert QuotaCallback.unpack(bottom_row[0].callback_data).action == "view"
    assert AccountCallback.unpack(bottom_row[1].callback_data).action == "refresh"


def test_quota_keyboard_layout():
    """Validates quota keyboard layout, callbacks, and byte limits."""
    kb = get_quota_keyboard(autorot_enabled=False)
    assert len(kb.inline_keyboard) == 3

    # Row 0: Refresh + Accounts list
    assert QuotaCallback.unpack(kb.inline_keyboard[0][0].callback_data).action == "refresh"
    assert AccountCallback.unpack(kb.inline_keyboard[0][1].callback_data).action == "list"

    # Row 1: Auto-rotation toggle
    assert "🔴 ВЫКЛ" in kb.inline_keyboard[1][0].text
    assert AutoRotCallback.unpack(kb.inline_keyboard[1][0].callback_data).action == "toggle"

    # Row 2: Status + Screen
    assert kb.inline_keyboard[2][0].callback_data == "status:current"
    assert kb.inline_keyboard[2][1].callback_data == "screen"

    for row in kb.inline_keyboard:
        for btn in row:
            assert len(btn.callback_data.encode("utf-8")) <= 64


def test_format_quota_message_math_and_cooldown():
    """Validates progress-bar calculation, cooldown display, and Telegram limit compliance."""
    # Case 1: Empty accounts
    empty_msg = format_quota_message([], autorot_enabled=True)
    assert "Зарегистрированные аккаунты не найдены" in empty_msg
    assert "🟢 *ВКЛЮЧЕНА*" in empty_msg

    # Case 2: Multi-account scenarios
    acc1 = AccountInfo(email="active@gmail.com", is_active=True)
    future_time = (datetime.now(timezone.utc) + timedelta(minutes=14, seconds=10)).isoformat()
    acc2 = AccountInfo(email="exhausted@gmail.com", is_active=False, cooldown_until=future_time)
    acc3 = AccountInfo(email="standby@gmail.com", is_active=False)

    # Mock real parsed group quotas for active account
    mock_bucket = QuotaBucketInfo(
        bucket_id="weekly",
        display_name="Weekly Quota",
        window="weekly",
        remaining_fraction=0.82,
        percentage=82.0,
        estimated_requests=164,
        reset_time=None,
    )
    group_quotas = {
        "gemini": GroupQuotaInfo(group_name="Gemini Models", weekly=mock_bucket)
    }

    msg = format_quota_message(
        accounts=[acc1, acc2, acc3],
        active_email="active@gmail.com",
        autorot_enabled=True,
        group_quotas=group_quotas,
    )

    # Check progress bar math: 82% = 8 filled green blocks (🟩), 2 white blocks (⬜)
    assert "🟩🟩🟩🟩🟩🟩🟩🟩⬜⬜" in msg
    assert "*82%*" in msg
    assert "(~164 запр.)" in msg

    # Check active status marker
    assert "👤 *active@gmail.com* [АКТИВЕН 🌟]" in msg

    # Check cooldown account rendering
    assert "👤 *exhausted@gmail.com*" in msg
    assert "`⬜⬜⬜⬜⬜⬜⬜⬜⬜⬜` *0%* (~0 запр.)" in msg
    assert "• Gemini 1.5 Pro / Flash: 🔴 Исчерпан" in msg
    assert "• Claude 3.5 Sonnet: 🔴 Исчерпан" in msg
    assert "Сброс лимита через:" in msg

    # Check standby account rendering (100% default)
    assert "👤 *standby@gmail.com*" in msg
    assert "`🟩🟩🟩🟩🟩🟩🟩🟩🟩🟩` *100%*" in msg
    assert "• Gemini 1.5 Pro / Flash: 🟢 Доступно (100%)" in msg

    # Verify Telegram character length safety
    assert len(msg) < 4096


def test_autorotate_state_persistence_flow(tmp_path: Path):
    """Zero-Mocks persistence test for auto-rotation state across AccountManager instances."""
    state_file = tmp_path / "bot_state.json"
    mgr1 = AccountManager(state_file=state_file)

    # Initial state should be True by default
    assert mgr1.is_auto_rotation_enabled() is True

    # Disable auto-rotation
    mgr1.set_auto_rotation(False)
    assert mgr1.is_auto_rotation_enabled() is False
    assert state_file.exists()

    # Create new manager instance reading the file from disk
    mgr2 = AccountManager(state_file=state_file)
    assert mgr2.is_auto_rotation_enabled() is False

    # Enable auto-rotation again
    mgr2.set_auto_rotation(True)
    assert mgr2.is_auto_rotation_enabled() is True
    assert mgr1.is_auto_rotation_enabled() is True


def test_router_handlers_registration():
    """Validates that all commands and callback queries are registered on the main router."""
    message_handlers = [h for h in router.message.handlers]
    callback_handlers = [h for h in router.callback_query.handlers]

    # Verify we have registered handlers for commands and callbacks
    assert len(message_handlers) >= 12
    assert len(callback_handlers) >= 10

    # Ensure router name matches
    assert router.name == "main_router"


def test_legacy_keyboards_intact():
    """Ensures legacy keyboards remain backward compatible."""
    kb_task = get_running_task_keyboard("casc_123")
    assert len(kb_task.inline_keyboard[0]) == 3
    assert kb_task.inline_keyboard[0][0].callback_data == "cancel:casc_123"

    kb_done = get_completed_task_keyboard("casc_123")
    assert len(kb_done.inline_keyboard) == 2

    kb_disc = get_disconnected_menu_keyboard()
    assert len(kb_disc.inline_keyboard) == 2

    kb_main = get_main_menu_keyboard()
    assert len(kb_main.inline_keyboard) == 2


def test_quota_exhausted_detection_for_live_reporter():
    """Validates that LiveReporter's 429 detector identifies all quota exhaustion signatures."""
    from src.core.antigravity_client import is_quota_exhausted_error, QuotaExhaustedError

    assert is_quota_exhausted_error(429) is True
    assert is_quota_exhausted_error(8) is True
    assert is_quota_exhausted_error(QuotaExhaustedError("Exhausted", 429)) is True
    assert is_quota_exhausted_error({"code": 8, "message": "RESOURCE_EXHAUSTED"}) is True
    assert is_quota_exhausted_error({"code": 429, "message": "rate limit exceeded"}) is True
    assert is_quota_exhausted_error("Error 429: quota exceeded") is True
    assert is_quota_exhausted_error("Normal network timeout") is False


def test_account_callback_safe_identifier_length():
    """Validates that extremely long emails do not cause CallbackData to exceed 64 bytes."""
    long_email = "a" * 50 + "@very-long-enterprise-custom-domain.example.com"
    acc = AccountInfo(email=long_email, is_active=False)
    kb = get_accounts_keyboard([acc])

    # The generated button must be strictly <= 64 bytes
    btn = kb.inline_keyboard[0][0]
    byte_len = len(btn.callback_data.encode("utf-8"))
    assert byte_len <= 64, f"Callback data exceeded 64 bytes: {byte_len}"
    unpacked = AccountCallback.unpack(btn.callback_data)
    assert unpacked.action == "select"
    assert unpacked.account_id.startswith("idx_0")


def test_format_quota_message_with_real_models_quota():
    """Validates that real models_quota overrides static 100% strings for Gemini and Claude."""
    acc_active = AccountInfo(email="dev@company.com", is_active=True)

    # Real models data from ConnectRPC GetAvailableModels
    models_quota = {
        "gemini-2.5-pro": ModelQuotaInfo(
            model_id="gemini-2.5-pro",
            display_name="Gemini 2.5 Pro",
            remaining_fraction=0.85,
            percentage=85.0,
            is_available=True,
            time_left_str="15 мин",
        ),
        "claude-3-5-sonnet": ModelQuotaInfo(
            model_id="claude-3-5-sonnet",
            display_name="Claude 3.5 Sonnet",
            remaining_fraction=0.15,
            percentage=15.0,
            is_available=True,
            time_left_str="45 мин",
        ),
    }

    msg = format_quota_message(
        accounts=[acc_active],
        active_email="dev@company.com",
        autorot_enabled=True,
        models_quota=models_quota,
    )

    # Must reflect real percentages from models_quota, not 100% static stub
    assert "• Gemini 1.5 Pro / Flash: 🟢 Доступно (85%)" in msg
    assert "• Claude 3.5 Sonnet: 🟡 Лимит близок (15%)" in msg

    # Test exhausted model
    exhausted_models = {
        "gemini-2.5-pro": ModelQuotaInfo(
            model_id="gemini-2.5-pro",
            display_name="Gemini 2.5 Pro",
            remaining_fraction=0.0,
            percentage=0.0,
            is_available=False,
            time_left_str="1 ч 20 мин",
        ),
        "claude-3-5-sonnet": ModelQuotaInfo(
            model_id="claude-3-5-sonnet",
            display_name="Claude 3.5 Sonnet",
            remaining_fraction=0.0,
            percentage=0.0,
            is_available=False,
        ),
    }
    msg_ex = format_quota_message(
        accounts=[acc_active],
        active_email="dev@company.com",
        autorot_enabled=True,
        models_quota=exhausted_models,
    )
    assert "• Gemini 1.5 Pro / Flash: 🔴 Исчерпан" in msg_ex
    assert "• Claude 3.5 Sonnet: 🔴 Исчерпан" in msg_ex


def test_format_quota_message_message_length_truncation():
    """Validates that messages with many accounts are safely capped below 4000 characters."""
    accounts = [
        AccountInfo(email=f"user_{i:03d}@enterprise-large-corp.example.com", is_active=(i == 0))
        for i in range(50)
    ]
    msg = format_quota_message(accounts=accounts, active_email=accounts[0].email, autorot_enabled=True)
    assert len(msg) <= 4000
    assert "...[Список аккаунтов сокращен для Telegram]" in msg


def test_account_callback_safe_identifier_with_long_id():
    """Validates that acc.id exceeding 50 bytes safely falls back to idx_{idx} and stays <= 64 bytes."""
    long_id = "custom_id_" + ("x" * 60)
    acc = AccountInfo(id=long_id, email="user@short.com", is_active=False)
    kb = get_accounts_keyboard([acc])

    btn = kb.inline_keyboard[0][0]
    byte_len = len(btn.callback_data.encode("utf-8"))
    assert byte_len <= 64, f"Callback data exceeded 64 bytes: {byte_len}"
    unpacked = AccountCallback.unpack(btn.callback_data)
    assert unpacked.action == "select"
    assert unpacked.account_id == "idx_0"


def test_singleton_managers_in_handlers():
    """Validates that get_account_manager, get_process_manager, and get_client return shared singletons."""
    acc_mgr1 = get_account_manager()
    acc_mgr2 = get_account_manager()
    assert acc_mgr1 is acc_mgr2

    proc_mgr1 = get_process_manager()
    proc_mgr2 = get_process_manager()
    assert proc_mgr1 is proc_mgr2

    client1 = get_client()
    client2 = get_client()
    assert client1 is client2


@pytest.mark.asyncio
async def test_live_reporter_historical_step_no_infinite_loop():
    """
    Validates that LiveReporter.track_task records handled quota error step
    and advances last_step_count so the historical step does not cause repeated rotations.
    """
    from src.bot.live_reporter import LiveReporter
    from src.core.antigravity_client import AntigravityClient

    mock_bot = AsyncMock()
    mock_client = AsyncMock(spec=AntigravityClient)
    mock_acc_mgr = MagicMock()
    mock_acc_mgr.is_auto_rotation_enabled.return_value = True

    reporter = LiveReporter(mock_bot, mock_client, account_manager=mock_acc_mgr)

    # Mock trajectory with a step containing 429 quota error
    failing_step = {
        "id": "step_error_429",
        "errorMessage": "RESOURCE_EXHAUSTED: quota exceeded (HTTP 429)",
    }
    normal_step = {
        "id": "step_done_2",
        "type": "CORTEX_STEP_TYPE_PLANNER_RESPONSE",
        "plannerResponse": {"response": "All done!"},
    }

    call_count = 0
    async def fake_get_trajectory(cid):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return {
                "status": "CASCADE_RUN_STATUS_RUNNING",
                "trajectory": {"steps": [failing_step]},
            }
        else:
            return {
                "status": "CASCADE_RUN_STATUS_IDLE",
                "trajectory": {"steps": [failing_step, normal_step]},
            }

    mock_client.get_trajectory.side_effect = fake_get_trajectory

    rotation_call_count = 0
    async def fake_handle_quota(chat_id, status_msg, cascade_id):
        nonlocal rotation_call_count
        rotation_call_count += 1
        return True  # Rotated successfully

    reporter._handle_quota_exhaustion = fake_handle_quota

    status_msg = MagicMock()
    status_msg.message_id = 999

    with patch("src.bot.live_reporter.settings.step_poll_interval", 0.01):
        await reporter.track_task(chat_id=12345, status_msg=status_msg, cascade_id="casc-test", prompt="test prompt")

    # Rotation must have been triggered EXACTLY once, not repeatedly in an infinite loop!
    assert rotation_call_count == 1, f"Expected 1 rotation, but got {rotation_call_count}"


