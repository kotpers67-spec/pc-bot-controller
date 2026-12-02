\
\
\
\
\
\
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
_active_refresh_tasks: Dict[Tuple[int, int], asyncio.Task] = {}
_widget_api_allowed: Optional[bool] = None
def get_official_widget_html() -> str:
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
            acc = await account_manager.get_active_account()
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
    filled = int(round((percent / 100.0) * length))
    filled = max(0, min(length, filled))
    return "█" * filled + "░" * (length - filled)
async def build_compact_widget_text(
    discovery_service=None,
    account_manager=None,
    auto_refresh_active: bool = False
) -> str:
\
\
\
    cpu_pct = psutil.cpu_percent(interval=None)
    cpu_bar = render_ascii_bar(cpu_pct, length=10)
    vm = psutil.virtual_memory()
    ram_pct = vm.percent
    ram_bar = render_ascii_bar(ram_pct, length=10)
    ram_used_gb = vm.used / (1024 ** 3)
    ram_total_gb = vm.total / (1024 ** 3)
    disk_target = next((d for d in ("I:\\", "H:\\", "F:\\") if os.path.exists(d)), "C:\\")
    try:
        du = shutil.disk_usage(disk_target)
        disk_pct = ((du.total - du.free) / du.total) * 100
        disk_free_gb = du.free / (1024 ** 3)
        disk_bar = render_ascii_bar(disk_pct, length=10)
    except Exception:
        disk_pct = 0.0
        disk_free_gb = 0.0
        disk_bar = render_ascii_bar(0.0)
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
    active_email = "Не определен"
    autorot_str = "🟢 ВКЛ"
    if account_manager:
        try:
            active_acc = await account_manager.get_active_account()
            if active_acc:
                active_email = active_acc.email
            autorot_str = "🟢 ВКЛ" if account_manager.is_auto_rotation_enabled() else "⚪ ВЫКЛ"
        except Exception as ex:
            logger.debug("Account check error in widget: %s", ex)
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
\
\
    builder = InlineKeyboardBuilder()
    auto_btn_text = "⏹ Авто-live: СТОП" if auto_refresh_active else "⏱ Авто-live: ВКЛ"
    builder.row(
        InlineKeyboardButton(text="🔄 Обновить", callback_data="widget_refresh"),
        InlineKeyboardButton(text=auto_btn_text, callback_data="widget_toggle_auto"),
    )
    builder.row(
        InlineKeyboardButton(text="📸 Скриншот", callback_data="widget_screenshot"),
        InlineKeyboardButton(text="⚡ Сменить аккаунт", callback_data="acc:list:"),
    )
    if webapp_url:
        builder.row(
            InlineKeyboardButton(
                text="🖥️ Открыть WebApp-виджет",
                web_app=WebAppInfo(url=webapp_url)
            )
        )
    builder.row(
        InlineKeyboardButton(text="◀️ В главное меню", callback_data="menu_main"),
    )
    return builder.as_markup()
async def _post_bot_api(bot: Bot, method: str, payload: Dict[str, Any], timeout: float = 10.0) -> Dict[str, Any]:
    api = getattr(bot.session, "api", None)
    if api is not None:
        url = api.base.format(token=bot.token, method=method)
    else:
        url = f"https://api.telegram.org/bot{bot.token}/{method}"
    session = await bot.session.create_session()
    async with session.post(url, json=payload, timeout=aiohttp.ClientTimeout(total=timeout)) as resp:
        return await resp.json()
async def try_send_html_widget(
    bot: Bot,
    chat_id: int,
    html_content: Optional[str] = None,
    chat_data: Optional[str] = None,
    caption: str = "🖥️ Интерактивный пульт Antigravity",
) -> Tuple[bool, str]:
\
\
\
\
    global _widget_api_allowed
    if _widget_api_allowed is False:
        return False, "INPUT_MEDIA_WIDGET_NOT_ALLOWED (cached)"
    if not html_content:
        html_content = get_official_widget_html()
    payload: Dict[str, Any] = {
        "chat_id": chat_id,
        "html": html_content,
        "caption": caption,
        "allow_queries": True,
    }
    if chat_data:
        payload["chat_data"] = chat_data
    try:
        data = await _post_bot_api(bot, "sendWidget", payload, timeout=3.0)
        if data.get("ok"):
            _widget_api_allowed = True
            return True, "Widget delivered"
        err = data.get("description", "Unknown error")
        if "INPUT_MEDIA_WIDGET_NOT_ALLOWED" in err:
            _widget_api_allowed = False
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
\
\
\
    payload = {
        "chat_id": chat_id,
        "message_id": message_id,
        "chat_data": chat_data
    }
    try:
        data = await _post_bot_api(bot, "editMessageWidgetData", payload)
        if data.get("ok"):
            return True, "Widget data updated"
        return False, data.get("description", "Error")
    except Exception as ex:
        return False, str(ex)
async def answer_widget_query(
    bot: Bot,
    widget_query_id: str,
    data: Optional[str] = None,
) -> Tuple[bool, str]:
    payload: Dict[str, Any] = {"widget_query_id": widget_query_id}
    if data is not None:
        payload["data"] = data[:1024]
    try:
        res = await _post_bot_api(bot, "answerWidgetQuery", payload)
        if res.get("ok"):
            return True, "OK"
        return False, res.get("description", "Error")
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
\
\
\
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
    stop_auto_refresh(chat_id, message_id)
    task = asyncio.create_task(_loop())
    _active_refresh_tasks[key] = task
    return task
def stop_auto_refresh(chat_id: int, message_id: int) -> bool:
    key = (chat_id, message_id)
    task = _active_refresh_tasks.pop(key, None)
    if task and not task.done():
        task.cancel()
        return True
    return False
def is_auto_refresh_running(chat_id: int, message_id: int) -> bool:
    task = _active_refresh_tasks.get((chat_id, message_id))
    return task is not None and not task.done()
