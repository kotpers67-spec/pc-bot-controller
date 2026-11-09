from typing import List, Optional, Dict, Any
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, ReplyKeyboardMarkup, KeyboardButton
from aiogram.filters.callback_data import CallbackData
from aiogram.utils.keyboard import InlineKeyboardBuilder
from src.core.account_manager import AccountInfo
from src.core.antigravity_client import format_cooldown_timer


# ----------------- CallbackData Models -----------------

class PowerCallback(CallbackData, prefix="power"):
    action: str  # "launch", "stop", "confirm_stop", "cancel", "restart"


class AutoRotCallback(CallbackData, prefix="autorot"):
    action: str  # "toggle", "status"


class AccountCallback(CallbackData, prefix="acc"):
    action: str  # "select", "list", "refresh"
    account_id: str = ""


class QuotaCallback(CallbackData, prefix="quota"):
    action: str  # "view", "refresh"


# ----------------- Reply Keyboards -----------------

def get_main_reply_keyboard() -> ReplyKeyboardMarkup:
    """
    Постоянное нижнее меню быстрых кнопок в Telegram (4 ряда по 2 кнопки).
    Row 1: 🚀 Новая задача | 🔄 Сброс контекста
    Row 2: 📊 Статус | 📈 Квоты и лимиты
    Row 3: 👥 Аккаунты | 🔁 Авто-ротация
    Row 4: 📸 Скриншот | 💻 Нагрузка ПК
    """
    return ReplyKeyboardMarkup(
        keyboard=[
            [
                KeyboardButton(text="🚀 Новая задача"),
                KeyboardButton(text="🔄 Сброс контекста"),
            ],
            [
                KeyboardButton(text="📊 Статус"),
                KeyboardButton(text="📈 Квоты и лимиты"),
            ],
            [
                KeyboardButton(text="👥 Аккаунты"),
                KeyboardButton(text="🔁 Авто-ротация"),
            ],
            [
                KeyboardButton(text="📸 Скриншот"),
                KeyboardButton(text="💻 Нагрузка ПК"),
            ],
        ],
        resize_keyboard=True,
        persistent=True,
    )


# ----------------- Inline Keyboards -----------------

def get_power_keyboard(is_running: bool, has_active_task: bool = False) -> InlineKeyboardMarkup:
    """
    Клавиатура управления питанием Antigravity (запуск, остановка, перезапуск).
    """
    builder = InlineKeyboardBuilder()
    if is_running:
        stop_btn_text = "⚠️ Остановить (задача активна!)" if has_active_task else "🛑 Выключить Antigravity"
        builder.row(
            InlineKeyboardButton(
                text=stop_btn_text,
                callback_data=PowerCallback(action="stop").pack(),
            ),
            InlineKeyboardButton(
                text="🔄 Перезапустить",
                callback_data=PowerCallback(action="restart").pack(),
            ),
        )
        builder.row(
            InlineKeyboardButton(text="📊 Статус IDE", callback_data="status:current"),
            InlineKeyboardButton(text="📸 Скриншот", callback_data="screen"),
        )
    else:
        builder.row(
            InlineKeyboardButton(
                text="🚀 Включить Antigravity на ПК",
                callback_data=PowerCallback(action="launch").pack(),
            )
        )
        builder.row(
            InlineKeyboardButton(text="📸 Скриншот экрана", callback_data="screen"),
            InlineKeyboardButton(text="💻 Нагрузка ПК", callback_data="metrics"),
        )
    return builder.as_markup()


def get_power_confirm_keyboard(action: str = "stop") -> InlineKeyboardMarkup:
    """
    Диалог подтверждения принудительной остановки среды Antigravity при активной задаче.
    """
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="⚠️ Да, остановить Antigravity",
            callback_data=PowerCallback(action="confirm_stop").pack(),
        ),
        InlineKeyboardButton(
            text="❌ Отмена",
            callback_data=PowerCallback(action="cancel").pack(),
        ),
    )
    return builder.as_markup()


def get_autorotate_keyboard(enabled: bool) -> InlineKeyboardMarkup:
    """
    Интерактивный тумблер автоматической ротации аккаунтов при 429 / RESOURCE_EXHAUSTED.
    """
    builder = InlineKeyboardBuilder()
    rot_icon = "🟢 ВКЛ" if enabled else "🔴 ВЫКЛ"
    builder.row(
        InlineKeyboardButton(
            text=f"🔄 Авто-ротация: {rot_icon}",
            callback_data=AutoRotCallback(action="toggle").pack(),
        )
    )
    builder.row(
        InlineKeyboardButton(
            text="👥 Аккаунты",
            callback_data=AccountCallback(action="list", account_id="").pack(),
        ),
        InlineKeyboardButton(
            text="📈 Квоты",
            callback_data=QuotaCallback(action="view").pack(),
        ),
    )
    return builder.as_markup()


def get_accounts_keyboard(
    accounts: List[AccountInfo],
    active_email: Optional[str] = None,
    autorot_enabled: Optional[bool] = None,
) -> InlineKeyboardMarkup:
    """
    Инлайн-клавиатура списка аккаунтов с визуальным выделением активного (✅),
    резервных (⚪) и аккаунтов в кулдауне (⏳).
    """
    builder = InlineKeyboardBuilder()

    for idx, acc in enumerate(accounts):
        is_active = acc.is_active or (
            active_email is not None and acc.email.lower() == active_email.lower()
        )
        in_cooldown = (str(acc.status).lower() == "cooldown") or bool(acc.cooldown_until)

        icon = "✅" if is_active else ("⏳" if in_cooldown else "⚪")
        btn_text = f"{icon} {acc.email}"

        # Ensure callback_data <= 64 bytes (identifier UTF-8 byte length <= 50)
        raw_id = acc.id if acc.id else acc.email
        if not raw_id or len(raw_id.encode("utf-8")) > 50:
            identifier = f"idx_{idx}"
        else:
            identifier = raw_id

        builder.button(
            text=btn_text,
            callback_data=AccountCallback(action="select", account_id=identifier).pack(),
        )

    builder.adjust(1)

    # Auto-rotation toggle row if requested
    if autorot_enabled is not None:
        rot_icon = "🟢 ВКЛ" if autorot_enabled else "🔴 ВЫКЛ"
        builder.row(
            InlineKeyboardButton(
                text=f"🔄 Авто-ротация: {rot_icon}",
                callback_data=AutoRotCallback(action="toggle").pack(),
            )
        )

    # Bottom control row
    builder.row(
        InlineKeyboardButton(
            text="📈 Обзор квот",
            callback_data=QuotaCallback(action="view").pack(),
        ),
        InlineKeyboardButton(
            text="🔄 Обновить",
            callback_data=AccountCallback(action="refresh", account_id="all").pack(),
        ),
    )
    return builder.as_markup()


def get_quota_keyboard(autorot_enabled: Optional[bool] = None) -> InlineKeyboardMarkup:
    """
    Инлайн-клавиатура под экраном детальной статистики квот.
    """
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="🔄 Обновить статистику",
            callback_data=QuotaCallback(action="refresh").pack(),
        ),
        InlineKeyboardButton(
            text="👥 Выбор аккаунта",
            callback_data=AccountCallback(action="list", account_id="").pack(),
        ),
    )
    if autorot_enabled is not None:
        rot_icon = "🟢 ВКЛ" if autorot_enabled else "🔴 ВЫКЛ"
        builder.row(
            InlineKeyboardButton(
                text=f"🔄 Авто-ротация: {rot_icon}",
                callback_data=AutoRotCallback(action="toggle").pack(),
            )
        )
    builder.row(
        InlineKeyboardButton(text="📊 Статус IDE", callback_data="status:current"),
        InlineKeyboardButton(text="📸 Скриншот", callback_data="screen"),
    )
    return builder.as_markup()


# ----------------- Message Formatters -----------------

def format_quota_message(
    accounts: List[AccountInfo],
    active_email: Optional[str] = None,
    autorot_enabled: bool = True,
    group_quotas: Optional[Dict[str, Any]] = None,
    models_quota: Optional[Dict[str, Any]] = None,
) -> str:
    """
    Форматирует информационное сообщение о квотах со сводкой, прогресс-барами
    и статусами моделей.
    """
    rot_str = (
        "🟢 *ВКЛЮЧЕНА* (авто-переключение при 429)"
        if autorot_enabled
        else "🔴 *ВЫКЛЮЧЕНА* (ручной выбор)"
    )
    lines = [
        "📈 *Детальная статистика квот Antigravity*",
        "━━━━━━━━━━━━━━━━━━━━━━━━━━",
        f"• *Режим ротации:* {rot_str}\n",
    ]

    if not accounts:
        lines.append("ℹ️ *Зарегистрированные аккаунты не найдены.*")
        lines.append("Используйте Antigravity Account Switcher для добавления аккаунтов.")
    else:
        for acc in accounts:
            is_active = acc.is_active or (
                active_email is not None and acc.email.lower() == active_email.lower()
            )
            status_tag = " [АКТИВЕН 🌟]" if is_active else ""
            lines.append(f"👤 *{acc.email}*{status_tag}")

            # Calculate remaining percentage & requests
            pct = 100.0
            requests_left = 200
            in_cooldown = False
            cooldown_desc = "отсутствует (готов к работе)"

            # Check cooldown
            if acc.cooldown_until:
                diff_sec, cooldown_str = format_cooldown_timer(acc.cooldown_until)
                if diff_sec > 0:
                    in_cooldown = True
                    cooldown_desc = cooldown_str
                    pct = 0.0
                    requests_left = 0

            # If this is the active account and we have real RPC quota data
            if is_active and group_quotas:
                # Extract weekly or 5h bucket from gemini or claude
                g_info = group_quotas.get("gemini") or group_quotas.get("claude_gpt")
                if g_info:
                    bucket = g_info.weekly or g_info.five_hour
                    if bucket:
                        pct = bucket.percentage
                        requests_left = bucket.estimated_requests
                        if bucket.time_left_seconds and bucket.time_left_seconds > 0:
                            cooldown_desc = bucket.time_left_str

            filled = max(0, min(10, int(round(pct / 10.0))))
            bar = "🟩" * filled + "⬜" * (10 - filled)
            lines.append(f"  Квота: `{bar}` *{int(pct)}%* (~{requests_left} запр.)")

            if in_cooldown:
                lines.append("  • Gemini 1.5 Pro / Flash: 🔴 Исчерпан")
                lines.append("  • Claude 3.5 Sonnet: 🔴 Исчерпан")
                lines.append(f"  • ⏳ *Сброс лимита через:* `{cooldown_desc}`")
            else:
                # Real model statuses based on models_quota or group_quotas
                if is_active and (models_quota or group_quotas):
                    # Gemini model resolution
                    gemini_model = None
                    if models_quota:
                        gemini_model = next((m for k, m in models_quota.items() if "gemini" in k.lower()), None)
                    if gemini_model:
                        g_pct = getattr(gemini_model, "percentage", 100.0)
                        g_avail = getattr(gemini_model, "is_available", True)
                        if not g_avail or g_pct == 0:
                            gemini_status = "🔴 Исчерпан"
                        elif g_pct < 20:
                            gemini_status = f"🟡 Лимит близок ({int(g_pct)}%)"
                        else:
                            gemini_status = f"🟢 Доступно ({int(g_pct)}%)"
                    elif group_quotas and "gemini" in group_quotas:
                        g_info = group_quotas["gemini"]
                        g_bucket = g_info.weekly or g_info.five_hour
                        g_pct = g_bucket.percentage if g_bucket else 100.0
                        if g_pct == 0:
                            gemini_status = "🔴 Исчерпан"
                        elif g_pct < 20:
                            gemini_status = f"🟡 Лимит близок ({int(g_pct)}%)"
                        else:
                            gemini_status = f"🟢 Доступно ({int(g_pct)}%)"
                    else:
                        gemini_status = "🟢 Доступно (100%)"

                    # Claude model resolution
                    claude_model = None
                    if models_quota:
                        claude_model = next(
                            (m for k, m in models_quota.items() if any(x in k.lower() for x in ("claude", "gpt", "sonnet", "opus"))),
                            None
                        )
                    if claude_model:
                        c_pct = getattr(claude_model, "percentage", 100.0)
                        c_avail = getattr(claude_model, "is_available", True)
                        if not c_avail or c_pct == 0:
                            claude_status = "🔴 Исчерпан"
                        elif c_pct < 20:
                            claude_status = f"🟡 Лимит близок ({int(c_pct)}%)"
                        else:
                            claude_status = f"🟢 Доступно ({int(c_pct)}%)"
                    elif group_quotas and "claude_gpt" in group_quotas:
                        c_info = group_quotas["claude_gpt"]
                        c_bucket = c_info.weekly or c_info.five_hour
                        c_pct = c_bucket.percentage if c_bucket else pct
                        if c_pct == 0:
                            claude_status = "🔴 Исчерпан"
                        elif c_pct < 20:
                            claude_status = f"🟡 Лимит близок ({int(c_pct)}%)"
                        else:
                            claude_status = f"🟢 Доступно ({int(c_pct)}%)"
                    else:
                        if pct == 0:
                            claude_status = "🔴 Исчерпан"
                        elif pct < 20:
                            claude_status = f"🟡 Лимит близок ({int(pct)}%)"
                        else:
                            claude_status = f"🟢 Доступно ({int(pct)}%)"
                else:
                    gemini_status = "🟢 Доступно (100%)"
                    if pct < 20:
                        claude_status = f"🟡 Лимит близок ({int(pct)}%)"
                    elif pct == 0:
                        claude_status = "🔴 Исчерпан"
                    else:
                        claude_status = f"🟢 Доступно ({int(pct)}%)"

                lines.append(f"  • Gemini 1.5 Pro / Flash: {gemini_status}")
                lines.append(f"  • Claude 3.5 Sonnet: {claude_status}")
                lines.append(f"  • ⏳ Кулдаун: {cooldown_desc}")
            lines.append("")

    lines.append("━━━━━━━━━━━━━━━━━━━━━━━━━━")
    lines.append("💡 *Для смены профиля нажмите «Выбор аккаунта» ниже.*")

    result = "\n".join(lines)
    # Enforce safe Telegram message character limit (<= 4000 chars)
    if len(result) > 4000:
        trunc_suffix = "\n\n...[Список аккаунтов сокращен для Telegram]"
        result = result[: 4000 - len(trunc_suffix)] + trunc_suffix
    return result


# ----------------- Legacy Compatibility Keyboards -----------------

def get_running_task_keyboard(cascade_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🛑 Прервать", callback_data=f"cancel:{cascade_id}"),
                InlineKeyboardButton(text="🔄 Статус", callback_data=f"status:{cascade_id}"),
                InlineKeyboardButton(text="📸 Экран", callback_data="screen"),
            ]
        ]
    )


def get_completed_task_keyboard(cascade_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🔄 Сброс контекста", callback_data="reset_context"),
                InlineKeyboardButton(text="📸 Скриншот", callback_data="screen"),
            ],
            [
                InlineKeyboardButton(text="📄 Git Diff", callback_data="diff"),
                InlineKeyboardButton(text="📂 Сессии", callback_data="sessions"),
            ],
        ]
    )


def get_disconnected_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🚀 Запустить Antigravity на ПК",
                    callback_data=PowerCallback(action="launch").pack(),
                )
            ],
            [
                InlineKeyboardButton(text="📸 Скриншот экрана", callback_data="screen"),
                InlineKeyboardButton(text="💻 Нагрузка ПК", callback_data="metrics"),
            ],
        ]
    )


def get_main_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="📊 Статус Antigravity", callback_data="status:current"),
                InlineKeyboardButton(text="📸 Скриншот экрана", callback_data="screen"),
            ],
            [
                InlineKeyboardButton(text="🔄 Сброс контекста", callback_data="reset_context"),
                InlineKeyboardButton(text="📂 Список диалогов", callback_data="sessions"),
            ],
        ]
    )
