\
\
\
\
import asyncio
import io
import logging
from typing import Optional
from aiogram import Router, F
from aiogram.types import Message, CallbackQuery, BufferedInputFile
from aiogram.filters import Command, CommandStart
from src.core.config import settings
from src.core.antigravity_client import AntigravityClient
from src.core.process_manager import AntigravityProcessManager, ProcessStatus
from src.core.opencode_process_manager import OpenCodeProcessManager, OpenCodeStatus
from src.core.account_manager import AccountManager
from src.core.discovery import AntigravityDiscovery
from src.services.widget_service import (
    build_compact_widget_text,
    get_widget_keyboard,
    get_widget_chat_data,
    try_send_html_widget,
    edit_message_widget_data,
    answer_widget_query,
    start_auto_refresh,
    stop_auto_refresh,
    is_auto_refresh_running,
)
from src.services import (
    system_service,
    screen_service,
    vpn_service,
    panic_service,
    bsod_service,
    lag_service,
    light_service,
    openrgb_service,
    mouse_prank_service,
    screen_flip_service,
    update_prank_service,
)
from src.bot.keyboards import (
    get_main_reply_keyboard,
    get_main_menu_keyboard,
    get_antigravity_keyboard,
    get_power_confirm_keyboard,
    get_autorotate_keyboard,
    get_accounts_keyboard,
    get_quota_keyboard,
    get_light_keyboard,
    get_opencode_keyboard,
    get_pc_power_keyboard,
    get_audio_keyboard,
    get_vpn_keyboard,
    get_prank_keyboard,
    get_security_keyboard,
    get_pc_shutdown_confirm_keyboard,
    get_pc_reboot_confirm_keyboard,
    format_quota_message,
    PowerCallback,
    AutoRotCallback,
    AccountCallback,
    QuotaCallback,
)
logger = logging.getLogger(__name__)
router = Router(name="main_router")
_process_manager: Optional[AntigravityProcessManager] = None
_account_manager: Optional[AccountManager] = None
_antigravity_client: Optional[AntigravityClient] = None
_opencode_manager: Optional[OpenCodeProcessManager] = None
_action_lock = asyncio.Lock()
_process_manager_instance = _process_manager
_account_manager_instance = _account_manager
_client_instance = _antigravity_client
def get_process_manager() -> AntigravityProcessManager:
    global _process_manager
    if _process_manager is None:
        _process_manager = AntigravityProcessManager()
    return _process_manager
def get_opencode_manager() -> OpenCodeProcessManager:
    global _opencode_manager
    if _opencode_manager is None:
        _opencode_manager = OpenCodeProcessManager()
    return _opencode_manager
def get_account_manager() -> AccountManager:
    global _account_manager
    if _account_manager is None:
        _account_manager = AccountManager()
    return _account_manager
_discovery: Optional[AntigravityDiscovery] = None
def get_discovery() -> AntigravityDiscovery:
    global _discovery
    if _discovery is None:
        _discovery = AntigravityDiscovery()
    return _discovery
def get_client() -> AntigravityClient:
    global _antigravity_client
    if _antigravity_client is None:
        _antigravity_client = AntigravityClient()
    return _antigravity_client
async def _safe_cb_answer(cb: CallbackQuery, text: Optional[str] = None, show_alert: bool = False):
    try:
        await cb.answer(text, show_alert=show_alert)
    except Exception:
        pass
async def _safe_edit_text(cb: CallbackQuery, text: str, reply_markup=None):
    try:
        if cb.message:
            await cb.message.edit_text(text, parse_mode="Markdown", reply_markup=reply_markup)
    except Exception as e:
        if "is not modified" not in str(e).lower():
            logger.debug("safe_edit_text error: %s", e)
@router.message(CommandStart())
@router.message(Command("help"))
@router.message(Command("menu"))
@router.callback_query(F.data == "menu_main")
async def cmd_start(event: Message | CallbackQuery):
    text = (
        "🖥️ *Центр управления ПК и Antigravity*\n\n"
        "🔹 *Antigravity:*\n"
        "• Включение и чистое выключение среды\n"
        "• Мониторинг квот Gemini и Claude в реальном времени\n"
        "• Быстрое переключение Google-аккаунтов в 1 клик\n"
        "• Управление авто-ротацией при лимитах (429)\n\n"
        "🔹 *Компьютер:*\n"
        "• Статус системы, скриншот монитора, звук, дисплей и питание\n"
        "• Переключение VPN (Amnezia / Happ), безопасность и сброс\n\n"
        "Выберите раздел меню:"
    )
    if isinstance(event, CallbackQuery):
        await event.answer()
        await _safe_edit_text(event, text, reply_markup=get_main_menu_keyboard())
        try:
            if event.message:
                await event.message.answer("⌨️ Меню быстрого доступа обновлено:", reply_markup=get_main_reply_keyboard())
        except Exception:
            pass
    else:
        await event.answer(text, parse_mode="Markdown", reply_markup=get_main_reply_keyboard())
        await event.answer("📌 *Интерактивное меню:*", parse_mode="Markdown", reply_markup=get_main_menu_keyboard())
@router.message(Command("antigravity"))
@router.message(F.text == "🚀 Antigravity")
@router.callback_query(F.data == "menu_antigravity")
async def show_antigravity_menu(event: Message | CallbackQuery):
    proc_mgr = get_process_manager()
    status_info = await proc_mgr.get_status()
    state_badge = "🟢 ЗАПУЩЕН" if status_info.is_running else "🔴 ОСТАНОВЛЕН"
    pid_str = f"`{status_info.main_pid}`" if status_info.main_pid else "—"
    port_str = f"`{status_info.rpc_port}`" if status_info.rpc_port else "—"
    text = (
        "🚀 *Управление средой Antigravity*\n\n"
        f"• Состояние: {state_badge}\n"
        f"• Главный PID: {pid_str}\n"
        f"• ConnectRPC порт: {port_str}\n"
        f"• Каталог: `{settings.default_workspace}`\n\n"
        "Выберите действие:"
    )
    kb = get_antigravity_keyboard(is_running=status_info.is_running)
    if isinstance(event, CallbackQuery):
        await event.answer()
        await _safe_edit_text(event, text, reply_markup=kb)
    else:
        await event.answer(text, parse_mode="Markdown", reply_markup=kb)
@router.message(Command("opencode"))
@router.message(F.text == "🤖 OpenCode")
@router.callback_query(F.data == "menu_opencode")
async def show_opencode_menu(event: Message | CallbackQuery):
    if isinstance(event, CallbackQuery):
        await _safe_cb_answer(event, "🤖 OpenCode")
    await show_opencode_status(event)
def _format_opencode_status(info) -> str:
    badges = {
        OpenCodeStatus.RUNNING: "🟢 Работает",
        OpenCodeStatus.STARTING: "🟡 Запускается",
        OpenCodeStatus.STOPPING: "🟠 Останавливается",
        OpenCodeStatus.STOPPED: "🔴 Выключен",
    }
    state_badge = badges.get(info.status, str(info.status))
    lines = [
        "🤖 *OpenCode*",
        "",
        f"• Состояние: {state_badge}",
    ]
    if info.main_pid:
        lines.append(f"• Главный PID: `{info.main_pid}`")
    if info.process_count:
        lines.append(f"• Процессов: `{info.process_count}`")
    if info.exe_path:
        lines.append(f"• Путь: `{info.exe_path}`")
    elif not info.installed:
        lines.append("• ⚠️ Приложение не найдено на диске")
    lines.append("")
    lines.append("Выберите действие:")
    return "\n".join(lines)
async def show_opencode_status(event: Message | CallbackQuery):
    from src.bot.keyboards import get_opencode_keyboard
    opencode_mgr = get_opencode_manager()
    info = await opencode_mgr.get_status()
    text = _format_opencode_status(info)
    kb = get_opencode_keyboard(is_running=info.is_running)
    if isinstance(event, CallbackQuery):
        await _safe_edit_text(event, text, reply_markup=kb)
    else:
        await event.answer(text, parse_mode="Markdown", reply_markup=kb)
@router.callback_query(F.data == "opencode:launch")
async def handle_opencode_launch(cb: CallbackQuery):
    await _safe_cb_answer(cb, "▶️ Запускаю OpenCode...", show_alert=False)
    async with _action_lock:
        opencode_mgr = get_opencode_manager()
        info = await opencode_mgr.launch(timeout_sec=30.0)
        if info.is_running:
            text = "✅ *OpenCode запущен.*\n\n" + _format_opencode_status(info)
            await _safe_edit_text(cb, text, reply_markup=get_opencode_keyboard(is_running=True))
        else:
            text = (
                "❌ *Не удалось запустить OpenCode.*\n\n"
                + _format_opencode_status(info)
            )
            await _safe_edit_text(cb, text, reply_markup=get_opencode_keyboard(is_running=False))
@router.callback_query(F.data == "opencode:stop")
async def handle_opencode_stop(cb: CallbackQuery):
    await _safe_cb_answer(cb, "⏹️ Останавливаю OpenCode...", show_alert=False)
    async with _action_lock:
        opencode_mgr = get_opencode_manager()
        stopped = await opencode_mgr.stop(graceful_timeout=5.0, force=True)
        info = await opencode_mgr.get_status()
        if stopped:
            text = "🛑 *OpenCode выключен.*\n\n" + _format_opencode_status(info)
        else:
            text = "⚠️ *OpenCode ещё завершается.*\n\n" + _format_opencode_status(info)
        await _safe_edit_text(
            cb,
            text,
            reply_markup=get_opencode_keyboard(is_running=info.is_running),
        )
@router.callback_query(F.data == "opencode:restart")
async def handle_opencode_restart(cb: CallbackQuery):
    await _safe_cb_answer(cb, "🔄 Перезапускаю OpenCode...", show_alert=False)
    async with _action_lock:
        opencode_mgr = get_opencode_manager()
        info = await opencode_mgr.restart(timeout_sec=60.0)
        if info.is_running:
            text = "✅ *OpenCode перезапущен.*\n\n" + _format_opencode_status(info)
        else:
            text = "❌ *Не удалось перезапустить OpenCode.*\n\n" + _format_opencode_status(info)
        await _safe_edit_text(
            cb,
            text,
            reply_markup=get_opencode_keyboard(is_running=info.is_running),
        )
@router.callback_query(F.data == "opencode:status")
async def handle_opencode_status_callback(cb: CallbackQuery):
    await _safe_cb_answer(cb, "🔄 Обновляю статус")
    await show_opencode_status(cb)
@router.message(Command("launch"))
@router.callback_query(PowerCallback.filter(F.action == "launch"))
async def handle_launch(event: Message | CallbackQuery):
    if isinstance(event, CallbackQuery):
        await _safe_cb_answer(event, "🚀 Запускаю Antigravity...", show_alert=False)
        msg = event.message
    else:
        msg = await event.answer("🚀 *Запускаю Antigravity на ПК...*", parse_mode="Markdown")
    async with _action_lock:
        proc_mgr = get_process_manager()
        info = await proc_mgr.launch(timeout_sec=30.0)
        if info.is_running:
            res_text = (
                "✅ *Antigravity успешно запущен!*\n\n"
                f"• PID: `{info.main_pid}`\n"
                f"• ConnectRPC порт: `{info.rpc_port}`\n"
                "Среда полностью готова к работе."
            )
            kb = get_antigravity_keyboard(is_running=True)
        else:
            res_text = (
                "❌ *Не удалось запустить Antigravity.*\n"
                "Проверьте, установлено ли приложение на компьютере."
            )
            kb = get_antigravity_keyboard(is_running=False)
        if msg:
            try:
                await msg.edit_text(res_text, parse_mode="Markdown", reply_markup=kb)
            except Exception as e:
                if "is not modified" not in str(e).lower():
                    logger.debug("handle_launch edit_text error: %s", e)
@router.message(Command("stop"))
@router.callback_query(PowerCallback.filter(F.action == "stop"))
async def handle_stop_prompt(event: Message | CallbackQuery):
    text = (
        "⚠️ *Остановка Antigravity*\n\n"
        "Вы действительно хотите остановить все процессы Antigravity на ПК?"
    )
    kb = get_power_confirm_keyboard()
    if isinstance(event, CallbackQuery):
        await event.answer()
        await _safe_edit_text(event, text, reply_markup=kb)
    else:
        await event.answer(text, parse_mode="Markdown", reply_markup=kb)
@router.callback_query(PowerCallback.filter(F.action == "confirm_stop"))
async def handle_stop_confirmed(cb: CallbackQuery):
    await _safe_cb_answer(cb, "🛑 Останавливаю процессы...", show_alert=False)
    async with _action_lock:
        proc_mgr = get_process_manager()
        stopped = await proc_mgr.stop(graceful_timeout=5.0, force=True)
        if stopped:
            text = (
                "🛑 *Среда Antigravity полностью остановлена.*\n"
                "Все фоновые процессы и сетевые порты освобождены."
            )
        else:
            text = "⚠️ *Не удалось завершить некоторые процессы Antigravity.*"
        await _safe_edit_text(cb, text, reply_markup=get_antigravity_keyboard(is_running=False))
@router.callback_query(PowerCallback.filter(F.action == "restart"))
async def handle_restart(cb: CallbackQuery):
    await _safe_cb_answer(cb, "🔄 Перезапускаю Antigravity...", show_alert=False)
    async with _action_lock:
        proc_mgr = get_process_manager()
        await proc_mgr.stop(graceful_timeout=4.0, force=True)
        await asyncio.sleep(2)
        info = await proc_mgr.launch(timeout_sec=30.0)
        if info.is_running:
            text = (
                "✅ *Antigravity успешно перезапущен!*\n\n"
                f"• PID: `{info.main_pid}`\n"
                f"• ConnectRPC порт: `{info.rpc_port}`"
            )
            kb = get_antigravity_keyboard(is_running=True)
        else:
            text = "⚠️ *Ошибка перезапуска Antigravity.*"
            kb = get_antigravity_keyboard(is_running=False)
        await _safe_edit_text(cb, text, reply_markup=kb)
@router.message(Command("quota"))
@router.message(Command("limits"))
@router.message(F.text == "📈 Квоты и лимиты")
@router.callback_query(QuotaCallback.filter())
@router.callback_query(F.data == "quota:view")
async def show_quotas(event: Message | CallbackQuery):
    if isinstance(event, CallbackQuery):
        await event.answer("Обновляю квоты...")
    account_mgr = get_account_manager()
    client = get_client()
    accounts = await account_mgr.list_accounts()
    active_acc = await account_mgr.get_active_account()
    active_email = active_acc.email if active_acc else None
    autorot_enabled = account_mgr.is_auto_rotation_enabled()
    group_quotas = None
    try:
        group_quotas = await client.get_parsed_quota_summary()
    except Exception as e:
        logger.debug("Quota query error: %s", e)
    text = format_quota_message(
        accounts=accounts,
        active_email=active_email,
        autorot_enabled=autorot_enabled,
        group_quotas=group_quotas,
    )
    kb = get_quota_keyboard(autorot_enabled=autorot_enabled)
    if isinstance(event, CallbackQuery):
        await _safe_edit_text(event, text, reply_markup=kb)
    else:
        await event.answer(text, parse_mode="Markdown", reply_markup=kb)
@router.message(Command("accounts"))
@router.message(F.text == "👥 Аккаунты")
@router.callback_query(AccountCallback.filter(F.action == "list"))
@router.callback_query(AccountCallback.filter(F.action == "refresh"))
@router.callback_query(F.data == "acc:list:")
async def show_accounts(event: Message | CallbackQuery):
    if isinstance(event, CallbackQuery):
        await event.answer()
    account_mgr = get_account_manager()
    try:
        accounts = await account_mgr.list_accounts()
        active_acc = await account_mgr.get_active_account()
    except Exception as e:
        logger.error("Error loading accounts in show_accounts: %s", e, exc_info=True)
        err_text = f"❌ Ошибка загрузки аккаунтов:\n`{e}`"
        if isinstance(event, CallbackQuery):
            await _safe_edit_text(event, err_text, reply_markup=get_main_menu_keyboard())
        else:
            await event.answer(err_text, parse_mode="Markdown")
        return
    active_email = active_acc.email if active_acc else None
    autorot_enabled = account_mgr.is_auto_rotation_enabled()
    text = (
        "👥 *Управление Google-аккаунтами*\n\n"
        "Нажмите на аккаунт для переключения:\n"
        "• `✅` — активный профиль\n"
        "• `⚪` — резервный (готов)\n"
        "• `⏳` — в кулдауне (лимит)"
    )
    kb = get_accounts_keyboard(accounts, active_email=active_email, autorot_enabled=autorot_enabled)
    if isinstance(event, CallbackQuery):
        await _safe_edit_text(event, text, reply_markup=kb)
    else:
        await event.answer(text, parse_mode="Markdown", reply_markup=kb)
@router.callback_query(AccountCallback.filter(F.action == "select"))
async def handle_account_select(cb: CallbackQuery, callback_data: AccountCallback):
    try:
        await cb.answer("⏳ Переключаю аккаунт...")
    except Exception:
        pass
    async with _action_lock:
        account_mgr = get_account_manager()
        accounts = await account_mgr.list_accounts()
        target_acc = None
        target_id = callback_data.account_id
        if target_id.startswith("idx_"):
            try:
                idx = int(target_id.split("_")[1])
                if 0 <= idx < len(accounts):
                    target_acc = accounts[idx]
            except Exception:
                pass
        else:
            target_acc = next((a for a in accounts if a.email == target_id or a.id == target_id), None)
        if not target_acc:
            if cb.message:
                await cb.message.answer("❌ Аккаунт не найден.")
            return
        switched = await account_mgr.switch_account(target_acc.email)
        if switched:
            discovery = get_discovery()
            if hasattr(discovery, "_cached_instance"):
                discovery._cached_instance = None
            client = get_client()
            if hasattr(client, "discovery") and hasattr(client.discovery, "_cached_instance"):
                client.discovery._cached_instance = None
            if cb.message:
                await cb.message.answer(
                    f"✅ *Активный аккаунт изменен:*\n`{target_acc.email}`",
                    parse_mode="Markdown",
                )
        else:
            err_detail = f"\nПричина: `{account_mgr.last_error}`" if account_mgr.last_error else ""
            if cb.message:
                await cb.message.answer(
                    f"❌ Не удалось переключить на `{target_acc.email}`.{err_detail}",
                    parse_mode="Markdown",
                )
        accounts = await account_mgr.list_accounts()
        active_acc = await account_mgr.get_active_account()
        active_email = active_acc.email if active_acc else None
        autorot_enabled = account_mgr.is_auto_rotation_enabled()
        await _safe_edit_text(
            cb,
            "👥 *Список аккаунтов обновлен:*",
            reply_markup=get_accounts_keyboard(accounts, active_email=active_email, autorot_enabled=autorot_enabled),
        )
cb_account = handle_account_select
@router.callback_query(AccountCallback.filter(F.action == "capture"))
async def handle_account_capture(cb: CallbackQuery):
    account_mgr = get_account_manager()
    res = await account_mgr.capture_active_account()
    if res:
        acc, is_new = res
        note = f"📥 Захвачен новый аккаунт: {acc.email}" if is_new else f"🔄 Обновлён токен: {acc.email}"
        await cb.answer(note, show_alert=False)
    else:
        await cb.answer("⚠️ Не найден активный токен Antigravity (gemini:antigravity)", show_alert=True)
    accounts = await account_mgr.list_accounts()
    active_acc = await account_mgr.get_active_account()
    active_email = active_acc.email if active_acc else None
    autorot_enabled = account_mgr.is_auto_rotation_enabled()
    await _safe_edit_text(
        cb,
        "👥 *Список аккаунтов обновлён:*",
        reply_markup=get_accounts_keyboard(accounts, active_email=active_email, autorot_enabled=autorot_enabled),
    )
@router.message(Command("autorotate"))
@router.message(F.text == "🔁 Авто-ротация")
@router.callback_query(AutoRotCallback.filter(F.action == "toggle"))
@router.callback_query(F.data == "autorot:toggle")
async def toggle_autorotation(event: Message | CallbackQuery):
    account_mgr = get_account_manager()
    current = account_mgr.is_auto_rotation_enabled()
    new_state = not current
    account_mgr.set_auto_rotation(new_state)
    if isinstance(event, CallbackQuery):
        await event.answer(f"Авто-ротация: {'ВКЛ' if new_state else 'ВЫКЛ'}")
    status_badge = "🟢 *ВКЛЮЧЕНА*" if new_state else "🔴 *ВЫКЛЮЧЕНА*"
    desc = (
        "При исчерпании лимита (HTTP 429) бот автоматически переключит аккаунт на резервный."
        if new_state
        else "Авто-ротация выключена. При лимите 429 бот пришлет алерт для ручного выбора."
    )
    text = (
        "🔁 *Автоматическая ротация аккаунтов*\n\n"
        f"• Состояние: {status_badge}\n\n"
        f"{desc}"
    )
    kb = get_autorotate_keyboard(new_state)
    if isinstance(event, CallbackQuery):
        await _safe_edit_text(event, text, reply_markup=kb)
    else:
        await event.answer(text, parse_mode="Markdown", reply_markup=kb)
@router.message(Command("widget"))
@router.message(F.text == "📊 Интерактивный виджет")
@router.callback_query(F.data == "menu_widget")
async def cmd_interactive_widget(event: Message | CallbackQuery):
    if isinstance(event, CallbackQuery):
        await _safe_cb_answer(event)
    discovery = get_discovery()
    acc_mgr = get_account_manager()
    webapp_url = getattr(settings, "telegram_webapp_url", None)
    chat_id = event.message.chat.id if isinstance(event, CallbackQuery) and event.message else (event.chat.id if isinstance(event, Message) else None)
    bot_obj = event.bot
    if chat_id and bot_obj:
        chat_data = await get_widget_chat_data(discovery_service=discovery, account_manager=acc_mgr)
        ok, err = await try_send_html_widget(bot_obj, chat_id, chat_data=chat_data)
        if ok:
            return
        logger.info("sendWidget fallback (%s) -> compact inline live widget", err)
    text = await build_compact_widget_text(
        discovery_service=discovery,
        account_manager=acc_mgr,
        auto_refresh_active=False
    )
    kb = get_widget_keyboard(auto_refresh_active=False, webapp_url=webapp_url)
    if isinstance(event, CallbackQuery):
        await _safe_edit_text(event, text, reply_markup=kb)
    else:
        await event.answer(text, parse_mode="Markdown", reply_markup=kb)
async def handle_widget_query(bot, wq: dict) -> None:
    import json as _json
    query_id = wq.get("id")
    from_user = wq.get("from") or {}
    user_id = from_user.get("id")
    if settings.admin_user_ids and user_id not in settings.admin_user_ids:
        if query_id:
            await answer_widget_query(bot, query_id, data=_json.dumps({"ok": False, "error": "forbidden"}))
        return
    raw_data = wq.get("data", "")
    action = raw_data
    try:
        parsed = _json.loads(raw_data)
        if isinstance(parsed, dict) and "action" in parsed:
            action = parsed["action"]
    except Exception:
        pass
    discovery = get_discovery()
    acc_mgr = get_account_manager()
    chat_id = (wq.get("chat") or {}).get("id") or user_id
    msg_id = wq.get("message_id")
    if action == "rotate":
        await acc_mgr.rotate_next()
        if hasattr(discovery, "_cached_instance"):
            discovery._cached_instance = None
    elif action == "panic":
        await asyncio.to_thread(panic_service.cancel_all_effects)
    elif action == "screen" and chat_id:
        try:
            shot_bytes = await asyncio.to_thread(screen_service.take_screenshot)
            photo = BufferedInputFile(shot_bytes, filename="pc_monitor.jpg")
            await bot.send_photo(chat_id=chat_id, photo=photo, caption="📸 *Снимок экрана*", parse_mode="Markdown")
        except Exception as e:
            logger.warning("Widget screenshot error: %s", e)
    new_data = await get_widget_chat_data(discovery_service=discovery, account_manager=acc_mgr)
    if chat_id and msg_id:
        await edit_message_widget_data(bot, chat_id, msg_id, new_data)
    if query_id:
        await answer_widget_query(bot, query_id, data=new_data)
@router.callback_query(F.data == "widget_refresh")
async def on_widget_refresh(cb: CallbackQuery):
    await cb.answer("Данные обновлены")
    discovery = get_discovery()
    acc_mgr = get_account_manager()
    webapp_url = getattr(settings, "telegram_webapp_url", None)
    is_auto = is_auto_refresh_running(cb.message.chat.id, cb.message.message_id)
    text = await build_compact_widget_text(
        discovery_service=discovery,
        account_manager=acc_mgr,
        auto_refresh_active=is_auto
    )
    kb = get_widget_keyboard(auto_refresh_active=is_auto, webapp_url=webapp_url)
    await _safe_edit_text(cb, text, reply_markup=kb)
@router.callback_query(F.data == "widget_toggle_auto")
async def on_widget_toggle_auto(cb: CallbackQuery):
    chat_id = cb.message.chat.id
    msg_id = cb.message.message_id
    discovery = get_discovery()
    acc_mgr = get_account_manager()
    webapp_url = getattr(settings, "telegram_webapp_url", None)
    if is_auto_refresh_running(chat_id, msg_id):
        stop_auto_refresh(chat_id, msg_id)
        await cb.answer("Авто-обновление остановлено")
        text = await build_compact_widget_text(
            discovery_service=discovery,
            account_manager=acc_mgr,
            auto_refresh_active=False
        )
        kb = get_widget_keyboard(auto_refresh_active=False, webapp_url=webapp_url)
        await _safe_edit_text(cb, text, reply_markup=kb)
    else:
        await cb.answer("Живой режим запущен (обновление каждые 2.5 с)")
        text = await build_compact_widget_text(
            discovery_service=discovery,
            account_manager=acc_mgr,
            auto_refresh_active=True
        )
        kb = get_widget_keyboard(auto_refresh_active=True, webapp_url=webapp_url)
        await _safe_edit_text(cb, text, reply_markup=kb)
        await start_auto_refresh(
            bot=cb.bot,
            chat_id=chat_id,
            message_id=msg_id,
            discovery_service=discovery,
            account_manager=acc_mgr,
            webapp_url=webapp_url,
            max_cycles=30
        )
@router.callback_query(F.data == "widget_screenshot")
async def on_widget_screenshot(cb: CallbackQuery):
    await _safe_cb_answer(cb, "📸 Делаю снимок экрана...")
    try:
        shot_bytes = await asyncio.to_thread(screen_service.take_screenshot)
        photo = BufferedInputFile(shot_bytes, filename="pc_monitor.jpg")
        if cb.message:
            await cb.message.answer_photo(photo, caption="📸 *Снимок экрана*", parse_mode="Markdown")
    except Exception as e:
        err_safe = str(e).replace("`", "'")
        if cb.message:
            await cb.message.answer(f"❌ Ошибка захвата: `{err_safe}`", parse_mode="Markdown")
@router.message(Command("status"))
@router.message(F.text == "📊 Статус ПК")
@router.callback_query(F.data == "menu_status")
@router.callback_query(F.data == "status:current")
async def cmd_pc_status(event: Message | CallbackQuery):
    if isinstance(event, CallbackQuery):
        await _safe_cb_answer(event, "Опрашиваю систему...")
    telemetry = await asyncio.to_thread(screen_service.get_system_telemetry)
    vol = await asyncio.to_thread(system_service.get_volume)
    is_mute = await asyncio.to_thread(system_service.is_muted)
    vpn_info = await vpn_service.get_vpn_info_async()
    proc_mgr = get_process_manager()
    antigravity_status = await proc_mgr.get_status()
    ag_str = f"🟢 Запущен (PID {antigravity_status.main_pid})" if antigravity_status.is_running else "🔴 Выключен"
    text = (
        "📊 *Состояние компьютера*\n\n"
        f"{telemetry}\n"
        f"• 🔊 *Звук:* `{vol}%` ({'🔇 Заглушен' if is_mute else 'Включен'})\n"
        f"• 🛡️ *VPN:* {'🟢 Активен' if vpn_info.get('is_connected') else '🔴 Выключен'} (`{vpn_info.get('ip', 'N/A')}`)\n"
        f"• 🚀 *Antigravity:* {ag_str}"
    )
    if isinstance(event, CallbackQuery):
        await _safe_edit_text(event, text, reply_markup=get_main_menu_keyboard())
    else:
        await event.answer(text, parse_mode="Markdown", reply_markup=get_main_menu_keyboard())
@router.message(Command("screen"))
@router.message(F.text == "📸 Скриншот")
@router.callback_query(F.data == "menu_screen")
@router.callback_query(F.data == "screen")
async def cmd_screenshot(event: Message | CallbackQuery):
    if isinstance(event, CallbackQuery):
        await _safe_cb_answer(event, "📸 Делаю снимок экрана...")
    wait_msg = None
    if isinstance(event, Message):
        wait_msg = await event.answer("📸 *Захватываю экран ПК...*", parse_mode="Markdown")
    try:
        shot_bytes = await asyncio.to_thread(screen_service.take_screenshot)
        photo = BufferedInputFile(shot_bytes, filename="pc_monitor.jpg")
        telemetry = await asyncio.to_thread(screen_service.get_system_telemetry)
        caption = f"📸 *Экран ПК*\n{telemetry}"
        target = event.message if isinstance(event, CallbackQuery) and event.message else event
        await target.answer_photo(photo, caption=caption, parse_mode="Markdown")
        if wait_msg:
            await wait_msg.delete()
    except Exception as e:
        logger.error("Screenshot error: %s", e)
        err_safe = str(e).replace("`", "'")
        err_text = f"❌ Не удалось сделать скриншот: `{err_safe}`"
        if wait_msg:
            await wait_msg.edit_text(err_text, parse_mode="Markdown")
        else:
            target = event.message if isinstance(event, CallbackQuery) and event.message else event
            await target.answer(err_text, parse_mode="Markdown")
@router.message(F.text == "🔊 Звук")
@router.callback_query(F.data == "menu_audio")
async def show_audio_menu(event: Message | CallbackQuery, _answered: bool = False):
    if isinstance(event, CallbackQuery) and not _answered:
        await _safe_cb_answer(event)
    vol = await asyncio.to_thread(system_service.get_volume)
    is_mute = await asyncio.to_thread(system_service.is_muted)
    text = (
        "🔊 *Управление звуком ПК*\n\n"
        f"• Громкость: `{vol}%`\n"
        f"• Режим: {'🔇 Заглушен' if is_mute else '🔊 Включен'}"
    )
    kb = get_audio_keyboard(is_muted=is_mute)
    if isinstance(event, CallbackQuery):
        await _safe_edit_text(event, text, reply_markup=kb)
    else:
        await event.answer(text, parse_mode="Markdown", reply_markup=kb)
@router.callback_query(F.data == "cmd:vol_up")
async def audio_vol_up(cb: CallbackQuery):
    cur = await asyncio.to_thread(system_service.get_volume)
    await asyncio.to_thread(system_service.set_volume, min(100, cur + 10))
    new_vol = await asyncio.to_thread(system_service.get_volume)
    await _safe_cb_answer(cb, f"Громкость: {new_vol}%")
    await show_audio_menu(cb, _answered=True)
@router.callback_query(F.data == "cmd:vol_down")
async def audio_vol_down(cb: CallbackQuery):
    cur = await asyncio.to_thread(system_service.get_volume)
    await asyncio.to_thread(system_service.set_volume, max(0, cur - 10))
    new_vol = await asyncio.to_thread(system_service.get_volume)
    await _safe_cb_answer(cb, f"Громкость: {new_vol}%")
    await show_audio_menu(cb, _answered=True)
@router.callback_query(F.data == "cmd:mute_toggle")
async def audio_mute_toggle(cb: CallbackQuery):
    is_mute = await asyncio.to_thread(system_service.toggle_mute)
    await _safe_cb_answer(cb, "🔇 Звук заглушен" if is_mute else "🔊 Звук включен")
    await show_audio_menu(cb, _answered=True)
@router.message(F.text.in_(["⚡ Нагрузка ПК", "⚡ Нагрузка", "⚡ Режим нагрузки", "🌴 GTA 6"]))
async def handle_load_mode_message(message: Message):
    await asyncio.to_thread(light_service.set_mode, "LOAD")
    text = (
        "🌴 *Режим «Нагрузка ПК (GTA 6 / Vice City)» активирован!*\n\n"
        "Цвет светодиодной ленты отображает нагрузку ПК в неоновой палитре GTA VI:\n"
        "• 🌊 *Лазурный океан* (`RGB 0, 220, 255`) [< 25%] — покой, холостой ход\n"
        "• 🏝️ *Тропическая бирюза* (`RGB 0, 255, 170`) [25% - 50%] — браузер, видео, легкие задачи\n"
        "• 🌅 *Закатный коралл* (`RGB 255, 80, 20`) [50% - 75%] — активная работа, IDE, фоновый рендер\n"
        "• 🔮 *Маджента Vice City* (`RGB 255, 0, 140`) [> 75%] — игры, компиляция, пик системы\n\n"
        "Оттенки откалиброваны под бюджетную ленту: чистый яркий контраст без каши."
    )
    await message.answer(text, parse_mode="Markdown", reply_markup=get_main_reply_keyboard())
    await show_light_menu(message)
@router.message(F.text.in_(["💡 Подсветка стола", "💡 Подсветка"]))
@router.callback_query(F.data == "menu_light")
async def show_light_menu(event: Message | CallbackQuery, _answered: bool = False):
    if isinstance(event, CallbackQuery) and not _answered:
        await _safe_cb_answer(event)
    status = await asyncio.to_thread(light_service.get_light_status)
    is_amb = status.get("ambilight", False)
    is_off = status.get("strip_off", False)
    cur_color = status.get("color", (128, 0, 128))
    cur_mode = (status.get("mode") or "").lower()
    port = status.get("port", "COM3")
    mode_display_map = {
        "rainbow": "🌈 Радуга (Плавный перелив спектра)",
        "load": "🌴 Нагрузка ПК (Палитра GTA 6 / Vice City)",
        "pc_load": "🌴 Нагрузка ПК (Палитра GTA 6 / Vice City)",
        "cpu": "⚡ Нагрузка ПК (CPU 80% + RAM 20%)",
        "system": "⚡ Нагрузка ПК (CPU 80% + RAM 20%)",
        "audio": "🎵 Светомузыка (Реакция на звук)",
        "music": "🎵 Светомузыка (Реакция на звук)",
        "breathe": "🌬️ Дыхание (Плавная пульсация)",
        "fire": "🔥 Камин (Живое мерцание пламени)",
        "candle": "🔥 Камин (Живое мерцание пламени)",
        "ambilight": "🖥️ Ambilight (Цвета экрана в реальном времени)",
        "warm": "🛋️ Тёплый свет (2200K)",
        "warm_white": "🛋️ Тёплый свет (2200K)",
        "neutral": "💡 Нейтральный свет (4000K)",
        "neutral_white": "💡 Нейтральный свет (4000K)",
        "cyberpunk": "🔮 Киберпанк (Неон)",
        "sunset": "🌅 Закат (Янтарный)",
        "ocean": "🌊 Океан (Бирюзовый)",
        "emerald": "💎 Изумруд (Зелёный)",
        "crimson": "🔴 Рубин (Красный)",
        "ruby": "🔴 Рубин (Красный)",
        "static": f"🎨 Статичный цвет RGB({cur_color[0]}, {cur_color[1]}, {cur_color[2]})",
    }
    if is_off:
        mode_str = "🔴 *Выключена*"
    elif is_amb or cur_mode == "ambilight":
        mode_str = "🖥️ *Ambilight (Цвета экрана в реальном времени)*"
    elif cur_mode in mode_display_map:
        mode_str = f"✨ *{mode_display_map[cur_mode]}*"
    else:
        mode_str = f"🎨 *Статичный цвет RGB({cur_color[0]}, {cur_color[1]}, {cur_color[2]})*"
    openrgb_auto_off = await asyncio.to_thread(openrgb_service.is_openrgb_auto_off_enabled)
    openrgb_str = "🟢 *ВКЛ*" if openrgb_auto_off else "🔴 *ВЫКЛ*"
    agent_status = "🟢 *Подключён*" if status.get("available") else "🔴 *Отключён (порт 28132)*"
    text = (
        "💡 *Управление подсветкой стола (LED Strip)*\n\n"
        f"• Активный режим: {mode_str}\n"
        f"• Агент подсветки: {agent_status}\n"
        f"• Контроллер: `ESP32-C3` на порту `{port}`\n"
        f"• Авто-выключение с ПК: 🟢 *Активно*\n"
        f"• Авто-выкл OpenRGB (ПК): {openrgb_str}\n\n"
        "Выберите динамический режим (Радуга, Светомузыка, Дыхание, Камин, Ambilight) или пресет освещения:"
    )
    kb = get_light_keyboard(status=status, openrgb_auto_off=openrgb_auto_off)
    if isinstance(event, CallbackQuery):
        await _safe_edit_text(event, text, reply_markup=kb)
    else:
        await event.answer("💡 Меню управления подсветкой стола открыто:", reply_markup=get_main_reply_keyboard())
        await event.answer(text, parse_mode="Markdown", reply_markup=kb)
@router.callback_query(F.data.in_(["light_toggle_ambilight"]))
async def handle_toggle_ambilight(cb: CallbackQuery):
    status = await asyncio.to_thread(light_service.get_light_status)
    if status.get("ambilight"):
        ok = await asyncio.to_thread(light_service.disable_ambilight)
        msg = "🖥️ Ambilight выключен (переход на статичный цвет)" if ok else "⚠️ Агент подсветки (pc_sync) недоступен"
    else:
        ok = await asyncio.to_thread(light_service.enable_ambilight)
        msg = "🖥️ Ambilight включен в реальном времени!" if ok else "⚠️ Агент подсветки (pc_sync) недоступен"
    await _safe_cb_answer(cb, msg)
    await show_light_menu(cb, _answered=True)
@router.callback_query(F.data.startswith("light_mode_"))
async def handle_set_mode(cb: CallbackQuery):
    mode = cb.data.replace("light_mode_", "").lower()
    mode_names = {
        "load": ("LOAD", "⚡ Нагрузка ПК"),
        "pc_load": ("LOAD", "⚡ Нагрузка ПК"),
        "cpu": ("LOAD", "⚡ Нагрузка ПК"),
        "rainbow": ("RAINBOW", "🌈 Радуга"),
        "audio": ("AUDIO", "🎵 Светомузыка"),
        "music": ("AUDIO", "🎵 Светомузыка"),
        "breathe": ("BREATHE", "🌬️ Дыхание"),
        "fire": ("FIRE", "🔥 Камин"),
        "candle": ("FIRE", "🔥 Камин"),
        "ambilight": ("AMBILIGHT", "🖥️ Ambilight"),
    }
    target_mode, label = mode_names.get(mode, (mode.upper(), mode))
    ok = await asyncio.to_thread(light_service.set_mode, target_mode)
    await _safe_cb_answer(cb, f"Включен режим: {label}" if ok else "⚠️ Агент подсветки (pc_sync) недоступен")
    await show_light_menu(cb, _answered=True)
@router.callback_query(F.data.startswith("light_preset_"))
async def handle_set_preset(cb: CallbackQuery):
    preset = cb.data.replace("light_preset_", "").lower()
    preset_names = {
        "warm": ("WARM_WHITE", "🛋️ Тёплый свет 2200K"),
        "neutral": ("NEUTRAL_WHITE", "💡 Нейтральный 4000K"),
        "cyberpunk": ("CYBERPUNK", "🔮 Киберпанк"),
        "ocean": ("OCEAN", "🌊 Океан"),
        "sunset": ("SUNSET", "🌅 Закат"),
        "emerald": ("EMERALD", "💎 Изумруд"),
        "crimson": ("CRIMSON", "🔴 Рубин"),
        "ruby": ("CRIMSON", "🔴 Рубин"),
    }
    target_preset, label = preset_names.get(preset, (preset.upper(), preset))
    ok = await asyncio.to_thread(light_service.set_static_preset, target_preset)
    await _safe_cb_answer(cb, f"Установлен пресет: {label}" if ok else "⚠️ Агент подсветки (pc_sync) недоступен")
    await show_light_menu(cb, _answered=True)
@router.callback_query(F.data == "light_toggle_power")
async def handle_toggle_power(cb: CallbackQuery):
    status = await asyncio.to_thread(light_service.get_light_status)
    if status.get("strip_off"):
        ok = await asyncio.to_thread(light_service.turn_strip_on)
        msg = "💡 Подсветка включена" if ok else "⚠️ Агент подсветки (pc_sync) недоступен"
    else:
        ok = await asyncio.to_thread(light_service.turn_strip_off)
        msg = "🔌 Подсветка выключена" if ok else "⚠️ Агент подсветки (pc_sync) недоступен"
    await _safe_cb_answer(cb, msg)
    await show_light_menu(cb, _answered=True)
@router.callback_query(F.data.startswith("light_color_"))
async def handle_set_color(cb: CallbackQuery):
    parts = cb.data.split("_")
    if len(parts) >= 5:
        try:
            r = int(parts[2])
            g = int(parts[3])
            b = int(parts[4])
            ok = await asyncio.to_thread(light_service.set_static_color, r, g, b)
            await _safe_cb_answer(cb, f"🎨 Установлен оттенок RGB({r}, {g}, {b})" if ok else "⚠️ Агент подсветки (pc_sync) недоступен")
        except Exception:
            await _safe_cb_answer(cb, "❌ Ошибка смены цвета")
    await show_light_menu(cb, _answered=True)
@router.callback_query(F.data == "openrgb_off")
async def handle_openrgb_off(cb: CallbackQuery):
    res = await asyncio.to_thread(openrgb_service.turn_all_off)
    if res.get("success"):
        msg = f"🌑 Подсветка ПК (OpenRGB) выключена ({res.get('method')})"
    else:
        msg = "⚠️ OpenRGB недоступен (запустите OpenRGB SDK или проверьте OpenRGB.exe)"
    await _safe_cb_answer(cb, msg, show_alert=not res.get("success"))
    await show_light_menu(cb, _answered=True)
@router.callback_query(F.data == "openrgb_toggle_auto_off")
async def handle_openrgb_toggle_auto_off(cb: CallbackQuery):
    cur = await asyncio.to_thread(openrgb_service.is_openrgb_auto_off_enabled)
    new_val = not cur
    await asyncio.to_thread(openrgb_service.set_openrgb_auto_off, new_val)
    msg = "🌙 Авто-выкл OpenRGB включён" if new_val else "🌙 Авто-выкл OpenRGB выключен"
    await _safe_cb_answer(cb, msg)
    await show_light_menu(cb, _answered=True)
@router.message(F.text == "🖥️ Экран и питание")
@router.callback_query(F.data == "menu_power")
async def show_power_menu(event: Message | CallbackQuery):
    if isinstance(event, CallbackQuery):
        await event.answer()
    text = (
        "🖥️ *Экран и питание ПК*\n\n"
        "• Включение / погашение дисплея\n"
        "• Блокировка рабочего стола (Win+L)\n"
        "• Перевод в спящий режим\n"
        "• Перезагрузка и выключение ПК"
    )
    kb = get_pc_power_keyboard()
    if isinstance(event, CallbackQuery):
        await _safe_edit_text(event, text, reply_markup=kb)
    else:
        await event.answer(text, parse_mode="Markdown", reply_markup=kb)
@router.callback_query(F.data == "sys_screen_off")
async def handle_screen_off(cb: CallbackQuery):
    ok = await asyncio.to_thread(system_service.turn_off_display)
    await asyncio.to_thread(openrgb_service.auto_off_on_screen_sleep)
    if ok:
        await cb.answer("🌙 Экран погашен, защита от самовключения активна")
    else:
        await cb.answer("Не удалось погасить экран", show_alert=True)
@router.callback_query(F.data == "sys_screen_on")
async def handle_screen_on(cb: CallbackQuery):
    await asyncio.to_thread(system_service.turn_on_display)
    await cb.answer("🔆 Экран включен")
@router.callback_query(F.data == "sys_lock_pc")
async def handle_lock_pc(cb: CallbackQuery):
    await asyncio.to_thread(openrgb_service.auto_off_on_screen_sleep)
    system_service.lock_workstation()
    await cb.answer("🔒 Рабочий стол заблокирован")
@router.callback_query(F.data == "sys_sleep")
async def handle_sleep(cb: CallbackQuery):
    await cb.answer("⏸ Перевожу в спящий режим...")
    await asyncio.to_thread(openrgb_service.auto_off_on_screen_sleep)
    system_service.sleep_pc()
@router.callback_query(F.data == "sys_shutdown_confirm")
async def handle_shutdown_confirm(cb: CallbackQuery):
    await cb.answer()
    text = "🛑 *Выключение компьютера*\nВы действительно хотите выключить ПК?"
    await _safe_edit_text(cb, text, reply_markup=get_pc_shutdown_confirm_keyboard())
@router.callback_query(F.data == "sys_shutdown_execute")
async def handle_shutdown_execute(cb: CallbackQuery):
    await cb.answer("🛑 Компьютер выключается...", show_alert=True)
    await asyncio.to_thread(openrgb_service.auto_off_on_screen_sleep)
    system_service.shutdown_pc()
@router.callback_query(F.data == "sys_reboot_confirm")
async def handle_reboot_confirm(cb: CallbackQuery):
    await cb.answer()
    text = "🔄 *Перезагрузка компьютера*\nВы действительно хотите перезагрузить ПК?"
    await _safe_edit_text(cb, text, reply_markup=get_pc_reboot_confirm_keyboard())
@router.callback_query(F.data == "sys_reboot_execute")
async def handle_reboot_execute(cb: CallbackQuery):
    await cb.answer("🔄 Компьютер перезагружается...", show_alert=True)
    system_service.reboot_pc()
@router.message(F.text == "🌐 Сменить VPN")
@router.callback_query(F.data == "menu_vpn")
@router.callback_query(F.data == "vpn_status")
async def show_vpn_menu(event: Message | CallbackQuery, _answered: bool = False):
    if isinstance(event, CallbackQuery) and not _answered:
        await _safe_cb_answer(event, "Проверяю статус VPN...")
    vpn_info = await vpn_service.get_vpn_info_async()
    is_conn = vpn_info.get("is_connected", False)
    text = (
        "🌐 *Управление VPN*\n\n"
        f"• Статус: {'🟢 Подключен' if is_conn else '🔴 Отключен'}\n"
        f"• Провайдер: `{vpn_info.get('active_provider') or 'Нет'}`\n"
        f"• Внешний IP: `{vpn_info.get('ip', 'N/A')}`\n"
        f"• Страна: `{vpn_info.get('country', 'N/A')}`"
    )
    kb = get_vpn_keyboard(
        is_connected=is_conn,
        active_provider=vpn_info.get("active_provider", ""),
        current_server=vpn_info.get("current_server", ""),
    )
    if isinstance(event, CallbackQuery):
        await _safe_edit_text(event, text, reply_markup=kb)
    else:
        await event.answer(text, parse_mode="Markdown", reply_markup=kb)
@router.callback_query(F.data == "vpn_server_1")
async def handle_vpn_amnezia(cb: CallbackQuery):
    await _safe_cb_answer(cb, "Включаю Amnezia VPN...")
    await vpn_service.connect_amnezia_async()
    await show_vpn_menu(cb, _answered=True)
@router.callback_query(F.data == "vpn_server_happ")
async def handle_vpn_happ(cb: CallbackQuery):
    await _safe_cb_answer(cb, "Включаю Happ VPN...")
    await vpn_service.connect_happ_async()
    await show_vpn_menu(cb, _answered=True)
@router.callback_query(F.data == "vpn_disconnect_all")
async def handle_vpn_disconnect(cb: CallbackQuery):
    await _safe_cb_answer(cb, "Отключаю VPN...")
    await vpn_service.disconnect_all_vpns_async()
    await show_vpn_menu(cb, _answered=True)
@router.message(F.text == "🎭 Пранки и сбои")
@router.callback_query(F.data == "menu_prank")
async def show_prank_menu(event: Message | CallbackQuery):
    if isinstance(event, CallbackQuery):
        await event.answer()
    text = (
        "🎭 *Шуточные эффекты и симуляции*\n\n"
        "• 💀 Fake BSOD (синий экран смерти)\n"
        "• 🐢 Жуткие лаги курсора и ввода\n"
        "• 🔄 Переворот экрана на 180°\n"
        "• 🪟 Бесконечный экран обновления Windows\n"
        "• 🔀 Инверсия осей мыши\n\n"
        "💡 _Любой эффект сбрасывается кнопкой «СБРОСИТЬ ВСЁ»_"
    )
    kb = get_prank_keyboard()
    if isinstance(event, CallbackQuery):
        await _safe_edit_text(event, text, reply_markup=kb)
    else:
        await event.answer(text, parse_mode="Markdown", reply_markup=kb)
@router.callback_query(F.data == "bsod_start")
async def prank_bsod_start(cb: CallbackQuery):
    ok = bsod_service.start_bsod()
    await cb.answer("💀 Fake BSOD запущен!" if ok else "⚠️ BSOD уже активен", show_alert=True)
@router.callback_query(F.data == "bsod_stop")
async def prank_bsod_stop(cb: CallbackQuery):
    bsod_service.stop_bsod()
    await cb.answer("🛑 BSOD закрыт")
@router.callback_query(F.data == "lag_start")
async def prank_lag_start(cb: CallbackQuery):
    ok = lag_service.start_fake_lag(duration=180.0)
    await cb.answer("🐢 Симуляция лагов запущена!" if ok else "⚠️ Лаги уже активны", show_alert=True)
@router.callback_query(F.data == "lag_stop")
async def prank_lag_stop(cb: CallbackQuery):
    lag_service.stop_fake_lag()
    await cb.answer("⚡ Лаги отключены")
@router.callback_query(F.data == "screen_flip_start")
async def prank_flip_start(cb: CallbackQuery):
    ok = screen_flip_service.flip_screen_180(duration=60.0)
    await cb.answer("🔄 Экран перевернут на 180°!" if ok else "❌ Ошибка поворота дисплея", show_alert=True)
@router.callback_query(F.data == "screen_flip_stop")
async def prank_flip_stop(cb: CallbackQuery):
    screen_flip_service.restore_screen_orientation()
    await cb.answer("⬆️ Экран возвращен в норму")
@router.callback_query(F.data == "update_prank_start")
async def prank_update_start(cb: CallbackQuery):
    ok = update_prank_service.start_fake_update(duration=180.0)
    await cb.answer("🪟 Экран обновления запущен!" if ok else "⚠️ Уже запущен", show_alert=True)
@router.callback_query(F.data == "update_prank_stop")
async def prank_update_stop(cb: CallbackQuery):
    update_prank_service.stop_fake_update()
    await cb.answer("🛑 Экран обновления закрыт")
@router.callback_query(F.data == "mouse_prank_start")
async def prank_mouse_start(cb: CallbackQuery):
    ok = mouse_prank_service.start_invert_mouse(duration=60.0)
    await cb.answer("🔀 Инверсия мыши активирована!" if ok else "⚠️ Уже активна", show_alert=True)
@router.callback_query(F.data == "mouse_prank_stop")
async def prank_mouse_stop(cb: CallbackQuery):
    mouse_prank_service.stop_invert_mouse()
    await cb.answer("⚡ Мышь в штатном режиме")
@router.message(F.text == "🔒 Безопасность")
@router.callback_query(F.data == "menu_security")
async def show_security_menu(event: Message | CallbackQuery, _answered: bool = False):
    if isinstance(event, CallbackQuery) and not _answered:
        await _safe_cb_answer(event)
    is_locked = system_service.is_input_locked()
    text = (
        "🔒 *Безопасность и блокировка*\n\n"
        f"• Блокировка мыши и клавиатуры: {'🔴 ВКЛЮЧЕНА' if is_locked else '🟢 ОТКЛЮЧЕНА'}"
    )
    kb = get_security_keyboard()
    if isinstance(event, CallbackQuery):
        await _safe_edit_text(event, text, reply_markup=kb)
    else:
        await event.answer(text, parse_mode="Markdown", reply_markup=kb)
@router.callback_query(F.data == "sys_lock_input")
async def handle_lock_input(cb: CallbackQuery):
    await asyncio.to_thread(system_service.lock_input, duration=300)
    await _safe_cb_answer(cb, "🔒 Мышь и клавиатура заблокированы на 5 минут!", show_alert=True)
    await show_security_menu(cb, _answered=True)
@router.callback_query(F.data == "sys_unlock_input")
async def handle_unlock_input(cb: CallbackQuery):
    await asyncio.to_thread(system_service.unlock_input)
    await _safe_cb_answer(cb, "🔓 Ввод разблокирован!", show_alert=True)
    await show_security_menu(cb, _answered=True)
@router.message(F.text == "🚨 СБРОСИТЬ ВСЁ")
@router.callback_query(F.data == "panic_cancel_all")
async def handle_panic_button(event: Message | CallbackQuery):
    if isinstance(event, CallbackQuery):
        await event.answer("🚨 Сбрасываю все эффекты...", show_alert=True)
    panic_service.cancel_all_effects()
    text = (
        "🚨 *СБРОС ВСЕХ ЭФФЕКТОВ ВЫПОЛНЕН*\n\n"
        "• Дисплей: *ВКЛЮЧЕН*\n"
        "• Ввод: *РАЗБЛОКИРОВАН*\n"
        "• Fake BSOD: *ЗАКРЫТ*\n"
        "• Лаги: *СНЯТЫ*\n"
        "• Мышь: *В НОРМЕ*\n"
        "• Звук: *ВКЛЮЧЕН*\n\n"
        "Компьютер переведен в штатный режим."
    )
    if isinstance(event, CallbackQuery):
        await _safe_edit_text(event, text, reply_markup=get_main_menu_keyboard())
    else:
        await event.answer(text, parse_mode="Markdown", reply_markup=get_main_menu_keyboard())
@router.message(Command("apps"))
async def cmd_list_apps(message: Message):
    from src.services.app_launcher_service import discover_core_tools, search_apps
    core = await asyncio.to_thread(discover_core_tools, True)
    apps = await asyncio.to_thread(search_apps, "", 15, False)
    lines = ["🔎 *Автопоиск программ на ПК:*\n"]
    for key in ("antigravity", "opencode", "openrgb"):
        item = core.get(key, {})
        st = "🟢 запущен" if item.get("running") else ("✅ найден" if item.get("installed") else "❌ не найден")
        path = item.get("path") or "—"
        lines.append(f"• *{item.get('name', key)}*: {st}\n  `{path}`")
    if apps:
        sample = ", ".join(f"`{a['name']}`" for a in apps[:10])
        lines.append(f"\n📦 *Примеры найденных программ:*\n{sample}")
    lines.append("\nДля запуска любой программы отправьте:\n`/run <название или путь>`")
    await message.answer("\n".join(lines), parse_mode="Markdown")
@router.message(Command("run"))
async def cmd_run_app(message: Message):
    target = message.text[4:].strip() if message.text and len(message.text) > 4 else ""
    if not target:
        await message.answer("⚠️ Укажите программу или путь:\n`/run OpenRGB` или `/run notepad`", parse_mode="Markdown")
        return
    from src.services.app_launcher_service import launch_app
    res = await asyncio.to_thread(launch_app, target)
    if res.get("success"):
        await message.answer(
            f"🚀 *Запущено:* `{res.get('name')}`\n`{res.get('path')}`",
            parse_mode="Markdown",
        )
    else:
        await message.answer(f"❌ {res.get('error', 'Не удалось запустить программу.')}")
@router.message(Command("cmd"))
async def cmd_run_cmd(message: Message):
    command = message.text[4:].strip() if len(message.text) > 4 else ""
    if not command:
        await message.answer("⚠️ Укажите команду:\n`/cmd Get-Process`", parse_mode="Markdown")
        return
    safe_cmd = command.replace("`", "'")
    wait_msg = await message.answer(f"⏳ Выполняю: `{safe_cmd}`...", parse_mode="Markdown")
    try:
        from src.core.system_tools import SystemTools
        stdout, stderr, code = await SystemTools.run_command(command)
        out = (stdout or stderr or "Успешно без вывода").strip()
        if len(out) > 3500:
            out = out[:3500] + "\n...[обрезано]"
        safe_out = out.replace("```", "'''")
        try:
            await wait_msg.edit_text(f"💻 *Код завершения:* `{code}`\n```\n{safe_out}\n```", parse_mode="Markdown")
        except Exception:
            await wait_msg.edit_text(f"💻 Код завершения: {code}\n\n{out}")
    except Exception as e:
        await wait_msg.edit_text(f"❌ Ошибка выполнения: {e}")
@router.message(Command("gemini"))
async def cmd_gemini(message: Message):
\
\
\
\
\
\
\
    from src.core.config import settings
    cmd_text = message.text.strip()
    if len(cmd_text) <= 7:                            
        await message.answer(
            "🤖 *Gemini API через прокси*\n\n"
            "Использование: `/gemini <текст>`\n\n"
            "Примеры:\n"
            "`/gemini Напиши стихотворение о роботе`\n"
            "`/gemini Объясни квантову Теорию Относительности простыми словами`\n\n"
            "Первый запуск инициализирует прокси-соединение.",
            parse_mode="Markdown"
        )
        return
    prompt = cmd_text[8:].strip()                     
    if not prompt:
        await message.answer("⚠️ Укажите промпт после команды `/gemini`", parse_mode="Markdown")
        return
    if not settings.gemini_api_key:
        await message.answer(
            "⚠️ Gemini API ключ не настроен.\n"
            "Добавьте `GEMINI_API_KEY` в файл `.env`",
            parse_mode="Markdown"
        )
        return
    status_msg = await message.answer(
        "🔄 *Инициализация Gemini API через ciadpi прокси...*\n"
        "⏳ Настройка соединения и проверка геолокации...",
        parse_mode="Markdown"
    )
    try:
        from src.core.gemini_client import generate_with_gemini
        result = await generate_with_gemini(
            api_key=settings.gemini_api_key,
            prompt=prompt,
            use_proxy=True,
            use_vpn=False,
            generationConfig={"temperature": 0.7, "maxOutputTokens": 1000}
        )
        if result and result.get("candidates"):
            candidate = result["candidates"][0]
            content = candidate.get("content", {})
            text = content.get("parts", [{}])[0].get("text", "")
            response_text = (
                f"🤖 *Ответ от Gemini API*\n\n"
                f"📝 *Промпт:* {prompt}\n\n"
                f"💬 *Текст:*\n{text}\n\n"
                f"🆔 *Модель:* {result.get('model', 'N/A')}\n"
                f"🏷️ *Идентификатор:* {result.get('id', 'N/A')}"
            )
            await status_msg.edit_text(response_text, parse_mode="Markdown")
        else:
            error_msg = result.get("error", {}).get("message", "Unknown error") if result else "No response from API"
            await status_msg.edit_text(
                f"❌ *Ошибка Gemini API:* {error_msg}\n\n"
                "Попробуйте снова или проверьте соединение с прокси.",
                parse_mode="Markdown"
            )
    except Exception as e:
        logger.error("Gemini command error: %s", e, exc_info=True)
        await status_msg.edit_text(
            f"❌ *Произошла ошибка:* `{e}`\n\n"
            "Попробуйте снова. Возможно, нужно перезапустить бота для инициализации прокси.",
            parse_mode="Markdown"
        )
@router.message(F.text)
async def handle_text_blocked(message: Message):
    if message.text.startswith("/"):
        return
    text = (
        "ℹ️ *Отправка задач в чат Antigravity отключена.*\n\n"
        "Используйте кнопки меню внизу для управления компьютером и средой Antigravity."
    )
    await message.answer(text, parse_mode="Markdown", reply_markup=get_main_reply_keyboard())
