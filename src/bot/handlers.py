import asyncio
import logging
from typing import Set, Dict, Optional
from aiogram import Router, F, Bot
from aiogram.filters import Command, CommandStart
from aiogram.types import Message, CallbackQuery, BufferedInputFile
from src.core.antigravity_client import AntigravityClient
from src.core.process_manager import AntigravityProcessManager, ProcessStatus
from src.core.account_manager import AccountManager
from src.core.system_tools import SystemTools
from src.bot.live_reporter import LiveReporter
from src.bot.keyboards import (
    get_running_task_keyboard,
    get_completed_task_keyboard,
    get_main_menu_keyboard,
    get_main_reply_keyboard,
    get_disconnected_menu_keyboard,
    get_power_keyboard,
    get_power_confirm_keyboard,
    get_autorotate_keyboard,
    get_accounts_keyboard,
    get_quota_keyboard,
    format_quota_message,
    PowerCallback,
    AutoRotCallback,
    AccountCallback,
    QuotaCallback,
)
from src.core.config import settings

logger = logging.getLogger(__name__)
router = Router(name="main_router")

# Track active tracking tasks so they can be cancelled if needed
_active_trackers: Dict[str, asyncio.Task] = {}

# Users who requested a context reset / new session for their next prompt
_force_new_session_users: Set[int] = set()


_client_instance: Optional[AntigravityClient] = None
_process_manager_instance: Optional[AntigravityProcessManager] = None
_account_manager_instance: Optional[AccountManager] = None


def get_client() -> AntigravityClient:
    global _client_instance
    if _client_instance is None:
        _client_instance = AntigravityClient()
    return _client_instance


def get_process_manager() -> AntigravityProcessManager:
    global _process_manager_instance
    if _process_manager_instance is None:
        _process_manager_instance = AntigravityProcessManager()
    return _process_manager_instance


def get_account_manager() -> AccountManager:
    global _account_manager_instance
    if _account_manager_instance is None:
        _account_manager_instance = AccountManager()
    return _account_manager_instance


async def _is_task_running(client: AntigravityClient) -> bool:
    """Checks whether an Antigravity task is currently in progress."""
    if _active_trackers:
        for t in _active_trackers.values():
            if not t.done():
                return True
    try:
        active_cid = await client.get_latest_active_cascade_id()
        if active_cid:
            summaries = await client.get_all_trajectories()
            info = summaries.get(active_cid, {})
            if "RUNNING" in info.get("status", ""):
                return True
    except Exception:
        pass
    return False


# ----------------- Command Handlers -----------------

@router.message(CommandStart())
async def cmd_start(message: Message):
    text = (
        "👋 *Привет! Я удалённый пульт управления Antigravity на твоём ПК.*\n\n"
        "С моей помощью ты можешь ставить задачи агенту, следить за прогрессом в реальном времени, "
        "управлять квотами, аккаунтами и питанием среды прямо с телефона.\n\n"
        "📌 *Быстрые кнопки внизу экрана доступны всегда!*\n\n"
        "• Просто напиши задачу сообщением — я передам её в Antigravity.\n"
        "• `🚀 Новая задача` или `/new <текст>` — запустить в новом диалоге.\n"
        "• `🔄 Сброс контекста` или `/reset` — отвязать текущую сессию.\n"
        "• `📊 Статус` или `/status` — проверить статус связи с IDE.\n"
        "• `📈 Квоты и лимиты` или `/quota` — остаток квот и таймеры кулдауна.\n"
        "• `👥 Аккаунты` или `/accounts` — список и ручная смена профиля в 1 клик.\n"
        "• `🔁 Авто-ротация` или `/autorotate` — тумблер автоматической смены при 429.\n"
        "• `/launch` и `/stop` — удаленное включение и выключение Antigravity на ПК.\n"
        "• `📸 Скриншот` или `/screen` — снимок экрана ПК в реальном времени.\n"
        "• `💻 Нагрузка ПК` или `/metrics` — мониторинг ресурсов.\n"
        "• `📄 Git Diff` или `/diff` — изменения в Git.\n"
        "• `/cmd <команда>` — выполнить PowerShell-команду на ПК.\n"
        "• `/cancel` — остановить выполнение текущей задачи."
    )
    await message.answer(text, parse_mode="Markdown", reply_markup=get_main_reply_keyboard())
    await message.answer("Выберите действие или просто напишите задачу сообщением:", reply_markup=get_main_menu_keyboard())


@router.message(Command("help"))
async def cmd_help(message: Message):
    await cmd_start(message)


@router.message(Command("reset"))
@router.message(F.text == "🔄 Сброс контекста")
async def cmd_reset_context(message: Message):
    if message.from_user:
        _force_new_session_users.add(message.from_user.id)
    text = (
        "🔄 *Контекст диалога успешно сброшен!*\n\n"
        "Связь с предыдущей сессией очищена. Ваша следующая задача начнётся "
        "с чистого листа в новом изолированном диалоге Antigravity."
    )
    await message.answer(text, parse_mode="Markdown", reply_markup=get_main_reply_keyboard())


@router.message(F.text == "🚀 Новая задача")
async def btn_new_task_prompt(message: Message):
    if message.from_user:
        _force_new_session_users.add(message.from_user.id)
    await message.answer(
        "🚀 *Режим новой задачи включен!*\n\n"
        "Напишите текст вашей задачи следующим сообщением — она будет запущена "
        "в отдельном чистом контексте Antigravity.",
        parse_mode="Markdown",
        reply_markup=get_main_reply_keyboard()
    )


@router.message(Command("status"))
@router.message(F.text == "📊 Статус")
async def cmd_status(message: Message):
    proc_mgr = get_process_manager()
    status_info = await proc_mgr.get_status()

    if status_info.status == ProcessStatus.STOPPED:
        await message.answer(
            "⚠️ *Antigravity выключен на ПК.*\n"
            "Вы можете включить среду удаленно с помощью кнопки ниже:",
            parse_mode="Markdown",
            reply_markup=get_power_keyboard(is_running=False),
        )
        return

    client = get_client()
    active_cid = None
    status_str = "Простаивает (готов к задачам)"
    title_str = "Нет активного диалога"

    try:
        active_cid = await client.get_latest_active_cascade_id()
        if active_cid:
            summaries = await client.get_all_trajectories()
            info = summaries.get(active_cid, {})
            status_code = info.get("status", "")
            status_str = "⚡ Выполняет задачу..." if "RUNNING" in status_code else "Ожидает команды"
            title_str = info.get("annotations", {}).get("title") or info.get("summary", "")[:50] or active_cid
    except Exception as e:
        logger.debug("Failed to query cascades: %s", e)

    is_reset = message.from_user and message.from_user.id in _force_new_session_users
    context_mode = "Чистый лист (новая сессия)" if is_reset else f"Активный: {title_str}"

    text = (
        f"🟢 *Antigravity подключен!*\n\n"
        f"• *Статус процесса:* `{status_info.status.value}`\n"
        f"• *Главный PID:* `{status_info.main_pid}`\n"
        f"• *Language Server PID:* `{status_info.language_server_pid}`\n"
        f"• *Порт RPC:* `{status_info.rpc_port}`\n"
        f"• *Состояние агента:* {status_str}\n"
        f"• *Режим контекста:* {context_mode}\n"
        f"• *Рабочий каталог:* `{settings.default_workspace}`"
    )
    await message.answer(text, parse_mode="Markdown", reply_markup=get_power_keyboard(is_running=True))


# ----------------- Power Management (R1) -----------------

@router.message(Command("launch"))
async def cmd_launch(message: Message):
    proc_mgr = get_process_manager()
    status = await proc_mgr.get_status()
    if status.is_running:
        await message.answer(
            f"🟢 *Antigravity уже запущен и работает!*\n"
            f"• Главный PID: `{status.main_pid}`\n"
            f"• LS PID: `{status.language_server_pid}`\n"
            f"• Порт RPC: `{status.rpc_port}`",
            parse_mode="Markdown",
            reply_markup=get_power_keyboard(is_running=True),
        )
        return

    wait_msg = await message.answer(
        "🚀 *Запускаю Antigravity на компьютере...*\nПожалуйста, подождите несколько секунд.",
        parse_mode="Markdown",
    )
    info = await proc_mgr.launch(timeout_sec=30.0)
    if info.is_running:
        await wait_msg.edit_text(
            f"✅ *Antigravity успешно запущен и готов к работе!*\n"
            f"• Главный PID: `{info.main_pid}`\n"
            f"• LS PID: `{info.language_server_pid}`\n"
            f"• Порт ConnectRPC: `{info.rpc_port}`\n\n"
            f"Теперь вы можете отправлять любые задачи.",
            parse_mode="Markdown",
            reply_markup=get_power_keyboard(is_running=True),
        )
    else:
        await wait_msg.edit_text(
            "❌ *Не удалось запустить Antigravity автоматически.*\n"
            "Убедитесь, что приложение установлено на ПК.",
            parse_mode="Markdown",
            reply_markup=get_power_keyboard(is_running=False),
        )


@router.message(Command("stop"))
async def cmd_stop(message: Message):
    client = get_client()
    proc_mgr = get_process_manager()

    is_running_task = await _is_task_running(client)
    if is_running_task:
        await message.answer(
            "⚠️ *Внимание! Сейчас агент выполняет задачу.*\n"
            "Вы действительно хотите принудительно остановить среду Antigravity?",
            parse_mode="Markdown",
            reply_markup=get_power_confirm_keyboard(action="stop"),
        )
        return

    wait_msg = await message.answer("🛑 *Останавливаю среду Antigravity...*", parse_mode="Markdown")
    stopped = await proc_mgr.stop(graceful_timeout=5.0, force=True)
    if stopped:
        await wait_msg.edit_text(
            "🛑 *Среда Antigravity полностью остановлена.*\n"
            "Все связанные процессы и сетевые порты освобождены.",
            parse_mode="Markdown",
            reply_markup=get_power_keyboard(is_running=False),
        )
    else:
        await wait_msg.edit_text(
            "⚠️ *Некоторые процессы Antigravity не удалось завершить.*",
            parse_mode="Markdown",
            reply_markup=get_power_keyboard(is_running=False),
        )


# ----------------- Auto-Rotation (R2) -----------------

@router.message(Command("autorotate"))
@router.message(F.text == "🔁 Авто-ротация")
async def cmd_autorotate(message: Message):
    account_mgr = get_account_manager()
    enabled = account_mgr.is_auto_rotation_enabled()
    status_str = "🟢 *ВКЛЮЧЕНА*" if enabled else "🔴 *ВЫКЛЮЧЕНА*"
    behavior_str = (
        "При исчерпании квот (`RESOURCE_EXHAUSTED` / HTTP 429) бот автоматически переключит "
        "активный профиль на следующий готовый без остановки работы."
        if enabled
        else "При ошибке 429 автоматическое переключение заблокировано. Бот отправит "
        "предупреждение и предложит выбрать профиль вручную."
    )
    text = (
        f"🔁 *Управление автоматической ротацией аккаунтов*\n\n"
        f"• Текущее состояние: {status_str}\n\n"
        f"{behavior_str}\n\n"
        f"Нажмите кнопку ниже для переключения режима:"
    )
    await message.answer(text, parse_mode="Markdown", reply_markup=get_autorotate_keyboard(enabled))


# ----------------- Account Management (R3) -----------------

@router.message(Command("accounts"))
@router.message(Command("acc"))
@router.message(F.text == "👥 Аккаунты")
async def cmd_accounts(message: Message):
    account_mgr = get_account_manager()
    accounts = await account_mgr.list_accounts()
    active_acc = await account_mgr.get_active_account()
    active_email = active_acc.email if active_acc else None
    autorot_enabled = account_mgr.is_auto_rotation_enabled()

    text = (
        "👥 *Управление аккаунтами Antigravity*\n\n"
        "Ниже представлен список всех зарегистрированных профилей:\n"
        "• `✅` — текущий активный профиль\n"
        "• `⚪` — резервный профиль (готов к работе)\n"
        "• `⏳` — профиль в режиме ожидания (кулдаун)\n\n"
        "Нажмите на любой профиль для мгновенного переключения в 1 клик:"
    )
    await message.answer(
        text,
        parse_mode="Markdown",
        reply_markup=get_accounts_keyboard(accounts, active_email=active_email, autorot_enabled=autorot_enabled),
    )


# ----------------- Quota Monitoring (R4) -----------------

@router.message(Command("quota"))
@router.message(Command("limits"))
@router.message(F.text == "📈 Квоты и лимиты")
async def cmd_quota(message: Message):
    account_mgr = get_account_manager()
    client = get_client()

    accounts = await account_mgr.list_accounts()
    active_acc = await account_mgr.get_active_account()
    active_email = active_acc.email if active_acc else None
    autorot_enabled = account_mgr.is_auto_rotation_enabled()

    group_quotas = None
    models_quota = None
    try:
        group_quotas = await client.get_parsed_quota_summary()
    except Exception as e:
        logger.debug("Live quota summary unavailable (Antigravity may be stopped): %s", e)

    try:
        models_quota = await client.get_parsed_available_models()
    except Exception as e:
        logger.debug("Live available models unavailable (Antigravity may be stopped): %s", e)

    text = format_quota_message(
        accounts=accounts,
        active_email=active_email,
        autorot_enabled=autorot_enabled,
        group_quotas=group_quotas,
        models_quota=models_quota,
    )
    await message.answer(
        text,
        parse_mode="Markdown",
        reply_markup=get_quota_keyboard(autorot_enabled=autorot_enabled),
    )


# ----------------- Remote Tools -----------------

@router.message(Command("screen"))
@router.message(F.text == "📸 Скриншот")
async def cmd_screen(message: Message):
    wait_msg = await message.answer("📸 Захватываю экран...")
    try:
        img_bytes = await SystemTools.capture_screenshot()
        photo = BufferedInputFile(img_bytes, filename="screen.jpg")
        await message.answer_photo(photo, caption="📸 Монитор вашего ПК в реальном времени", reply_markup=get_main_reply_keyboard())
        await wait_msg.delete()
    except Exception as e:
        await wait_msg.edit_text(f"❌ Ошибка захвата экрана: `{e}`", parse_mode="Markdown")


@router.message(Command("cmd"))
async def cmd_run_cmd(message: Message):
    command = message.text[4:].strip() if len(message.text) > 4 else ""
    if not command:
        await message.answer("Укажите команду для выполнения. Пример:\n`/cmd dir F:\\`", parse_mode="Markdown")
        return

    wait_msg = await message.answer(f"⚡ Выполняю: `{command}`...", parse_mode="Markdown")
    code, stdout, stderr = await SystemTools.run_powershell(command, cwd=settings.default_workspace)

    output = stdout or stderr or "Команда завершилась без вывода."
    if len(output) > 3500:
        output = output[:3400] + "\n...[Вывод обрезан]"

    header = f"✅ Код: `{code}`" if code == 0 else f"❌ Код: `{code}`"
    await wait_msg.edit_text(f"{header}\n```\n{output}\n```", parse_mode="Markdown")


@router.message(Command("metrics"))
@router.message(F.text == "💻 Нагрузка ПК")
async def cmd_metrics(message: Message):
    m = SystemTools.get_system_metrics()
    disks_info = "\n".join([
        f"  • *{drive}*: свободно {info['free_gb']} GB из {info['total_gb']} GB ({info['percent_free']}%)"
        for drive, info in m["disks"].items()
    ])
    text = (
        f"📊 *Метрики системы Windows 11:*\n\n"
        f"• *Загрузка CPU:* {m['cpu_percent']}%\n"
        f"• *Использование RAM:* {m['ram_used_gb']} GB / {m['ram_total_gb']} GB ({m['ram_percent']}%)\n"
        f"• *Диски:*\n{disks_info}"
    )
    await message.answer(text, parse_mode="Markdown", reply_markup=get_main_reply_keyboard())


@router.message(Command("diff"))
@router.message(F.text == "📄 Git Diff")
async def cmd_diff(message: Message):
    diff = await SystemTools.get_git_diff(settings.default_workspace)
    if len(diff) > 3500:
        diff = diff[:3400] + "\n...[Diff обрезан]"
    await message.answer(f"📄 *Git статус (`{settings.default_workspace}`):*\n```\n{diff}\n```", parse_mode="Markdown", reply_markup=get_main_reply_keyboard())


@router.message(Command("sessions"))
async def cmd_sessions(message: Message):
    client = get_client()
    try:
        summaries = await client.get_all_trajectories()
    except Exception as e:
        await message.answer(f"❌ Не удалось получить список сессий: `{e}`", parse_mode="Markdown")
        return

    if not summaries:
        await message.answer("Диалогов не найдено.")
        return

    lines = ["📂 *Недавние диалоги Antigravity:*\n"]
    for cid, info in list(summaries.items())[:10]:
        title = info.get("annotations", {}).get("title") or info.get("summary", "")[:40] or "Без названия"
        status = "⚡ Выполняется" if "RUNNING" in info.get("status", "") else "Готов"
        lines.append(f"• *{title}*\n  ID: `{cid[:8]}...` | {status}")

    await message.answer("\n".join(lines), parse_mode="Markdown", reply_markup=get_main_reply_keyboard())


@router.message(Command("cancel"))
async def cmd_cancel(message: Message):
    client = get_client()
    active_cid = await client.get_latest_active_cascade_id()
    if not active_cid:
        await message.answer("Нет активных задач для отмены.")
        return

    try:
        await client.cancel_cascade(active_cid)
        if active_cid in _active_trackers:
            _active_trackers[active_cid].cancel()
        await message.answer(f"🛑 *Задача `{active_cid[:8]}` успешно остановлена.*", parse_mode="Markdown")
    except Exception as e:
        await message.answer(f"❌ Ошибка отмены: `{e}`", parse_mode="Markdown")


@router.message(Command("new"))
async def cmd_new_task(message: Message, bot: Bot):
    prompt = message.text[4:].strip() if len(message.text) > 4 else ""
    if not prompt:
        if message.from_user:
            _force_new_session_users.add(message.from_user.id)
        await message.answer("🚀 *Режим новой задачи включен!*\nНапишите задачу следующим сообщением.", parse_mode="Markdown")
        return

    await _handle_task_submission(message, bot, prompt, force_new=True)


@router.message(F.text)
async def handle_text_message(message: Message, bot: Bot):
    if message.text.startswith("/"):
        return
    await _handle_task_submission(message, bot, message.text, force_new=False)


async def _handle_task_submission(message: Message, bot: Bot, prompt: str, force_new: bool = False):
    client = get_client()
    proc_mgr = get_process_manager()

    await message.answer("🚀 Принято!", reply_markup=get_main_reply_keyboard())
    status_msg = await message.answer(
        f"⏳ *Подготовка задачи...*\n`{prompt[:100]}`",
        parse_mode="Markdown",
    )

    proc_info = await proc_mgr.get_status()
    if not proc_info.is_running:
        await status_msg.edit_text(
            "⏳ *Antigravity не запущен. Автоматически запускаю среду на ПК...*\nПожалуйста, подождите.",
            parse_mode="Markdown",
        )
        proc_info = await proc_mgr.launch(timeout_sec=30.0)
        if not proc_info.is_running:
            await status_msg.edit_text(
                "❌ *Не удалось запустить Antigravity на ПК.*\n"
                "Пожалуйста, проверьте работу приложения на компьютере.",
                parse_mode="Markdown",
                reply_markup=get_power_keyboard(is_running=False),
            )
            return
        await status_msg.edit_text(
            f"🟢 *Antigravity успешно запущен!*\nПередаю задачу...\n`{prompt[:100]}`",
            parse_mode="Markdown",
        )

    user_id = message.from_user.id if message.from_user else 0
    should_start_new = force_new or (user_id in _force_new_session_users)
    if user_id in _force_new_session_users:
        _force_new_session_users.discard(user_id)

    try:
        if should_start_new:
            cascade_id = await client.start_cascade(prompt, workspace_path=settings.default_workspace)
        else:
            active_cid = await client.get_latest_active_cascade_id()
            if active_cid:
                cascade_id = active_cid
                await client.send_message(cascade_id, prompt)
            else:
                cascade_id = await client.start_cascade(prompt, workspace_path=settings.default_workspace)

        await status_msg.edit_text(
            f"⏳ *Задача запущена в Antigravity.*\n🎯 *Запрос:* {prompt[:100]}\n\nПодключаюсь к потоку выполнения...",
            parse_mode="Markdown",
            reply_markup=get_running_task_keyboard(cascade_id),
        )

        reporter = LiveReporter(bot, client, account_manager=get_account_manager())
        tracker_task = asyncio.create_task(reporter.track_task(message.chat.id, status_msg, cascade_id, prompt))
        _active_trackers[cascade_id] = tracker_task

    except Exception as e:
        logger.error("Failed to start task in Antigravity: %s", e, exc_info=True)
        await status_msg.edit_text(f"❌ *Ошибка запуска задачи:* `{e}`", parse_mode="Markdown")


# ----------------- Typed Callback Handlers -----------------

@router.callback_query(PowerCallback.filter())
async def cb_power(cb: CallbackQuery, callback_data: PowerCallback):
    proc_mgr = get_process_manager()
    client = get_client()
    action = callback_data.action

    if action == "launch":
        await cb.answer("Запускаю Antigravity...")
        status = await proc_mgr.get_status()
        if status.is_running:
            await cb.message.edit_text(
                f"🟢 *Antigravity уже запущен!*\n• PID: `{status.main_pid}`\n• Порт: `{status.rpc_port}`",
                parse_mode="Markdown",
                reply_markup=get_power_keyboard(is_running=True),
            )
            return

        info = await proc_mgr.launch(timeout_sec=30.0)
        if info.is_running:
            await cb.message.edit_text(
                f"✅ *Antigravity успешно запущен!*\n• Главный PID: `{info.main_pid}`\n• Порт: `{info.rpc_port}`",
                parse_mode="Markdown",
                reply_markup=get_power_keyboard(is_running=True),
            )
        else:
            await cb.message.edit_text(
                "❌ *Не удалось запустить Antigravity.* Убедитесь, что приложение установлено на ПК.",
                parse_mode="Markdown",
                reply_markup=get_power_keyboard(is_running=False),
            )

    elif action == "stop":
        is_task_running = await _is_task_running(client)
        if is_task_running:
            await cb.answer("Внимание: агент выполняет задачу!", show_alert=True)
            await cb.message.edit_text(
                "⚠️ *Внимание! Сейчас агент выполняет задачу.*\n"
                "Вы уверены, что хотите принудительно остановить Antigravity?",
                parse_mode="Markdown",
                reply_markup=get_power_confirm_keyboard(action="stop"),
            )
        else:
            await cb.answer("Останавливаю Antigravity...")
            stopped = await proc_mgr.stop(graceful_timeout=5.0, force=True)
            if stopped:
                await cb.message.edit_text(
                    "🛑 *Среда Antigravity полностью остановлена.*\nВсе связанные процессы и порты освобождены.",
                    parse_mode="Markdown",
                    reply_markup=get_power_keyboard(is_running=False),
                )
            else:
                await cb.message.edit_text(
                    "⚠️ *Некоторые процессы Antigravity не удалось завершить.*",
                    parse_mode="Markdown",
                    reply_markup=get_power_keyboard(is_running=False),
                )

    elif action == "confirm_stop":
        await cb.answer("Принудительная остановка...")
        for cid, t in list(_active_trackers.items()):
            t.cancel()
        _active_trackers.clear()
        stopped = await proc_mgr.stop(graceful_timeout=5.0, force=True)
        if stopped:
            await cb.message.edit_text(
                "🛑 *Среда Antigravity принудительно остановлена.*\nВсе процессы завершены, порты освобождены.",
                parse_mode="Markdown",
                reply_markup=get_power_keyboard(is_running=False),
            )
        else:
            await cb.message.edit_text(
                "⚠️ *Не все процессы удалось завершить принудительно.*",
                parse_mode="Markdown",
                reply_markup=get_power_keyboard(is_running=False),
            )

    elif action in ("cancel", "cancel_stop"):
        await cb.answer("Остановка отменена", show_alert=False)
        status = await proc_mgr.get_status()
        await cb.message.edit_text(
            f"🟢 *Antigravity продолжает работу.*\n• PID: `{status.main_pid}`\n• Порт: `{status.rpc_port}`",
            parse_mode="Markdown",
            reply_markup=get_power_keyboard(is_running=status.is_running),
        )

    elif action == "restart":
        await cb.answer("Перезапуск Antigravity...")
        await cb.message.edit_text("🔄 *Останавливаю процессы Antigravity...*", parse_mode="Markdown")
        await proc_mgr.stop(graceful_timeout=5.0, force=True)
        await asyncio.sleep(1.0)
        await cb.message.edit_text("🚀 *Запускаю новый инстанс Antigravity...*", parse_mode="Markdown")
        info = await proc_mgr.launch(timeout_sec=30.0)
        if info.is_running:
            await cb.message.edit_text(
                f"✅ *Antigravity успешно перезапущен!*\n• Главный PID: `{info.main_pid}`\n• Порт: `{info.rpc_port}`",
                parse_mode="Markdown",
                reply_markup=get_power_keyboard(is_running=True),
            )
        else:
            await cb.message.edit_text(
                "❌ *Не удалось перезапустить Antigravity.*",
                parse_mode="Markdown",
                reply_markup=get_power_keyboard(is_running=False),
            )


@router.callback_query(AutoRotCallback.filter())
async def cb_autorot(cb: CallbackQuery, callback_data: AutoRotCallback):
    account_mgr = get_account_manager()
    if callback_data.action == "toggle":
        current = account_mgr.is_auto_rotation_enabled()
        new_state = not current
        account_mgr.set_auto_rotation(new_state)
        status_str = "🟢 ВКЛЮЧЕНА" if new_state else "🔴 ВЫКЛЮЧЕНА"
        await cb.answer(f"Авто-ротация: {status_str}", show_alert=False)

        # Update text/markup depending on current view
        msg_text = cb.message.text or ""
        if "квот" in msg_text.lower():
            client = get_client()
            group_quotas = None
            models_quota = None
            try:
                group_quotas = await client.get_parsed_quota_summary()
            except Exception:
                pass
            try:
                models_quota = await client.get_parsed_available_models()
            except Exception:
                pass
            accounts = await account_mgr.list_accounts()
            active = await account_mgr.get_active_account()
            new_text = format_quota_message(
                accounts=accounts,
                active_email=active.email if active else None,
                autorot_enabled=new_state,
                group_quotas=group_quotas,
                models_quota=models_quota,
            )
            try:
                await cb.message.edit_text(new_text, parse_mode="Markdown", reply_markup=get_quota_keyboard(autorot_enabled=new_state))
            except Exception:
                pass
        elif "аккаунт" in msg_text.lower():
            accounts = await account_mgr.list_accounts()
            active = await account_mgr.get_active_account()
            kb = get_accounts_keyboard(accounts, active_email=active.email if active else None, autorot_enabled=new_state)
            try:
                await cb.message.edit_reply_markup(reply_markup=kb)
            except Exception:
                pass
        else:
            text = (
                f"🔁 *Управление автоматической ротацией аккаунтов*\n\n"
                f"• Текущее состояние: *{status_str}*\n\n"
                f"{'При исчерпании квот (429) бот автоматически сменит профиль на следующий готовый.' if new_state else 'При 429 авто-ротация заблокирована (требуется ручной выбор).'}"
            )
            try:
                await cb.message.edit_text(text, parse_mode="Markdown", reply_markup=get_autorotate_keyboard(new_state))
            except Exception:
                pass


@router.callback_query(AccountCallback.filter())
async def cb_account(cb: CallbackQuery, callback_data: AccountCallback):
    account_mgr = get_account_manager()
    action = callback_data.action

    if action == "select":
        account_id = callback_data.account_id
        accounts = await account_mgr.list_accounts()

        target_acc = None
        for idx, acc in enumerate(accounts):
            if acc.id and acc.id == account_id:
                target_acc = acc
                break
            if acc.email == account_id:
                target_acc = acc
                break
            if account_id == f"idx_{idx}":
                target_acc = acc
                break

        target_email = target_acc.email if target_acc else account_id
        if not target_email or "@" not in target_email:
            await cb.answer("Не удалось определить выбранный аккаунт.", show_alert=True)
            return

        await cb.answer(f"Переключаю на {target_email}...", show_alert=False)
        success = await account_mgr.switch_account(target_email)
        if success:
            updated_accounts = await account_mgr.list_accounts()
            autorot_enabled = account_mgr.is_auto_rotation_enabled()
            kb = get_accounts_keyboard(updated_accounts, active_email=target_email, autorot_enabled=autorot_enabled)
            text = (
                f"✅ *Активный аккаунт успешно переключен!*\n\n"
                f"• Текущий профиль: `{target_email}`\n\n"
                f"Выберите другой аккаунт при необходимости:"
            )
            try:
                await cb.message.edit_text(text, parse_mode="Markdown", reply_markup=kb)
            except Exception:
                pass
        else:
            await cb.answer(f"❌ Ошибка переключения на {target_email}", show_alert=True)

    elif action == "list":
        accounts = await account_mgr.list_accounts()
        active = await account_mgr.get_active_account()
        autorot_enabled = account_mgr.is_auto_rotation_enabled()
        text = (
            "👥 *Управление аккаунтами Antigravity*\n\n"
            "Выберите профиль для переключения:"
        )
        kb = get_accounts_keyboard(accounts, active_email=active.email if active else None, autorot_enabled=autorot_enabled)
        await cb.answer()
        try:
            await cb.message.edit_text(text, parse_mode="Markdown", reply_markup=kb)
        except Exception:
            await cb.message.answer(text, parse_mode="Markdown", reply_markup=kb)

    elif action == "refresh":
        accounts = await account_mgr.list_accounts()
        active = await account_mgr.get_active_account()
        autorot_enabled = account_mgr.is_auto_rotation_enabled()
        kb = get_accounts_keyboard(accounts, active_email=active.email if active else None, autorot_enabled=autorot_enabled)
        await cb.answer("Список аккаунтов обновлен")
        try:
            await cb.message.edit_reply_markup(reply_markup=kb)
        except Exception:
            pass


@router.callback_query(QuotaCallback.filter())
async def cb_quota(cb: CallbackQuery, callback_data: QuotaCallback):
    account_mgr = get_account_manager()
    client = get_client()

    accounts = await account_mgr.list_accounts()
    active = await account_mgr.get_active_account()
    autorot_enabled = account_mgr.is_auto_rotation_enabled()

    group_quotas = None
    models_quota = None
    try:
        group_quotas = await client.get_parsed_quota_summary()
    except Exception:
        pass
    try:
        models_quota = await client.get_parsed_available_models()
    except Exception:
        pass

    text = format_quota_message(
        accounts=accounts,
        active_email=active.email if active else None,
        autorot_enabled=autorot_enabled,
        group_quotas=group_quotas,
        models_quota=models_quota,
    )
    if callback_data.action == "refresh":
        await cb.answer("Статистика квот обновлена")
    else:
        await cb.answer()

    try:
        await cb.message.edit_text(text, parse_mode="Markdown", reply_markup=get_quota_keyboard(autorot_enabled=autorot_enabled))
    except Exception:
        pass


# ----------------- Legacy Fallback Callbacks -----------------

@router.callback_query(F.data == "launch_antigravity")
async def cb_launch_legacy(cb: CallbackQuery):
    proc_mgr = get_process_manager()
    status = await proc_mgr.get_status()
    if status.is_running:
        await cb.answer("Antigravity уже запущен!", show_alert=True)
        return

    await cb.answer("Запускаю Antigravity...")
    status_msg = await cb.message.answer(
        "🚀 *Запускаю Antigravity на ПК...*\nОжидаю инициализации language_server...",
        parse_mode="Markdown",
    )
    info = await proc_mgr.launch(timeout_sec=30.0)
    if info.is_running:
        await status_msg.edit_text(
            f"🟢 *Antigravity успешно запущен и готов к работе!*\n• PID: `{info.main_pid}`\n• Порт: `{info.rpc_port}`",
            parse_mode="Markdown",
            reply_markup=get_power_keyboard(is_running=True),
        )
    else:
        await status_msg.edit_text(
            "❌ *Не удалось запустить Antigravity.*\nПроверьте путь к приложению.",
            parse_mode="Markdown",
            reply_markup=get_power_keyboard(is_running=False),
        )


@router.callback_query(F.data == "reset_context")
async def cb_reset_context(cb: CallbackQuery):
    if cb.from_user:
        _force_new_session_users.add(cb.from_user.id)
    await cb.answer("Контекст сброшен! Следующая задача будет в новом диалоге.", show_alert=True)
    await cb.message.answer(
        "🔄 *Контекст успешно сброшен!*\nСледующая отправленная вами задача начнётся в чистом диалоге.",
        parse_mode="Markdown",
        reply_markup=get_main_reply_keyboard(),
    )


@router.callback_query(F.data.startswith("cancel:"))
async def cb_cancel(cb: CallbackQuery):
    cascade_id = cb.data.split(":", 1)[1]
    client = get_client()
    try:
        await client.cancel_cascade(cascade_id)
        if cascade_id in _active_trackers:
            _active_trackers[cascade_id].cancel()
        await cb.answer("Задача остановлена", show_alert=True)
    except Exception as e:
        await cb.answer(f"Ошибка: {e}", show_alert=True)


@router.callback_query(F.data.startswith("status:"))
async def cb_status(cb: CallbackQuery):
    cascade_id = cb.data.split(":", 1)[1]
    client = get_client()
    try:
        if cascade_id == "current":
            active_cid = await client.get_latest_active_cascade_id()
            if not active_cid:
                await cb.answer("Нет активной сессии", show_alert=True)
                return
            cascade_id = active_cid

        data = await client.get_trajectory(cascade_id)
        status = data.get("status", "UNKNOWN")
        steps = data.get("trajectory", {}).get("steps", [])
        await cb.answer(f"Статус: {status} | Шагов: {len(steps)}", show_alert=True)
    except Exception as e:
        await cb.answer(f"Ошибка статуса: {e}", show_alert=True)


@router.callback_query(F.data == "screen")
async def cb_screen(cb: CallbackQuery):
    await cb.answer("Снимаю скриншот...")
    try:
        img_bytes = await SystemTools.capture_screenshot()
        photo = BufferedInputFile(img_bytes, filename="screen.jpg")
        await cb.message.answer_photo(photo, caption="📸 Монитор вашего ПК в реальном времени", reply_markup=get_main_reply_keyboard())
    except Exception as e:
        await cb.message.answer(f"❌ Ошибка скриншота: `{e}`", parse_mode="Markdown")


@router.callback_query(F.data == "metrics")
async def cb_metrics(cb: CallbackQuery):
    await cb.answer()
    m = SystemTools.get_system_metrics()
    disks_info = "\n".join([
        f"  • *{drive}*: свободно {info['free_gb']} GB из {info['total_gb']} GB ({info['percent_free']}%)"
        for drive, info in m["disks"].items()
    ])
    text = (
        f"📊 *Метрики системы Windows 11:*\n\n"
        f"• *Загрузка CPU:* {m['cpu_percent']}%\n"
        f"• *Использование RAM:* {m['ram_used_gb']} GB / {m['ram_total_gb']} GB ({m['ram_percent']}%)\n"
        f"• *Диски:*\n{disks_info}"
    )
    await cb.message.answer(text, parse_mode="Markdown", reply_markup=get_main_reply_keyboard())


@router.callback_query(F.data == "diff")
async def cb_diff(cb: CallbackQuery):
    await cb.answer()
    diff = await SystemTools.get_git_diff(settings.default_workspace)
    if len(diff) > 3500:
        diff = diff[:3400] + "\n...[Diff обрезан]"
    await cb.message.answer(f"📄 *Git статус (`{settings.default_workspace}`):*\n```\n{diff}\n```", parse_mode="Markdown", reply_markup=get_main_reply_keyboard())


@router.callback_query(F.data == "sessions")
async def cb_sessions(cb: CallbackQuery):
    await cb.answer()
    client = get_client()
    try:
        summaries = await client.get_all_trajectories()
        lines = ["📂 *Недавние диалоги Antigravity:*\n"]
        for cid, info in list(summaries.items())[:10]:
            title = info.get("annotations", {}).get("title") or info.get("summary", "")[:40] or "Без названия"
            status = "⚡ Выполняется" if "RUNNING" in info.get("status", "") else "Готов"
            lines.append(f"• *{title}*\n  ID: `{cid[:8]}...` | {status}")
        await cb.message.answer("\n".join(lines), parse_mode="Markdown", reply_markup=get_main_reply_keyboard())
    except Exception as e:
        await cb.message.answer(f"❌ Ошибка получения сессий: `{e}`", parse_mode="Markdown")
