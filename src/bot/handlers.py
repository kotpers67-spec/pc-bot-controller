"""
Telegram Bot Handlers Module.
Combines Antigravity management (processes, accounts, live quotas, auto-rotation)
with full PC Remote Control (sound, power, screens, VPN, pranks, security, panic button).
"""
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
from src.core.account_manager import AccountManager
from src.core.discovery import AntigravityDiscovery
from src.services.widget_service import (
    build_compact_widget_text,
    get_widget_keyboard,
    try_send_html_widget,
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

# Global Singletons
_process_manager: Optional[AntigravityProcessManager] = None
_account_manager: Optional[AccountManager] = None
_antigravity_client: Optional[AntigravityClient] = None
_action_lock = asyncio.Lock()

# Aliases for backwards compatibility with test suites
_process_manager_instance = _process_manager
_account_manager_instance = _account_manager
_client_instance = _antigravity_client


def get_process_manager() -> AntigravityProcessManager:
    global _process_manager
    if _process_manager is None:
        _process_manager = AntigravityProcessManager()
    return _process_manager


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


async def _safe_edit_text(cb: CallbackQuery, text: str, reply_markup=None):
    """Безопасное редактирование текста сообщения."""
    try:
        if cb.message:
            await cb.message.edit_text(text, parse_mode="Markdown", reply_markup=reply_markup)
    except Exception as e:
        if "is not modified" not in str(e).lower():
            logger.debug("safe_edit_text error: %s", e)


# ---------------------------------------------------------------------------
# Команда /start и Главное меню
# ---------------------------------------------------------------------------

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
    else:
        await event.answer(text, parse_mode="Markdown", reply_markup=get_main_reply_keyboard())
        await event.answer("📌 *Интерактивное меню:*", parse_mode="Markdown", reply_markup=get_main_menu_keyboard())


# ---------------------------------------------------------------------------
# Antigravity: Питание, Квоты, Аккаунты, Ротация
# ---------------------------------------------------------------------------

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


@router.message(Command("launch"))
@router.callback_query(PowerCallback.filter(F.action == "launch"))
async def handle_launch(event: Message | CallbackQuery):
    async with _action_lock:
        if isinstance(event, CallbackQuery):
            await event.answer("🚀 Запускаю Antigravity...", show_alert=False)
            msg = event.message
        else:
            msg = await event.answer("🚀 *Запускаю Antigravity на ПК...*", parse_mode="Markdown")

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
            await msg.edit_text(res_text, parse_mode="Markdown", reply_markup=kb)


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
    async with _action_lock:
        await cb.answer("🛑 Останавливаю процессы...", show_alert=False)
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
    async with _action_lock:
        await cb.answer("🔄 Перезапускаю Antigravity...", show_alert=False)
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


# --- Квоты ---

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


# --- Аккаунты ---

@router.message(Command("accounts"))
@router.message(F.text == "👥 Аккаунты")
@router.callback_query(AccountCallback.filter(F.action == "list"))
@router.callback_query(AccountCallback.filter(F.action == "refresh"))
@router.callback_query(F.data == "acc:list:")
async def show_accounts(event: Message | CallbackQuery):
    if isinstance(event, CallbackQuery):
        await event.answer()

    account_mgr = get_account_manager()
    accounts = await account_mgr.list_accounts()
    active_acc = await account_mgr.get_active_account()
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
            await cb.answer("❌ Аккаунт не найден", show_alert=True)
            return

        await cb.answer(f"Переключаю на {target_acc.email}...")
        switched = await account_mgr.switch_account(target_acc.email)

        if switched:
            proc_mgr = get_process_manager()
            status = await proc_mgr.get_status()
            if status.is_running:
                await proc_mgr.restart(timeout_sec=25.0)

            await cb.message.answer(
                f"✅ *Активный аккаунт изменен:*\n`{target_acc.email}`",
                parse_mode="Markdown",
            )
        else:
            await cb.message.answer(f"❌ Не удалось переключить на `{target_acc.email}`.", parse_mode="Markdown")

        # Обновить список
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


# --- Авто-ротация ---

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


# ---------------------------------------------------------------------------
# Интерактивные виджеты (Inline Live-пульт, Bot API 10.4 HTML, WebApp)
# ---------------------------------------------------------------------------

@router.message(Command("widget"))
@router.message(F.text == "📊 Интерактивный виджет")
@router.callback_query(F.data == "menu_widget")
async def cmd_interactive_widget(event: Message | CallbackQuery):
    if isinstance(event, CallbackQuery):
        await event.answer()

    discovery = get_discovery()
    acc_mgr = get_account_manager()
    webapp_url = getattr(settings, "telegram_webapp_url", None)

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
    await cb.answer("📸 Делаю снимок экрана...")
    try:
        shot_bytes = screen_service.take_screenshot()
        photo = BufferedInputFile(shot_bytes, filename="pc_monitor.jpg")
        await cb.message.answer_photo(photo, caption="📸 *Снимок экрана*", parse_mode="Markdown")
    except Exception as e:
        await cb.message.answer(f"❌ Ошибка захвата: `{e}`", parse_mode="Markdown")


# ---------------------------------------------------------------------------
# Пульт ПК: Статус, Скриншот, Звук, Питание, VPN, Пранки, Паника
# ---------------------------------------------------------------------------

@router.message(Command("status"))
@router.message(F.text == "📊 Статус ПК")
@router.callback_query(F.data == "menu_status")
@router.callback_query(F.data == "status:current")
async def cmd_pc_status(event: Message | CallbackQuery):
    if isinstance(event, CallbackQuery):
        await event.answer("Опрашиваю систему...")

    telemetry = screen_service.get_system_telemetry()
    vol = system_service.get_volume()
    is_mute = system_service.is_muted()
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
        await event.answer("📸 Делаю снимок экрана...")

    wait_msg = None
    if isinstance(event, Message):
        wait_msg = await event.answer("📸 *Захватываю экран ПК...*", parse_mode="Markdown")

    try:
        shot_bytes = screen_service.take_screenshot()
        photo = BufferedInputFile(shot_bytes, filename="pc_monitor.jpg")

        telemetry = screen_service.get_system_telemetry()
        caption = f"📸 *Экран ПК*\n{telemetry}"

        target = event.message if isinstance(event, CallbackQuery) and event.message else event
        await target.answer_photo(photo, caption=caption, parse_mode="Markdown")

        if wait_msg:
            await wait_msg.delete()
    except Exception as e:
        logger.error("Screenshot error: %s", e)
        err_text = f"❌ Не удалось сделать скриншот: `{e}`"
        if wait_msg:
            await wait_msg.edit_text(err_text, parse_mode="Markdown")
        else:
            target = event.message if isinstance(event, CallbackQuery) and event.message else event
            await target.answer(err_text, parse_mode="Markdown")


# --- Звук ---

@router.message(F.text == "🔊 Звук")
@router.callback_query(F.data == "menu_audio")
async def show_audio_menu(event: Message | CallbackQuery):
    if isinstance(event, CallbackQuery):
        await event.answer()
    vol = system_service.get_volume()
    is_mute = system_service.is_muted()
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
    cur = system_service.get_volume()
    system_service.set_volume(min(100, cur + 10))
    await cb.answer(f"Громкость: {system_service.get_volume()}%")
    await show_audio_menu(cb)


@router.callback_query(F.data == "cmd:vol_down")
async def audio_vol_down(cb: CallbackQuery):
    cur = system_service.get_volume()
    system_service.set_volume(max(0, cur - 10))
    await cb.answer(f"Громкость: {system_service.get_volume()}%")
    await show_audio_menu(cb)


@router.callback_query(F.data == "cmd:mute_toggle")
async def audio_mute_toggle(cb: CallbackQuery):
    is_mute = system_service.toggle_mute()
    await cb.answer("🔇 Звук заглушен" if is_mute else "🔊 Звук включен")
    await show_audio_menu(cb)


# --- Экран и питание ПК ---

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
    system_service.turn_off_display()
    await cb.answer("🌙 Экран погашен")


@router.callback_query(F.data == "sys_screen_on")
async def handle_screen_on(cb: CallbackQuery):
    system_service.turn_on_display()
    await cb.answer("🔆 Экран включен")


@router.callback_query(F.data == "sys_lock_pc")
async def handle_lock_pc(cb: CallbackQuery):
    system_service.lock_workstation()
    await cb.answer("🔒 Рабочий стол заблокирован")


@router.callback_query(F.data == "sys_sleep")
async def handle_sleep(cb: CallbackQuery):
    await cb.answer("⏸ Перевожу в спящий режим...")
    system_service.sleep_pc()


@router.callback_query(F.data == "sys_shutdown_confirm")
async def handle_shutdown_confirm(cb: CallbackQuery):
    await cb.answer()
    text = "🛑 *Выключение компьютера*\nВы действительно хотите выключить ПК?"
    await _safe_edit_text(cb, text, reply_markup=get_pc_shutdown_confirm_keyboard())


@router.callback_query(F.data == "sys_shutdown_execute")
async def handle_shutdown_execute(cb: CallbackQuery):
    await cb.answer("🛑 Компьютер выключается...", show_alert=True)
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


# --- VPN ---

@router.message(F.text == "🌐 Сменить VPN")
@router.callback_query(F.data == "menu_vpn")
@router.callback_query(F.data == "vpn_status")
async def show_vpn_menu(event: Message | CallbackQuery):
    if isinstance(event, CallbackQuery):
        await event.answer("Проверяю статус VPN...")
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
    await cb.answer("Включаю Amnezia VPN...")
    await vpn_service.connect_amnezia_async()
    await show_vpn_menu(cb)


@router.callback_query(F.data == "vpn_server_happ")
async def handle_vpn_happ(cb: CallbackQuery):
    await cb.answer("Включаю Happ VPN...")
    await vpn_service.connect_happ_async()
    await show_vpn_menu(cb)


@router.callback_query(F.data == "vpn_disconnect_all")
async def handle_vpn_disconnect(cb: CallbackQuery):
    await cb.answer("Отключаю VPN...")
    await vpn_service.disconnect_all_vpns_async()
    await show_vpn_menu(cb)


# --- Пранки и сбои ---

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


# --- Безопасность и блокировка ввода ---

@router.message(F.text == "🔒 Безопасность")
@router.callback_query(F.data == "menu_security")
async def show_security_menu(event: Message | CallbackQuery):
    if isinstance(event, CallbackQuery):
        await event.answer()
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
    system_service.lock_input(duration=300)
    await cb.answer("🔒 Мышь и клавиатура заблокированы на 5 минут!", show_alert=True)
    await show_security_menu(cb)


@router.callback_query(F.data == "sys_unlock_input")
async def handle_unlock_input(cb: CallbackQuery):
    system_service.unlock_input()
    await cb.answer("🔓 Ввод разблокирован!", show_alert=True)
    await show_security_menu(cb)


# --- 🚨 Паника: СБРОСИТЬ ВСЁ ---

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


# --- Удаленный PowerShell ---

@router.message(Command("cmd"))
async def cmd_run_cmd(message: Message):
    command = message.text[4:].strip() if len(message.text) > 4 else ""
    if not command:
        await message.answer("⚠️ Укажите команду:\n`/cmd Get-Process`", parse_mode="Markdown")
        return

    wait_msg = await message.answer(f"⏳ *Выполняю:* `{command}`...", parse_mode="Markdown")
    try:
        from src.core.system_tools import SystemTools
        stdout, stderr, code = await SystemTools.run_command(command)
        out = (stdout or stderr or "Успешно без вывода").strip()
        if len(out) > 3500:
            out = out[:3500] + "\n...[обрезано]"
        await wait_msg.edit_text(f"💻 *Код завершения:* `{code}`\n```\n{out}\n```", parse_mode="Markdown")
    except Exception as e:
        await wait_msg.edit_text(f"❌ Ошибка выполнения: `{e}`", parse_mode="Markdown")


# ---------------------------------------------------------------------------
# Запрет отправки сообщений в чат Antigravity
# ---------------------------------------------------------------------------

@router.message(F.text)
async def handle_text_blocked(message: Message):
    if message.text.startswith("/"):
        return

    text = (
        "ℹ️ *Отправка задач в чат Antigravity отключена.*\n\n"
        "Используйте кнопки меню внизу для управления компьютером и средой Antigravity."
    )
    await message.answer(text, parse_mode="Markdown", reply_markup=get_main_reply_keyboard())
