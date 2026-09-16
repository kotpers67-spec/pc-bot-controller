import asyncio
import logging
from typing import Optional, List, Dict, Any
from aiogram import Bot
from aiogram.types import Message, BufferedInputFile
from src.core.antigravity_client import AntigravityClient
from src.core.system_tools import SystemTools
from src.bot.keyboards import get_running_task_keyboard, get_completed_task_keyboard
from src.core.config import settings

logger = logging.getLogger(__name__)

class LiveReporter:
    """
    Watches an active Antigravity task in real-time.
    Updates the Telegram message dynamically with live tool execution steps
    and delivers a comprehensive completion report with screenshots.
    """
    def __init__(self, bot: Bot, client: AntigravityClient):
        self.bot = bot
        self.client = client

    async def track_task(self, chat_id: int, status_msg: Message, cascade_id: str, prompt: str):
        last_step_count = 0
        actions_log: List[str] = []
        is_finished = False
        consecutive_idle_count = 0
        max_duration_seconds = 1800  # 30 minutes safety cap
        start_time = asyncio.get_event_loop().time()

        try:
            while not is_finished:
                await asyncio.sleep(settings.step_poll_interval)
                elapsed = int(asyncio.get_event_loop().time() - start_time)

                if elapsed > max_duration_seconds:
                    await self.bot.edit_message_text(
                        chat_id=chat_id,
                        message_id=status_msg.message_id,
                        text=f"⚠️ *Время выполнения превысило 30 минут.*\nЗадача продолжается в фоне.",
                        parse_mode="Markdown"
                    )
                    break

                try:
                    data = await self.client.get_trajectory(cascade_id)
                except Exception as e:
                    logger.debug("Transient error fetching trajectory: %s", e)
                    continue

                traj = data.get("trajectory", {})
                status = data.get("status", "")
                steps = traj.get("steps", [])

                # Process new steps
                if len(steps) > last_step_count:
                    for s in steps[last_step_count:]:
                        step_type = s.get("type", "")
                        step_status = s.get("status", "")

                        if "runCommand" in s:
                            cmd = s["runCommand"].get("commandLine", "")[:60]
                            actions_log.append(f"⚡ Терминал: `{cmd}`")
                        elif "viewFile" in s:
                            f = s["viewFile"].get("absolutePath", "").split("\\")[-1]
                            actions_log.append(f"👁 Чтение: `{f}`")
                        elif "writeToFile" in s:
                            f = s["writeToFile"].get("targetFile", "").split("\\")[-1]
                            actions_log.append(f"📝 Запись: `{f}`")
                        elif "replaceFileContent" in s:
                            f = s["replaceFileContent"].get("targetFile", "").split("\\")[-1]
                            actions_log.append(f"✏️ Правка: `{f}`")

                    last_step_count = len(steps)

                    # Update Telegram message with latest progress
                    recent_actions = "\n".join(actions_log[-4:]) if actions_log else "Анализ задачи..."
                    progress_text = (
                        f"⏳ *Выполняется задача...* ({elapsed}s)\n"
                        f"🎯 *Запрос:* {prompt[:100]}\n\n"
                        f"*Последние действия:*\n{recent_actions}"
                    )
                    try:
                        await self.bot.edit_message_text(
                            chat_id=chat_id,
                            message_id=status_msg.message_id,
                            text=progress_text,
                            parse_mode="Markdown",
                            reply_markup=get_running_task_keyboard(cascade_id)
                        )
                    except Exception:
                        pass

                # Check if execution finished
                if status in ["CASCADE_RUN_STATUS_IDLE", "CASCADE_RUN_STATUS_DONE"]:
                    consecutive_idle_count += 1
                    # Ensure status is stable for at least 2 checks
                    if consecutive_idle_count >= 2:
                        is_finished = True
                else:
                    consecutive_idle_count = 0

            # Find the final planner response
            final_response = ""
            for s in reversed(steps):
                if s.get("type") == "CORTEX_STEP_TYPE_PLANNER_RESPONSE" and "plannerResponse" in s:
                    resp = s["plannerResponse"].get("response", "")
                    if resp.strip():
                        final_response = resp.strip()
                        break

            if not final_response:
                final_response = "Задача успешно завершена. Все требуемые действия выполнены."

            # Truncate response safely for Telegram limit (4096 chars)
            if len(final_response) > 3500:
                final_response = final_response[:3400] + "\n\n...[Отчет сокращен для Telegram]"

            elapsed_total = int(asyncio.get_event_loop().time() - start_time)
            summary_header = (
                f"✅ *Задача выполнена!* (Время: {elapsed_total}s, Шагов: {len(steps)})\n"
                f"━━━━━━━━━━━━━━━━━━━━\n\n"
            )
            report_text = summary_header + final_response

            await self.bot.edit_message_text(
                chat_id=chat_id,
                message_id=status_msg.message_id,
                text=report_text,
                parse_mode="Markdown",
                reply_markup=get_completed_task_keyboard(cascade_id)
            )

            # Send screenshot if configured
            if settings.auto_screenshot_on_finish:
                try:
                    img_bytes = await SystemTools.capture_screenshot()
                    photo_file = BufferedInputFile(img_bytes, filename="screen_done.jpg")
                    await self.bot.send_photo(
                        chat_id=chat_id,
                        photo=photo_file,
                        caption="📸 Состояние экрана после завершения задачи"
                    )
                except Exception as e:
                    logger.warning("Failed to auto-send screenshot: %s", e)

        except asyncio.CancelledError:
            await self.bot.edit_message_text(
                chat_id=chat_id,
                message_id=status_msg.message_id,
                text=f"🛑 *Задача была отменена пользователем.*",
                parse_mode="Markdown"
            )
        except Exception as e:
            logger.error("LiveReporter tracker error: %s", e, exc_info=True)
            try:
                await self.bot.edit_message_text(
                    chat_id=chat_id,
                    message_id=status_msg.message_id,
                    text=f"❌ *Ошибка при отслеживании задачи:* `{str(e)}`",
                    parse_mode="Markdown"
                )
            except Exception:
                pass
