import asyncio
import logging
from typing import Optional, List, Dict, Any, Set
from aiogram import Bot
from aiogram.types import Message, BufferedInputFile
from src.core.antigravity_client import AntigravityClient, is_quota_exhausted_error
from src.core.account_manager import AccountManager
from src.core.system_tools import SystemTools
from src.bot.keyboards import (
    get_running_task_keyboard,
    get_completed_task_keyboard,
    get_accounts_keyboard,
)
from src.core.config import settings

logger = logging.getLogger(__name__)


class LiveReporter:
    """
    Watches an active Antigravity task in real-time.
    Updates the Telegram message dynamically with live tool execution steps,
    intercepts 429 / RESOURCE_EXHAUSTED errors with auto-rotation or manual selection,
    and delivers a comprehensive completion report with screenshots.
    """
    def __init__(
        self,
        bot: Bot,
        client: AntigravityClient,
        account_manager: Optional[AccountManager] = None,
    ):
        self.bot = bot
        self.client = client
        self.account_manager = account_manager or AccountManager()

    async def _handle_quota_exhaustion(
        self, chat_id: int, status_msg: Message, cascade_id: str
    ) -> bool:
        """
        Handles 429 / RESOURCE_EXHAUSTED events:
        - If auto_rotation_enabled: rotates to next ready standby account, notifies user, reconnects.
        - If auto_rotation disabled: blocks auto-switch and alerts user with inline account selection.
        Returns True if rotated and should resume polling, False if halted.
        """
        is_auto = self.account_manager.is_auto_rotation_enabled()

        if is_auto:
            logger.warning(
                "RESOURCE_EXHAUSTED / 429 detected for cascade %s. Auto-rotation is ON.",
                cascade_id,
            )
            next_acc = await self.account_manager.rotate_next()
            if next_acc:
                msg_text = (
                    f"🔄 *Квота активного аккаунта исчерпана (HTTP 429 / RESOURCE_EXHAUSTED)!*\n\n"
                    f"✅ Произведено автоматическое переключение на аккаунт: `{next_acc.email}`.\n"
                    f"Языковой сервер переподключается, продолжаю выполнение задачи..."
                )
                try:
                    await self.bot.send_message(chat_id=chat_id, text=msg_text, parse_mode="Markdown")
                except Exception as e:
                    logger.error("Failed to send auto-rotation notification: %s", e)

                if hasattr(self.client.discovery, "_cached_instance"):
                    self.client.discovery._cached_instance = None
                return True
            else:
                logger.error("429 detected, but no eligible standby accounts available for rotation.")
                accounts = await self.account_manager.list_accounts()
                active_acc = await self.account_manager.get_active_account()
                kb = get_accounts_keyboard(
                    accounts,
                    active_email=active_acc.email if active_acc else None,
                    autorot_enabled=True,
                )
                alert_text = (
                    "⚠️ *Все аккаунты исчерпали квоты или находятся в режиме кулдауна!*\n\n"
                    "Автоматическая ротация не нашла готовый резервный профиль.\n"
                    "Пожалуйста, выберите аккаунт вручную или дождитесь сброса лимита:"
                )
                try:
                    await self.bot.send_message(
                        chat_id=chat_id, text=alert_text, parse_mode="Markdown", reply_markup=kb
                    )
                except Exception as e:
                    logger.error("Failed to send all accounts exhausted alert: %s", e)
                return False
        else:
            logger.warning(
                "RESOURCE_EXHAUSTED / 429 detected for cascade %s. Auto-rotation is OFF.",
                cascade_id,
            )
            accounts = await self.account_manager.list_accounts()
            active_acc = await self.account_manager.get_active_account()
            kb = get_accounts_keyboard(
                accounts,
                active_email=active_acc.email if active_acc else None,
                autorot_enabled=False,
            )
            alert_text = (
                "⚠️ *Обнаружена ошибка RESOURCE_EXHAUSTED (HTTP 429)!*\n\n"
                "Авто-ротация аккаунтов отключена (ручной режим).\n"
                "Автоматическая смена профиля заблокирована.\n\n"
                "Пожалуйста, выберите активный аккаунт для продолжения работы:"
            )
            try:
                await self.bot.send_message(
                    chat_id=chat_id, text=alert_text, parse_mode="Markdown", reply_markup=kb
                )
            except Exception as e:
                logger.error("Failed to send 429 manual switch warning: %s", e)
            return False

    async def track_task(self, chat_id: int, status_msg: Message, cascade_id: str, prompt: str):
        last_step_count = 0
        handled_quota_step_keys: Set[str] = set()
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
                        parse_mode="Markdown",
                    )
                    break

                try:
                    data = await self.client.get_trajectory(cascade_id)
                except Exception as e:
                    if is_quota_exhausted_error(e):
                        handled = await self._handle_quota_exhaustion(chat_id, status_msg, cascade_id)
                        if handled:
                            await asyncio.sleep(2.0)
                            continue
                        else:
                            is_finished = True
                            break
                    logger.debug("Transient error fetching trajectory: %s", e)
                    continue

                traj = data.get("trajectory", {})
                status = data.get("status", "")
                steps = traj.get("steps", [])

                # Check if new steps contain quota exhaustion
                has_quota_error = False
                trigger_key = None
                for idx, s in enumerate(steps[last_step_count:], start=last_step_count):
                    step_id = s.get("id") or s.get("stepId") or f"idx_{idx}"
                    if step_id in handled_quota_step_keys:
                        continue

                    err_text = s.get("errorMessage") or s.get("error") or ""
                    p_resp = s.get("plannerResponse")
                    p_err = p_resp.get("error") if isinstance(p_resp, dict) else ""

                    if (err_text and is_quota_exhausted_error(err_text)) or (p_err and is_quota_exhausted_error(p_err)):
                        has_quota_error = True
                        trigger_key = step_id
                        break

                if has_quota_error:
                    if trigger_key:
                        handled_quota_step_keys.add(trigger_key)
                    # Advance step count so historical failed step is not reprocessed
                    last_step_count = len(steps)
                    handled = await self._handle_quota_exhaustion(chat_id, status_msg, cascade_id)
                    if handled:
                        await asyncio.sleep(2.0)
                        continue
                    else:
                        is_finished = True
                        break

                # Process new steps
                if len(steps) > last_step_count:
                    for s in steps[last_step_count:]:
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
                            reply_markup=get_running_task_keyboard(cascade_id),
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
                reply_markup=get_completed_task_keyboard(cascade_id),
            )

            # Send screenshot if configured
            if settings.auto_screenshot_on_finish:
                try:
                    img_bytes = await SystemTools.capture_screenshot()
                    photo_file = BufferedInputFile(img_bytes, filename="screen_done.jpg")
                    await self.bot.send_photo(
                        chat_id=chat_id,
                        photo=photo_file,
                        caption="📸 Состояние экрана после завершения задачи",
                    )
                except Exception as e:
                    logger.warning("Failed to auto-send screenshot: %s", e)

        except asyncio.CancelledError:
            await self.bot.edit_message_text(
                chat_id=chat_id,
                message_id=status_msg.message_id,
                text=f"🛑 *Задача была отменена пользователем.*",
                parse_mode="Markdown",
            )
        except Exception as e:
            logger.error("LiveReporter tracker error: %s", e, exc_info=True)
            try:
                await self.bot.edit_message_text(
                    chat_id=chat_id,
                    message_id=status_msg.message_id,
                    text=f"❌ *Ошибка при отслеживании задачи:* `{str(e)}`",
                    parse_mode="Markdown",
                )
            except Exception:
                pass
