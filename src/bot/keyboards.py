"""
Keyboards and UI Layout Module for Antigravity & PC Controller Telegram Bot.
Designed for high contrast, clean typography, Jakob's Law, and mobile ergonomics.
"""
from typing import List, Optional, Dict, Any
from aiogram.types import (
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    ReplyKeyboardMarkup,
    KeyboardButton,
)
from aiogram.filters.callback_data import CallbackData
from aiogram.utils.keyboard import InlineKeyboardBuilder, ReplyKeyboardBuilder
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
    Постоянная нижняя клавиатура быстрого доступа со всеми функциями.
    Объединяет управление Antigravity и полный пульт управления ПК.
    """
    builder = ReplyKeyboardBuilder()
    builder.row(
        KeyboardButton(text="📊 Статус ПК"),
        KeyboardButton(text="📸 Скриншот"),
    )
    builder.row(
        KeyboardButton(text="🚀 Antigravity"),
        KeyboardButton(text="📈 Квоты и лимиты"),
    )
    builder.row(
        KeyboardButton(text="👥 Аккаунты"),
        KeyboardButton(text="🔁 Авто-ротация"),
    )
    builder.row(
        KeyboardButton(text="🔊 Звук"),
        KeyboardButton(text="🖥️ Экран и питание"),
    )
    builder.row(
        KeyboardButton(text="🌐 Сменить VPN"),
        KeyboardButton(text="🎭 Пранки и сбои"),
    )
    builder.row(
        KeyboardButton(text="🔒 Безопасность"),
        KeyboardButton(text="🚨 СБРОСИТЬ ВСЁ"),
    )
    return builder.as_markup(resize_keyboard=True, is_persistent=True)


# ----------------- Inline Keyboards: Главное меню -----------------

def get_main_menu_keyboard() -> InlineKeyboardMarkup:
    """
    Главное интерактивное инлайн-меню управления ПК и Antigravity.
    """
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="🚨 СБРОСИТЬ ВСЁ", callback_data="panic_cancel_all"),
    )
    builder.row(
        InlineKeyboardButton(text="📊 Статус ПК", callback_data="menu_status"),
        InlineKeyboardButton(text="📸 Скриншот", callback_data="menu_screen"),
    )
    builder.row(
        InlineKeyboardButton(text="🚀 Antigravity", callback_data="menu_antigravity"),
        InlineKeyboardButton(text="📈 Квоты", callback_data="quota:view"),
    )
    builder.row(
        InlineKeyboardButton(text="👥 Аккаунты", callback_data="acc:list:"),
        InlineKeyboardButton(text="🔁 Авто-ротация", callback_data="autorot:toggle"),
    )
    builder.row(
        InlineKeyboardButton(text="🔊 Звук", callback_data="menu_audio"),
        InlineKeyboardButton(text="🖥️ Экран и питание", callback_data="menu_power"),
    )
    builder.row(
        InlineKeyboardButton(text="🌐 Сменить VPN", callback_data="menu_vpn"),
        InlineKeyboardButton(text="🎭 Пранки и сбои", callback_data="menu_prank"),
    )
    builder.row(
        InlineKeyboardButton(text="🔒 Безопасность", callback_data="menu_security"),
    )
    return builder.as_markup()


# ----------------- Inline Keyboards: Antigravity -----------------

def get_antigravity_keyboard(is_running: bool) -> InlineKeyboardMarkup:
    """
    Клавиатура управления средой Antigravity.
    """
    builder = InlineKeyboardBuilder()
    if is_running:
        builder.row(
            InlineKeyboardButton(text="🛑 Выключить Antigravity", callback_data=PowerCallback(action="stop").pack()),
            InlineKeyboardButton(text="🔄 Перезапустить", callback_data=PowerCallback(action="restart").pack()),
        )
    else:
        builder.row(
            InlineKeyboardButton(text="🚀 Включить Antigravity на ПК", callback_data=PowerCallback(action="launch").pack()),
        )

    builder.row(
        InlineKeyboardButton(text="📈 Квоты и лимиты", callback_data=QuotaCallback(action="view").pack()),
        InlineKeyboardButton(text="👥 Аккаунты", callback_data=AccountCallback(action="list", account_id="").pack()),
    )
    builder.row(
        InlineKeyboardButton(text="🔁 Авто-ротация", callback_data=AutoRotCallback(action="toggle").pack()),
        InlineKeyboardButton(text="⬅️ Главное меню", callback_data="menu_main"),
    )
    return builder.as_markup()


# Псевдоним
get_power_keyboard = get_antigravity_keyboard


def get_power_confirm_keyboard(action: str = "stop") -> InlineKeyboardMarkup:
    """
    Диалог подтверждения перед остановкой среды Antigravity.
    """
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="⚠️ ДА, ОСТАНОВИТЬ ANTIGRAVITY", callback_data=PowerCallback(action="confirm_stop").pack()),
    )
    builder.row(
        InlineKeyboardButton(text="❌ Отмена", callback_data="menu_antigravity"),
    )
    return builder.as_markup()


def get_autorotate_keyboard(enabled: bool) -> InlineKeyboardMarkup:
    """
    Интерактивный тумблер автоматической ротации аккаунтов.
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
        InlineKeyboardButton(text="👥 Аккаунты", callback_data=AccountCallback(action="list", account_id="").pack()),
        InlineKeyboardButton(text="📈 Квоты", callback_data=QuotaCallback(action="view").pack()),
    )
    builder.row(
        InlineKeyboardButton(text="⬅️ Главное меню", callback_data="menu_main"),
    )
    return builder.as_markup()


def get_accounts_keyboard(
    accounts: List[AccountInfo],
    active_email: Optional[str] = None,
    autorot_enabled: Optional[bool] = None,
) -> InlineKeyboardMarkup:
    """
    Инлайн-клавиатура списка профилей с визуальным выделением активного (✅).
    """
    builder = InlineKeyboardBuilder()

    for idx, acc in enumerate(accounts):
        is_active = acc.is_active or (
            active_email is not None and acc.email.lower() == active_email.lower()
        )
        in_cooldown = (str(acc.status).lower() == "cooldown") or bool(acc.cooldown_until)

        icon = "✅" if is_active else ("⏳" if in_cooldown else "⚪")
        btn_text = f"{icon} {acc.email}"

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

    if autorot_enabled is not None:
        rot_icon = "🟢 ВКЛ" if autorot_enabled else "🔴 ВЫКЛ"
        builder.row(
            InlineKeyboardButton(
                text=f"🔄 Авто-ротация: {rot_icon}",
                callback_data=AutoRotCallback(action="toggle").pack(),
            )
        )

    builder.row(
        InlineKeyboardButton(text="📈 Обзор квот", callback_data=QuotaCallback(action="view").pack()),
        InlineKeyboardButton(text="🔄 Обновить", callback_data=AccountCallback(action="refresh", account_id="all").pack()),
    )
    builder.row(
        InlineKeyboardButton(text="⬅️ Главное меню", callback_data="menu_main"),
    )
    return builder.as_markup()


def get_quota_keyboard(autorot_enabled: Optional[bool] = None) -> InlineKeyboardMarkup:
    """
    Кнопки под карточкой квот.
    """
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="🔄 Обновить квоты", callback_data=QuotaCallback(action="refresh").pack()),
        InlineKeyboardButton(text="👥 Аккаунты", callback_data=AccountCallback(action="list", account_id="").pack()),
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
        InlineKeyboardButton(text="⬅️ Главное меню", callback_data="menu_main"),
    )
    return builder.as_markup()


# ----------------- Inline Keyboards: Пульт ПК (Старая версия) -----------------

def get_pc_power_keyboard() -> InlineKeyboardMarkup:
    """
    Управление питанием ПК и дисплеем.
    """
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="🔆 Включить экран", callback_data="sys_screen_on"),
        InlineKeyboardButton(text="🌙 Погасить экран", callback_data="sys_screen_off"),
    )
    builder.row(
        InlineKeyboardButton(text="⏸ Спящий режим", callback_data="sys_sleep"),
        InlineKeyboardButton(text="🔒 Блокировка Win+L", callback_data="sys_lock_pc"),
    )
    builder.row(
        InlineKeyboardButton(text="🔄 Перезагрузить", callback_data="sys_reboot_confirm"),
        InlineKeyboardButton(text="🛑 Выключить ПК", callback_data="sys_shutdown_confirm"),
    )
    builder.row(
        InlineKeyboardButton(text="⬅️ Главное меню", callback_data="menu_main"),
    )
    return builder.as_markup()


def get_audio_keyboard(is_muted: bool = False) -> InlineKeyboardMarkup:
    """
    Управление звуком ПК.
    """
    builder = InlineKeyboardBuilder()
    mute_text = "🔊 Включить звук" if is_muted else "🔇 Заглушить звук"
    builder.row(
        InlineKeyboardButton(text="🔉 Звук -10%", callback_data="cmd:vol_down"),
        InlineKeyboardButton(text=mute_text, callback_data="cmd:mute_toggle"),
        InlineKeyboardButton(text="🔊 Звук +10%", callback_data="cmd:vol_up"),
    )
    builder.row(
        InlineKeyboardButton(text="⬅️ Главное меню", callback_data="menu_main"),
    )
    return builder.as_markup()


def get_vpn_keyboard(
    is_connected: bool = False,
    active_provider: str = "",
    current_server: str = "",
) -> InlineKeyboardMarkup:
    """
    Управление VPN (Amnezia / Happ).
    """
    builder = InlineKeyboardBuilder()
    prov = (active_provider or current_server or "").lower()
    is_amn = "amnezia" in prov or prov == "server_1"
    is_happ = "happ" in prov or "xray" in prov or "антигравити" in prov

    amn_check = "✅ " if (is_connected and is_amn) else "🔘 "
    happ_check = "✅ " if (is_connected and is_happ) else "🔘 "

    builder.row(
        InlineKeyboardButton(text=f"{amn_check}Amnezia VPN", callback_data="vpn_server_1"),
        InlineKeyboardButton(text=f"{happ_check}Happ VPN", callback_data="vpn_server_happ"),
    )
    builder.row(
        InlineKeyboardButton(text="🔌 Отключить VPN", callback_data="vpn_disconnect_all"),
        InlineKeyboardButton(text="ℹ️ Обновить статус", callback_data="vpn_status"),
    )
    builder.row(
        InlineKeyboardButton(text="⬅️ Главное меню", callback_data="menu_main"),
    )
    return builder.as_markup()


def get_prank_keyboard() -> InlineKeyboardMarkup:
    """
    Пранки и сбои.
    """
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="💀 Fake BSOD", callback_data="bsod_start"),
        InlineKeyboardButton(text="🛑 Закрыть BSOD", callback_data="bsod_stop"),
    )
    builder.row(
        InlineKeyboardButton(text="🐢 Жуткие лаги", callback_data="lag_start"),
        InlineKeyboardButton(text="⚡ Остановить лаги", callback_data="lag_stop"),
    )
    builder.row(
        InlineKeyboardButton(text="🔄 Переворот 180°", callback_data="screen_flip_start"),
        InlineKeyboardButton(text="⬆️ Вернуть экран", callback_data="screen_flip_stop"),
    )
    builder.row(
        InlineKeyboardButton(text="🪟 Обновление Windows", callback_data="update_prank_start"),
        InlineKeyboardButton(text="🛑 Закрыть обновление", callback_data="update_prank_stop"),
    )
    builder.row(
        InlineKeyboardButton(text="🔀 Инверсия мыши", callback_data="mouse_prank_start"),
        InlineKeyboardButton(text="⚡ Обычная мышь", callback_data="mouse_prank_stop"),
    )
    builder.row(
        InlineKeyboardButton(text="🚨 СБРОСИТЬ ВСЁ", callback_data="panic_cancel_all"),
    )
    builder.row(
        InlineKeyboardButton(text="⬅️ Главное меню", callback_data="menu_main"),
    )
    return builder.as_markup()


def get_security_keyboard(input_locked: bool = False) -> InlineKeyboardMarkup:
    """
    Безопасность и блокировка ввода.
    """
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="🔒 Заблокировать ввод (мышь+клава)", callback_data="sys_lock_input"),
    )
    builder.row(
        InlineKeyboardButton(text="🔓 Разблокировать ввод", callback_data="sys_unlock_input"),
    )
    builder.row(
        InlineKeyboardButton(text="🚨 СБРОСИТЬ ВСЁ", callback_data="panic_cancel_all"),
    )
    builder.row(
        InlineKeyboardButton(text="⬅️ Главное меню", callback_data="menu_main"),
    )
    return builder.as_markup()


def get_pc_shutdown_confirm_keyboard() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="🛑 ДА, ВЫКЛЮЧИТЬ ПК", callback_data="sys_shutdown_execute"),
    )
    builder.row(
        InlineKeyboardButton(text="❌ Отмена", callback_data="menu_power"),
    )
    return builder.as_markup()


def get_pc_reboot_confirm_keyboard() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="🔄 ДА, ПЕРЕЗАГРУЗИТЬ", callback_data="sys_reboot_execute"),
    )
    builder.row(
        InlineKeyboardButton(text="❌ Отмена", callback_data="menu_power"),
    )
    return builder.as_markup()


# ----------------- Message Formatters -----------------

def _build_bar(percentage: float, total_blocks: int = 10) -> str:
    """Строит красивый прогресс-бар из кубиков."""
    pct = max(0.0, min(100.0, percentage))
    filled = int(round((pct / 100.0) * total_blocks))
    if pct > 0 and filled == 0:
        filled = 1
    return "🟩" * filled + "⬜" * (total_blocks - filled)


def format_quota_message(
    accounts: List[AccountInfo],
    active_email: Optional[str] = None,
    autorot_enabled: bool = True,
    group_quotas: Optional[Dict[str, Any]] = None,
    models_quota: Optional[Dict[str, Any]] = None,
) -> str:
    """
    Форматирует информативное, чистое и легко воспринимаемое сообщение о квотах
    со 100% реальными данными из Language Server (Gemini и Claude раздельными блоками).
    """
    rot_status = "🟢 *ВКЛЮЧЕНА* (авто-смена при 429)" if autorot_enabled else "🔴 *ВЫКЛЮЧЕНА* (ручной выбор)"
    
    email_display = active_email or "Не определен"
    lines = [
        "📊 *Квоты и лимиты Antigravity*",
        "────────────────────────────",
        f"👤 *Активный аккаунт:* `{email_display}`",
        f"🔁 *Авто-ротация:* {rot_status}\n",
    ]

    # Если есть живые данные квот из RPC
    if group_quotas:
        # 1. Gemini группа
        gemini_group = group_quotas.get("gemini")
        if gemini_group:
            lines.append("🔷 *Google Gemini (Flash & Pro)*")
            if gemini_group.five_hour:
                b5 = gemini_group.five_hour
                bar = _build_bar(b5.percentage)
                reset_text = f"через {b5.time_left_str}" if b5.time_left_seconds and b5.time_left_seconds > 0 else "готов"
                lines.append(f"  • ⏳ *5-часовой лимит:* `{bar}` *{int(b5.percentage)}%*")
                lines.append(f"    └ Сброс: `{reset_text}`")
            if gemini_group.weekly:
                bw = gemini_group.weekly
                bar = _build_bar(bw.percentage)
                reset_text = f"через {bw.time_left_str}" if bw.time_left_seconds and bw.time_left_seconds > 0 else "готов"
                lines.append(f"  • 📅 *Недельный лимит:* `{bar}` *{int(bw.percentage)}%*")
                lines.append(f"    └ Сброс: `{reset_text}`")
            lines.append("")

        # 2. Claude & GPT группа
        claude_group = group_quotas.get("claude_gpt")
        if claude_group:
            lines.append("🔶 *Anthropic Claude & GPT*")
            if claude_group.five_hour:
                b5 = claude_group.five_hour
                bar = _build_bar(b5.percentage)
                reset_text = f"через {b5.time_left_str}" if b5.time_left_seconds and b5.time_left_seconds > 0 else "готов"
                lines.append(f"  • ⏳ *5-часовой лимит:* `{bar}` *{int(b5.percentage)}%*")
                lines.append(f"    └ Сброс: `{reset_text}`")
            if claude_group.weekly:
                bw = claude_group.weekly
                bar = _build_bar(bw.percentage)
                reset_text = f"через {bw.time_left_str}" if bw.time_left_seconds and bw.time_left_seconds > 0 else "готов"
                lines.append(f"  • 📅 *Недельный лимит:* `{bar}` *{int(bw.percentage)}%*")
                lines.append(f"    └ Сброс: `{reset_text}`")
            lines.append("")
    else:
        lines.append("⚠️ *Среда Antigravity выключена или перезапускается.*")
        lines.append("Для опроса актуальных квот включите среду нажатием кнопки ниже.\n")

    # Список аккаунтов в резерве
    if accounts:
        other_accounts = [a for a in accounts if not (active_email and a.email.lower() == active_email.lower())]
        if other_accounts:
            lines.append("👥 *Профили в резерве:*")
            for a in other_accounts:
                in_cool = (str(a.status).lower() == "cooldown") or bool(a.cooldown_until)
                if in_cool:
                    _, time_str = format_cooldown_timer(a.cooldown_until)
                    lines.append(f"  • ⏳ `{a.email}` (сброс {time_str})")
                else:
                    lines.append(f"  • ⚪ `{a.email}` (готов к работе)")

    lines.append("────────────────────────────")
    lines.append("💡 *Для смены профиля нажмите «👥 Аккаунты» ниже.*")
    return "\n".join(lines)
