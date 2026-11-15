import asyncio
import logging
import os
import sys
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import BotCommand

# Add project root and src dir to sys.path so imports work cleanly
project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if project_root not in sys.path:
    sys.path.insert(0, project_root)
src_dir = os.path.join(project_root, "src")
if src_dir not in sys.path:
    sys.path.insert(0, src_dir)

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
        BotCommand(command="start", description="Главное меню и пульт"),
        BotCommand(command="widget", description="Интерактивный live-виджет"),
        BotCommand(command="antigravity", description="Управление Antigravity"),
        BotCommand(command="launch", description="Включить Antigravity"),
        BotCommand(command="stop", description="Выключить Antigravity"),
        BotCommand(command="quota", description="Статистика квот и лимитов"),
        BotCommand(command="accounts", description="Выбор Google-аккаунта"),
        BotCommand(command="autorotate", description="Тумблер авто-ротации"),
        BotCommand(command="status", description="Состояние ПК и служб"),
        BotCommand(command="screen", description="Снимок экрана монитора"),
        BotCommand(command="cmd", description="Выполнить команду PowerShell"),
        BotCommand(command="panic", description="Сбросить всё (Паника)"),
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

    # Start background proxy watchdog to guarantee 24/7 connectivity without VPN
    async def _proxy_watchdog():
        from src.services.proxy_service import ensure_local_proxy_running
        while True:
            try:
                ensure_local_proxy_running(10800)
            except Exception as ex:
                logger.debug("Proxy watchdog error: %s", ex)
            await asyncio.sleep(5)

    watchdog_task = asyncio.create_task(_proxy_watchdog())

    # Start local WebApp dashboard server
    from src.services.webapp_server import WebAppServer
    from src.core.account_manager import AccountManager
    acc_mgr = AccountManager()
    webapp_server = WebAppServer(discovery_service=discovery, account_manager=acc_mgr, port=settings.webapp_port)
    try:
        await webapp_server.start()
    except Exception as ex:
        logger.warning("Could not start WebApp server: %s", ex)

    logger.info("Bot is ready. Starting polling loop...")
    try:
        # Delete webhook if any was set previously to allow polling
        await bot.delete_webhook(drop_pending_updates=True)
        await dp.start_polling(bot, allowed_updates=["message", "callback_query"])
    finally:
        try:
            await webapp_server.stop()
        except Exception:
            pass
        watchdog_task.cancel()
        await bot.session.close()
        logger.info("Bot session closed.")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logger.info("Bot stopped by user.")
