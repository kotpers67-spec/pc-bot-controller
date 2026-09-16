import logging
from typing import Callable, Dict, Any, Awaitable
from aiogram import BaseMiddleware
from aiogram.types import Message, CallbackQuery, TelegramObject
from src.core.config import settings

logger = logging.getLogger(__name__)

class SecurityMiddleware(BaseMiddleware):
    """
    OWASP Access Control Middleware:
    Enforces a strict whitelist of Telegram User IDs for both Messages and CallbackQueries.
    """
    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: Dict[str, Any]
    ) -> Any:
        user = getattr(event, "from_user", None)
        if not user:
            return await handler(event, data)

        if settings.admin_user_ids and user.id not in settings.admin_user_ids:
            logger.warning("Unauthorized access attempt by user_id=%d (@%s, %s)", user.id, user.username, user.full_name)
            reject_text = f"⛔ *Доступ запрещён.*\nВаш Telegram ID: `{user.id}` не входит в список разрешённых администраторов."
            if isinstance(event, Message):
                await event.answer(reject_text, parse_mode="Markdown")
            elif isinstance(event, CallbackQuery):
                await event.answer("Доступ запрещен.", show_alert=True)
            return

        return await handler(event, data)
