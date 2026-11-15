"""
Interactive Widget Service for Telegram Bot.
Implements:
1. Compact live-updating inline widgets directly in chat messages.
2. Telegram Bot API 10.4 HTML Widget engine (sendWidget) with automatic fallback.
3. WebApp dashboard integration.
"""
import asyncio
import datetime
import json
import logging
import os
import shutil
from typing import Optional, Tuple, Dict, Any
import aiohttp
import psutil

from aiogram import Bot
from aiogram.types import (
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    WebAppInfo,
    Message,
)
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.exceptions import TelegramBadRequest, TelegramRetryAfter

logger = logging.getLogger(__name__)

# Active background auto-refresh tasks: {(chat_id, message_id): asyncio.Task}
_active_refresh_tasks: Dict[Tuple[int, int], asyncio.Task] = {}


def get_official_widget_html() -> str:
    """Loads compliant single-document HTML widget matching /bots/widgets.md."""
    widget_file = os.path.join(
        os.path.dirname(os.path.dirname(__file__)),
        "widgets",
        "pc_controller_widget.html"
    )
    if os.path.exists(widget_file):
        with open(widget_file, "r", encoding="utf-8") as f:
            return f.read()
    return "<div><h3>Antigravity</h3></div>"


async def get_widget_chat_data(discovery_service=None, account_manager=None) -> str:
    """Builds chat_data JSON payload (< 1024 bytes) for TelegramWidget state."""
    cpu_pct = psutil.cpu_percent(interval=None)
    vm = psutil.virtual_memory()

    ag_status = "Offline"
    if discovery_service:
        try:
            inst = await discovery_service.get_instance()
            if inst:
                ag_status = f"Online :{inst.port}"
        except Exception:
            pass

    active_email = "None"
    if account_manager:
        try:
            acc = account_manager.get_active_account()
            if acc:
                active_email = acc.email
        except Exception:
            pass

    payload = {
        "cpu": round(cpu_pct, 1),
        "ram": round(vm.percent, 1),
        "status": ag_status,
        "email": active_email,
        "quota": "Active"
    }
    return json.dumps(payload, ensure_ascii=False)


def render_ascii_bar(percent: float, length: int = 10) -> str:
    """Renders high-contrast clean ASCII progress bar."""
    filled = int(round((percent / 100.0) * length))
    filled = max(0, min(length, filled))
    return "█" * filled + "░" * (length - filled)


async def build_compact_widget_text(
    discovery_service=None,
    account_manager=None,
    auto_refresh_active: bool = False
) -> str:
    """
    Builds structured, high-contrast text layout for the inline widget.
    Strictly follows Swiss Clean UI, anti-overlap guards, and zero AI-slop.
    """
    # 1. System Metrics via psutil
    cpu_pct = psutil.cpu_percent(interval=None)
    cpu_bar = render_ascii_bar(cpu_pct, length=10)

    vm = psutil.virtual_memory()
    ram_pct = vm.percent
    ram_bar = render_ascii_bar(ram_pct, length=10)
    ram_used_gb = vm.used / (1024 ** 3)
    ram_total_gb = vm.total / (1024 ** 3)

    disk_target = "F:\\" if os.path.exists("F:\\") else "C:\\"
    try:
        du = shutil.disk_usage(disk_target)
        disk_pct = ((du.total - du.free) / du.total) * 100
        disk_free_gb = du.free / (1024 ** 3)
        disk_bar = render_ascii_bar(disk_pct, length=10)
    except Exception:
        disk_pct = 0.0
        disk_free_gb = 0.0
        disk_bar = render_ascii_bar(0.0)

    # 2. Antigravity State
    ag_running = False
    ag_pid = 0
    ag_port = 0
    if discovery_service:
        try:
            inst = await discovery_service.get_instance()
            if inst:
                ag_running = True
                ag_pid = inst.pid
                ag_port = inst.port
        except Exception as ex:
            logger.debug("Discovery check error in widget: %s", ex)

    ag_status_str = f"🟢 ОНЛАЙН (PID: {ag_pid}, :{ag_port})" if ag_running else "🔴 ВЫКЛЮЧЕН"

    # 3. Account & Quota Info
    active_email = "Не определен"
    autorot_str = "🟢 ВКЛ"
    if account_manager:
        try:
            active_acc = account_manager.get_active_account()
            if active_acc:
                active_email = active_acc.email
            autorot_str = "🟢 ВКЛ" if account_manager.is_auto_rotate_enabled() else "⚪ ВЫКЛ"
        except Exception as ex:
            logger.debug("Account check error in widget: %s", ex)

    # 4. Timestamp
    now_str = datetime.datetime.now().strftime("%H:%M:%S")
    auto_mode_badge = "[🟢 2s Live]" if auto_refresh_active else "[⚪ Ручной]"

    lines = [
        "🖥️ *СИСТЕМНЫЙ ИНТЕРАКТИВНЫЙ ПУЛЬТ*",
        "```text",
        f"CPU:  [{cpu_bar}] {cpu_pct:4.1f}%",
        f"RAM:  [{ram_bar}] {ram_pct:4.1f}% ({ram_used_gb:.1f}/{ram_total_gb:.1f} GB)",
        f"DISK: [{disk_bar}] {disk_pct:4.1f}% ({disk_free_gb:.0f} GB свободно)",
        "--------------------------------------",
        f"Antigravity: {ag_status_str}",
        f"Аккаунт:     {active_email}",
        f"Авто-ротация: {autorot_str}",
        "```",
        f"⏱ _Обновлено: {now_str} • Режим: {auto_mode_badge}_"
    ]
    return "\n".join(lines)


def get_widget_keyboard(
    auto_refresh_active: bool = False,
    webapp_url: Optional[str] = None
) -> InlineKeyboardMarkup:
    """
    Constructs high-speed inline interactive control keyboard.
    """
    builder = InlineKeyboardBuilder()

    # Row 1: Instant live refresh & Auto-refresh toggle
    auto_btn_text = "⏹ Авто-live: СТОП" if auto_refresh_active else "⏱ Авто-live: ВКЛ"
    builder.row(
        InlineKeyboardButton(text="🔄 Обновить", callback_data="widget_refresh"),
        InlineKeyboardButton(text=auto_btn_text, callback_data="widget_toggle_auto"),
    )

    # Row 2: Screenshot & Account switch
    builder.row(
        InlineKeyboardButton(text="📸 Скриншот", callback_data="widget_screenshot"),
        InlineKeyboardButton(text="⚡ Сменить аккаунт", callback_data="acc:list:"),
    )

    # Row 3: WebApp Dashboard button (if configured)
    if webapp_url:
        builder.row(
            InlineKeyboardButton(
                text="🖥️ Открыть WebApp-виджет",
                web_app=WebAppInfo(url=webapp_url)
            )
        )

    # Row 4: Back to menu
    builder.row(
        InlineKeyboardButton(text="◀️ В главное меню", callback_data="menu_main"),
    )

    return builder.as_markup()


async def try_send_html_widget(
    bot: Bot,
    chat_id: int,
    html_content: Optional[str] = None,
    chat_data: Optional[str] = None
) -> Tuple[bool, str]:
    """
    Attempts to send Bot API 10.4 HTML widget via sendWidget method.
    Complies with /bots/widgets.md specifications.
    Returns (True, "OK") if delivered, or (False, error_reason) on restriction.
    """
    if not html_content:
        html_content = get_official_widget_html()

    url = f"https://api.telegram.org/bot{bot.token}/sendWidget"
    payload = {
        "chat_id": chat_id,
        "html": html_content,
        "allow_queries": True,
        "width": 0,
        "height": 0
    }
    if chat_data:
        payload["chat_data"] = chat_data

    try:
        from src.bot.proxy import resolve_telegram_proxy
        proxy_url = resolve_telegram_proxy()
        connector = None
        if proxy_url and proxy_url.startswith("socks5://"):
            from aiohttp_socks import ProxyConnector
            connector = ProxyConnector.from_url(proxy_url)

        async with aiohttp.ClientSession(connector=connector) as session:
            async with session.post(url, json=payload, timeout=5) as resp:
                data = await resp.json()
                if data.get("ok"):
                    return True, "Widget delivered"
                err = data.get("description", "Unknown error")
                return False, err
    except Exception as ex:
        logger.warning("try_send_html_widget error: %s", ex)
        return False, str(ex)


async def edit_message_widget_data(
    bot: Bot,
    chat_id: int,
    message_id: int,
    chat_data: str
) -> Tuple[bool, str]:
    """
    Updates the chat state of a sent widget via editMessageWidgetData.
    Triggers chatDataChanged event inside the widget without reloading.
    """
    url = f"https://api.telegram.org/bot{bot.token}/editMessageWidgetData"
    payload = {
        "chat_id": chat_id,
        "message_id": message_id,
        "chat_data": chat_data
    }
    try:
        from src.bot.proxy import resolve_telegram_proxy
        proxy_url = resolve_telegram_proxy()
        connector = None
        if proxy_url and proxy_url.startswith("socks5://"):
            from aiohttp_socks import ProxyConnector
            connector = ProxyConnector.from_url(proxy_url)

        async with aiohttp.ClientSession(connector=connector) as session:
            async with session.post(url, json=payload, timeout=5) as resp:
                data = await resp.json()
                if data.get("ok"):
                    return True, "Widget data updated"
                return False, data.get("description", "Error")
    except Exception as ex:
        return False, str(ex)


async def start_auto_refresh(
    bot: Bot,
    chat_id: int,
    message_id: int,
    discovery_service,
    account_manager,
    webapp_url: Optional[str] = None,
    max_cycles: int = 30
):
    """
    Background worker that updates the widget message in-place every 2.5s.
    Auto-terminates after max_cycles or when cancelled.
    """
    key = (chat_id, message_id)

    async def _loop():
        cycles = 0
        try:
            while cycles < max_cycles:
                await asyncio.sleep(2.5)
                cycles += 1
                try:
                    text = await build_compact_widget_text(
                        discovery_service=discovery_service,
                        account_manager=account_manager,
                        auto_refresh_active=True
                    )
                    kb = get_widget_keyboard(auto_refresh_active=True, webapp_url=webapp_url)
                    await bot.edit_message_text(
                        chat_id=chat_id,
                        message_id=message_id,
                        text=text,
                        reply_markup=kb,
                        parse_mode="Markdown"
                    )
                except TelegramRetryAfter as tra:
                    await asyncio.sleep(tra.retry_after)
                except TelegramBadRequest as tbr:
                    if "message is not modified" in str(tbr).lower():
                        continue
                    logger.debug("Widget auto-refresh bad request: %s", tbr)
                    break
                except Exception as ex:
                    logger.debug("Widget auto-refresh cycle error: %s", ex)
                    break
        finally:
            _active_refresh_tasks.pop(key, None)
            # Revert button to stopped state
            try:
                text = await build_compact_widget_text(
                    discovery_service=discovery_service,
                    account_manager=account_manager,
                    auto_refresh_active=False
                )
                kb = get_widget_keyboard(auto_refresh_active=False, webapp_url=webapp_url)
                await bot.edit_message_text(
                    chat_id=chat_id,
                    message_id=message_id,
                    text=text,
                    reply_markup=kb,
                    parse_mode="Markdown"
                )
            except Exception:
                pass

    # Cancel previous task for this message if exists
    stop_auto_refresh(chat_id, message_id)

    task = asyncio.create_task(_loop())
    _active_refresh_tasks[key] = task
    return task


def stop_auto_refresh(chat_id: int, message_id: int) -> bool:
    """Cancels active auto-refresh task for the specified message."""
    key = (chat_id, message_id)
    task = _active_refresh_tasks.pop(key, None)
    if task and not task.done():
        task.cancel()
        return True
    return False


def is_auto_refresh_running(chat_id: int, message_id: int) -> bool:
    """Checks if auto-refresh is active for the message."""
    task = _active_refresh_tasks.get((chat_id, message_id))
    return task is not None and not task.done()
