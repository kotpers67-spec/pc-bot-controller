import asyncio
import logging
import os
import sys
import msvcrt
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import BotCommand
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
from src.core.gemini_client import get_gemini_client, generate_with_gemini, cleanup_gemini_client
from src.bot.proxy import resolve_telegram_proxy, resolve_telegram_api_base, create_bot_session, select_working_route
from src.bot.keyboards import get_main_reply_keyboard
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
async def notify_startup(bot: Bot):
\
\
\
    if not settings.admin_user_ids:
        return
    text = (
        "🟢 *Бот управления ПК запущен и онлайн!*\n\n"
        "• Приём сообщений и команд: *АКТИВЕН*\n"
        "• Пульт управления: готов к работе\n\n"
        "_Уведомление отправлено без звука._"
    )
    reply_kb = get_main_reply_keyboard()
    for admin_id in settings.admin_user_ids:
        try:
            await bot.send_message(
                chat_id=admin_id,
                text=text,
                parse_mode=ParseMode.MARKDOWN,
                disable_notification=True,
                reply_markup=reply_kb,
            )
            logger.info("Silent startup notification sent to admin %d", admin_id)
        except Exception as err:
            logger.warning("Failed to send silent startup notification to admin %d: %s", admin_id, err)
def acquire_single_instance_lock():
\
\
\
    data_dir = os.path.join(project_root, "data")
    os.makedirs(data_dir, exist_ok=True)
    lock_path = os.path.join(data_dir, "bot.lock")
    try:
        f = open(lock_path, "a+")
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        f.seek(0)
        f.truncate()
        f.write(f"PID: {os.getpid()}\n")
        f.flush()
        return f
    except (OSError, IOError):
        return None
async def set_bot_commands(bot: Bot):
    commands = [
        BotCommand(command="start", description="Главное меню и пульт"),
        BotCommand(command="widget", description="Интерактивный live-виджет"),
        BotCommand(command="antigravity", description="Управление Antigravity"),
        BotCommand(command="opencode", description="Управление OpenCode (вкл/выкл)"),
        BotCommand(command="launch", description="Включить Antigravity"),
        BotCommand(command="stop", description="Выключить Antigravity"),
        BotCommand(command="quota", description="Статистика квот и лимитов"),
        BotCommand(command="accounts", description="Выбор Google-аккаунта"),
        BotCommand(command="autorotate", description="Тумблер авто-ротации"),
        BotCommand(command="status", description="Состояние ПК и служб"),
        BotCommand(command="screen", description="Снимок экрана монитора"),
        BotCommand(command="apps", description="Автопоиск OpenRGB/Antigravity/OpenCode"),
        BotCommand(command="run", description="Запустить любую программу на ПК"),
        BotCommand(command="cmd", description="Выполнить команду PowerShell"),
        BotCommand(command="panic", description="Сбросить всё (Паника)"),
    ]
    await bot.set_my_commands(commands)
async def wait_and_init_telegram(bot: Bot, shutdown_event: asyncio.Event) -> bool:
\
\
\
\
    delay = 2.0
    while not shutdown_event.is_set():
        try:
            logger.info("Verifying Telegram API connectivity...")
            me = await bot.get_me()
            logger.info("Successfully connected to Telegram API as @%s (ID: %d)", me.username, me.id)
            try:
                await bot.delete_webhook(drop_pending_updates=True)
                logger.info("Webhook reset, pending updates cleared.")
            except Exception as w_err:
                logger.warning("Non-fatal webhook cleanup notice: %s", w_err)
            try:
                await set_bot_commands(bot)
                logger.info("Bot commands registered successfully.")
            except Exception as cmd_err:
                logger.warning("Could not set bot commands: %s", cmd_err)
            return True
        except Exception as exc:
            logger.warning(
                "Telegram API unreachable yet (%s). Retrying in %.1f s...",
                exc, delay
            )
            try:
                await asyncio.wait_for(shutdown_event.wait(), timeout=delay)
                return False
            except asyncio.TimeoutError:
                pass
            delay = min(delay * 1.5, 30.0)
    return False
async def main():
    logger.info("Starting Antigravity Telegram Remote Controller...")
    logger.info("Project workspace: %s", settings.default_workspace)
    logger.info("Authorized Admins: %s", settings.admin_user_ids)
    discovery = AntigravityDiscovery()
    instance = await discovery.get_instance()
    if instance:
        logger.info("Antigravity detected at %s (PID: %d)", instance.base_url, instance.pid)
    else:
        logger.warning("Antigravity is not currently running. The bot will poll and auto-connect when it starts.")
    chosen_route, _ = await select_working_route(token=settings.telegram_bot_token)
    if chosen_route:
        proxy_url = chosen_route.proxy_url
        api_base = chosen_route.api_base
        logger.info(
            "Selected Telegram bypass route [%s]: %s (proxy=%s, api_base=%s)",
            chosen_route.mode,
            chosen_route.label,
            proxy_url or "none",
            api_base or "official",
        )
        bot_session = create_bot_session(proxy_url=proxy_url, api_base=api_base)
    else:
        api_base = resolve_telegram_api_base()
        proxy_url = resolve_telegram_proxy() if not api_base else None
        bot_session = create_bot_session(proxy_url=proxy_url, api_base=api_base)
    bot = Bot(
        token=settings.telegram_bot_token,
        session=bot_session,
        default=DefaultBotProperties(parse_mode=ParseMode.MARKDOWN)
    )
    gemini_api_key = settings.gemini_api_key
    if gemini_api_key:
        try:
            from src.core.gemini_client import get_gemini_client
            gemini_client = await get_gemini_client(
                api_key=gemini_api_key,
                use_proxy=True,                                            
                use_vpn=False
            )
            logger.info("Gemini API client initialized with proxy support")
        except Exception as e:
            logger.warning("Failed to initialize Gemini client: %s", e)
    else:
        logger.info("Gemini API key not configured - Gemini features disabled")
    dp = Dispatcher()
    dp.message.middleware(SecurityMiddleware())
    dp.callback_query.middleware(SecurityMiddleware())
    @dp.update.outer_middleware()
    async def _widget_query_middleware(handler, event, data):
        extra = getattr(event, "model_extra", None) or {}
        wq = extra.get("widget_query")
        if wq:
            from src.bot.handlers import handle_widget_query
            await handle_widget_query(data["bot"], wq)
            return None
        return await handler(event, data)
    dp.include_router(router)
    dp.startup.register(notify_startup)
    shutdown_event = asyncio.Event()
    _last_proxy_restart = 0.0
    async def _heal_proxy_if_needed(reason: str):
        nonlocal _last_proxy_restart
        import time as _time
        now = _time.monotonic()
        if now - _last_proxy_restart < 15.0:
            return
        _last_proxy_restart = now
        from src.services.proxy_service import restart_local_proxy
        logger.warning("Proxy self-healing triggered (%s). Restarting ciadpi...", reason)
        await asyncio.to_thread(restart_local_proxy, 10800)
    @dp.errors()
    async def _global_error_handler(event):
        exc = getattr(event, "exception", None)
        if exc and any(k in repr(exc) for k in ("ProxyError", "Host unreachable", "ClientOSError", "ProxyConnectionError")):
            await _heal_proxy_if_needed(type(exc).__name__)
        return False
    async def _proxy_watchdog():
        if not proxy_url:
            return
        from src.services.proxy_service import ensure_local_proxy_running
        fail_streak = 0
        tick = 0
        while not shutdown_event.is_set():
            try:
                await asyncio.to_thread(ensure_local_proxy_running, 10800)
                tick += 1
                if tick % 3 == 0:
                    try:
                        await asyncio.wait_for(bot.get_me(), timeout=6.0)
                        fail_streak = 0
                    except Exception as ping_ex:
                        fail_streak += 1
                        logger.warning("Proxy healthcheck failed (%d/2): %s", fail_streak, ping_ex)
                        if fail_streak >= 2:
                            fail_streak = 0
                            await _heal_proxy_if_needed("2 consecutive Telegram ping failures")
            except Exception as ex:
                logger.debug("Proxy watchdog error: %s", ex)
            try:
                await asyncio.wait_for(shutdown_event.wait(), timeout=10.0)
            except asyncio.TimeoutError:
                pass
    watchdog_task = asyncio.create_task(_proxy_watchdog())
    from src.services.webapp_server import WebAppServer
    from src.core.account_manager import AccountManager
    acc_mgr = AccountManager()
    webapp_server = WebAppServer(discovery_service=discovery, account_manager=acc_mgr, port=settings.webapp_port)
    try:
        await webapp_server.start()
    except Exception as ex:
        logger.warning("Could not start WebApp server: %s", ex)
    async def _account_autocapture_loop():
        while not shutdown_event.is_set():
            try:
                res = await acc_mgr.capture_active_account()
                if res:
                    acc, is_new = res
                    if is_new:
                        logger.info("Auto-captured new Antigravity account: %s", acc.email)
                        for admin_id in settings.admin_user_ids:
                            try:
                                await bot.send_message(
                                    chat_id=admin_id,
                                    text=f"📥 *Автоматически захвачен новый аккаунт Antigravity:*\n`{acc.email}`",
                                    parse_mode=ParseMode.MARKDOWN,
                                    disable_notification=True,
                                )
                            except Exception:
                                pass
            except Exception as ex:
                logger.debug("Account auto-capture loop error: %s", ex)
            try:
                await asyncio.wait_for(shutdown_event.wait(), timeout=20.0)
            except asyncio.TimeoutError:
                pass
    autocapture_task = asyncio.create_task(_account_autocapture_loop())
    from src.core.antigravity_client import AntigravityClient
    from src.core.quota_watchdog import QuotaWatchdog
    async def _notify_quota_admins(text: str, reply_markup=None):
        for admin_id in settings.admin_user_ids:
            try:
                await bot.send_message(
                    chat_id=admin_id,
                    text=text,
                    parse_mode=ParseMode.MARKDOWN,
                    reply_markup=reply_markup,
                )
            except Exception:
                pass
    quota_watchdog = QuotaWatchdog(
        account_manager=acc_mgr,
        client=AntigravityClient(discovery=discovery),
        notify_admins=_notify_quota_admins,
    )
    quota_watchdog_task = asyncio.create_task(quota_watchdog.run_loop(shutdown_event))
    try:
        from src.services.light_service import ensure_pc_sync_running
        await asyncio.to_thread(ensure_pc_sync_running)
    except Exception as ex:
        logger.warning("Could not ensure pc_sync light agent: %s", ex)
    logger.info("Bot is ready. Starting polling supervisor...")
    try:
        while not shutdown_event.is_set():
            connected = await wait_and_init_telegram(bot, shutdown_event)
            if not connected:
                break
            try:
                logger.info("Entering Telegram update polling loop...")
                await dp.start_polling(bot, allowed_updates=["message", "callback_query", "widget_query"])
            except (asyncio.CancelledError, KeyboardInterrupt):
                break
            except Exception as p_err:
                logger.error("Polling error encountered: %s. Reconnecting in 5s...", p_err, exc_info=True)
                try:
                    await asyncio.wait_for(shutdown_event.wait(), timeout=5.0)
                except asyncio.TimeoutError:
                    pass
    finally:
        shutdown_event.set()
        try:
            await webapp_server.stop()
        except Exception:
            pass
        watchdog_task.cancel()
        autocapture_task.cancel()
        quota_watchdog_task.cancel()
        await bot.session.close()
        logger.info("Bot session closed.")
if __name__ == "__main__":
    lock_file = acquire_single_instance_lock()
    if lock_file is None:
        logger.info("Another instance of Antigravity Telegram Bot is already running. Exiting cleanly.")
        sys.exit(0)
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logger.info("Bot stopped by user.")
    except Exception as exc:
        logger.critical("Unhandled fatal exception in bot main: %s", exc, exc_info=True)
        sys.exit(1)
    finally:
        try:
            lock_file.close()
        except Exception:
            pass
