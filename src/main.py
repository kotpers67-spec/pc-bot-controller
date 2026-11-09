import asyncio
import logging
import os
import sys
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import BotCommand

# Add project root to sys.path so imports work cleanly
project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if project_root not in sys.path:
    sys.path.insert(0, project_root)

from src.core.config import settings
from src.bot.handlers import router
from src.bot.security import SecurityMiddleware
from src.core.discovery import AntigravityDiscovery
from src.bot.proxy import resolve_telegram_proxy, create_bot_session

# Setup logging
log_dir = os.path.join(project_root, "logs")
os.makedirs(log_dir, exist_ok=True)
log_file = os.path.join(log_dir, "bot.log")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler(log_file, encoding="utf-8")
    ]
)
logger = logging.getLogger("antigravity_bot")


async def set_bot_commands(bot: Bot):
    commands = [
        BotCommand(command="start", description="Главное меню и кнопки"),
        BotCommand(command="launch", description="Включить Antigravity на ПК"),
        BotCommand(command="stop", description="Выключить Antigravity на ПК"),
        BotCommand(command="quota", description="Детальная статистика квот"),
        BotCommand(command="accounts", description="Выбор активного аккаунта"),
        BotCommand(command="autorotate", description="Тумблер авто-ротации квот"),
        BotCommand(command="status", description="Статус связи с Antigravity"),
        BotCommand(command="new", description="Запустить задачу в новом диалоге"),
        BotCommand(command="reset", description="Сбросить контекст диалога"),
        BotCommand(command="screen", description="Скриншот экрана ПК"),
        BotCommand(command="metrics", description="Нагрузка CPU, RAM, дисков"),
        BotCommand(command="diff", description="Git изменения в проекте"),
        BotCommand(command="cmd", description="Выполнить PowerShell команду"),
        BotCommand(command="sessions", description="Список диалогов Antigravity"),
        BotCommand(command="cancel", description="Остановить текущую задачу"),
    ]
    await bot.set_my_commands(commands)


async def main():
    logger.info("Starting Antigravity Telegram Remote Controller...")
    logger.info("Project workspace: %s", settings.default_workspace)
    logger.info("Authorized Admins: %s", settings.admin_user_ids)

    # Initial check for Antigravity instance
    discovery = AntigravityDiscovery()
    instance = await discovery.get_instance()
    if instance:
        logger.info("Antigravity detected at %s (PID: %d)", instance.base_url, instance.pid)
    else:
        logger.warning("Antigravity is not currently running. The bot will poll and auto-connect when it starts.")

    # Resolve proxy configuration (R2)
    proxy_url = resolve_telegram_proxy()
    bot_session = create_bot_session(proxy_url)

    # Initialize bot and dispatcher
    bot = Bot(
        token=settings.telegram_bot_token,
        session=bot_session,
        default=DefaultBotProperties(parse_mode=ParseMode.MARKDOWN)
    )
    dp = Dispatcher()

    # Register Security Middleware
    dp.message.middleware(SecurityMiddleware())
    dp.callback_query.middleware(SecurityMiddleware())

    # Include routers
    dp.include_router(router)

    # Register menu commands
    try:
        await set_bot_commands(bot)
    except Exception as e:
        logger.warning("Could not set bot commands: %s", e)

    logger.info("Bot is ready. Starting polling loop...")
    try:
        # Delete webhook if any was set previously to allow polling
        await bot.delete_webhook(drop_pending_updates=True)
        await dp.start_polling(bot, allowed_updates=["message", "callback_query"])
    finally:
        await bot.session.close()
        logger.info("Bot session closed.")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logger.info("Bot stopped by user.")
