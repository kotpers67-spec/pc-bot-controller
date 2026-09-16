import asyncio
import logging
from typing import Set, Dict
from aiogram import Router, F, Bot
from aiogram.filters import Command, CommandStart
from aiogram.types import Message, CallbackQuery, BufferedInputFile
from src.core.antigravity_client import AntigravityClient
from src.core.system_tools import SystemTools
from src.bot.live_reporter import LiveReporter
from src.bot.keyboards import (
    get_running_task_keyboard,
    get_completed_task_keyboard,
    get_main_menu_keyboard,
    get_main_reply_keyboard,
    get_disconnected_menu_keyboard
)
from src.core.config import settings

logger = logging.getLogger(__name__)
router = Router(name="main_router")

# Track active tracking tasks so they can be cancelled if needed
_active_trackers: Dict[str, asyncio.Task] = {}

# Users who requested a context reset / new session for their next prompt
_force_new_session_users: Set[int] = set()

def get_client() -> AntigravityClient:
    return AntigravityClient()

@router.message(CommandStart())
async def cmd_start(message: Message):
    text = (
        "👋 *Привет! Я удалённый пульт управления Antigravity на твоём ПК.*\n\n"
        "С моей помощью ты можешь ставить задачи агенту, следить за прогрессом в реальном времени "
        "и получать подробные отчёты прямо с телефона.\n\n"
        "📌 *Быстрые кнопки внизу экрана доступны всегда!*\n\n"
        "• Просто напиши задачу сообщением — я передам её в Antigravity.\n"
        "• `🚀 Новая задача` или `/new <текст>` — запустить в новом диалоге.\n"
        "• `🔄 Сброс контекста` или `/reset` — отвязать текущую сессию.\n"
        "• `📊 Статус` или `/status` — проверить статус связи с Antigravity.\n"
        "• `📸 Скриншот` или `/screen` — снимок экрана ПК в реальном времени.\n"
        "• `💻 Нагрузка ПК` или `/metrics` — мониторинг ресурсов.\n"
        "• `📄 Git Diff` или `/diff` — изменения в Git.\n"
        "• `/cmd <команда>` — выполнить PowerShell-команду на ПК.\n"
        "• `/cancel` — остановить выполнение текущей задачи."
    )
    # Send persistent reply keyboard + inline menu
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
    client = get_client()
    instance = await client.discovery.get_instance()
    if not instance:
        await message.answer(
            "⚠️ *Antigravity не запущен или недоступен.*\n"
            "Вы можете нажать кнопку ниже, чтобы запустить IDE удалённо:",
            parse_mode="Markdown",
            reply_markup=get_disconnected_menu_keyboard()
        )
        return

    active_cid = await client.get_latest_active_cascade_id()
    status_str = "Простаивает (готов к задачам)"
    title_str = "Нет активного диалога"

    if active_cid:
        summaries = await client.get_all_trajectories()
        info = summaries.get(active_cid, {})
        status_code = info.get("status", "")
        status_str = "⚡ Выполняет задачу..." if "RUNNING" in status_code else "Ожидает команды"
        title_str = info.get("annotations", {}).get("title") or info.get("summary", "")[:50] or active_cid

    is_reset = message.from_user and message.from_user.id in _force_new_session_users
    context_mode = "Чистый лист (новая сессия)" if is_reset else f"Активный: {title_str}"

    text = (
        f"🟢 *Antigravity подключен!*\n\n"
        f"• *PID:* `{instance.pid}`\n"
        f"• *Порт RPC:* `{instance.port}`\n"
        f"• *Состояние агента:* {status_str}\n"
        f"• *Режим контекста:* {context_mode}\n"
        f"• *Рабочий каталог:* `{settings.default_workspace}`"
    )
    await message.answer(text, parse_mode="Markdown", reply_markup=get_main_menu_keyboard())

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

@router.message(Command("launch"))
async def cmd_launch(message: Message):
    client = get_client()
    instance = await client.discovery.get_instance()
    if instance:
        await message.answer(f"🟢 *Antigravity уже запущен и работает!* (PID: `{instance.pid}`, порт: `{instance.port}`)", parse_mode="Markdown")
        return

    wait_msg = await message.answer("🚀 *Запускаю Antigravity на компьютере...*\nПожалуйста, подождите несколько секунд.", parse_mode="Markdown")
    inst = await client.discovery.ensure_instance(auto_launch=True, timeout=30)
    if inst:
        await wait_msg.edit_text(f"✅ *Antigravity успешно запущен!*\n• PID: `{inst.pid}`\n• Порт: `{inst.port}`\n\nТеперь вы можете отправлять любые задачи.", parse_mode="Markdown")
    else:
        await wait_msg.edit_text("❌ *Не удалось запустить Antigravity автоматически.*\nУбедитесь, что приложение установлено на ПК.", parse_mode="Markdown")

async def _handle_task_submission(message: Message, bot: Bot, prompt: str, force_new: bool = False):
    client = get_client()
    
    # Send reply keyboard in a separate brief message so it persists,
    # but keep status_msg free of ReplyKeyboardMarkup — Telegram forbids
    # editing a message with ReplyKeyboard to have InlineKeyboard.
    await message.answer("🚀 Принято!", reply_markup=get_main_reply_keyboard())
    status_msg = await message.answer(
        f"⏳ *Подготовка задачи...*\n`{prompt[:100]}`",
        parse_mode="Markdown"
    )

    instance = await client.discovery.get_instance()
    if not instance:
        await status_msg.edit_text(
            "⏳ *Antigravity не обнаружен. Автоматически запускаю IDE на ПК...*\nПожалуйста, подождите.",
            parse_mode="Markdown"
        )
        instance = await client.discovery.ensure_instance(auto_launch=True, timeout=30)
        if not instance:
            await status_msg.edit_text(
                "❌ *Не удалось обнаружить или запустить Antigravity на ПК.*\n"
                "Пожалуйста, запустите IDE вручную или повторите попытку.",
                parse_mode="Markdown",
                reply_markup=get_disconnected_menu_keyboard()
            )
            return
        await status_msg.edit_text(
            f"🟢 *Antigravity успешно запущен!*\nПередаю задачу...\n`{prompt[:100]}`",
            parse_mode="Markdown"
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
            reply_markup=get_running_task_keyboard(cascade_id)
        )

        reporter = LiveReporter(bot, client)
        tracker_task = asyncio.create_task(reporter.track_task(message.chat.id, status_msg, cascade_id, prompt))
        _active_trackers[cascade_id] = tracker_task

    except Exception as e:
        logger.error("Failed to start task in Antigravity: %s", e, exc_info=True)
        await status_msg.edit_text(f"❌ *Ошибка запуска задачи:* `{e}`", parse_mode="Markdown")

# ----------------- Callback Handlers -----------------

@router.callback_query(F.data == "launch_antigravity")
async def cb_launch_antigravity(cb: CallbackQuery):
    client = get_client()
    instance = await client.discovery.get_instance()
    if instance:
        await cb.answer("Antigravity уже запущен!", show_alert=True)
        return

    await cb.answer("Запускаю Antigravity...")
    status_msg = await cb.message.answer("🚀 *Запускаю Antigravity на ПК...*\nОжидаю инициализации language_server...", parse_mode="Markdown")
    inst = await client.discovery.ensure_instance(auto_launch=True, timeout=30)
    if inst:
        await status_msg.edit_text(
            f"🟢 *Antigravity успешно запущен и готов к работе!*\n• PID: `{inst.pid}`\n• Порт: `{inst.port}`",
            parse_mode="Markdown",
            reply_markup=get_main_menu_keyboard()
        )
    else:
        await status_msg.edit_text(
            "❌ *Не удалось запустить Antigravity.*\nПроверьте путь к приложению.",
            parse_mode="Markdown",
            reply_markup=get_disconnected_menu_keyboard()
        )

@router.callback_query(F.data == "reset_context")
async def cb_reset_context(cb: CallbackQuery):
    if cb.from_user:
        _force_new_session_users.add(cb.from_user.id)
    await cb.answer("Контекст сброшен! Следующая задача будет в новом диалоге.", show_alert=True)
    await cb.message.answer(
        "🔄 *Контекст успешно сброшен!*\nСледующая отправленная вами задача начнётся в чистом диалоге.",
        parse_mode="Markdown",
        reply_markup=get_main_reply_keyboard()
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
