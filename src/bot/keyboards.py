from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, ReplyKeyboardMarkup, KeyboardButton

def get_main_reply_keyboard() -> ReplyKeyboardMarkup:
    """
    Постоянное нижнее меню быстрых кнопок в Telegram
    """
    return ReplyKeyboardMarkup(
        keyboard=[
            [
                KeyboardButton(text="🚀 Новая задача"),
                KeyboardButton(text="🔄 Сброс контекста")
            ],
            [
                KeyboardButton(text="📊 Статус"),
                KeyboardButton(text="📸 Скриншот")
            ],
            [
                KeyboardButton(text="💻 Нагрузка ПК"),
                KeyboardButton(text="📄 Git Diff")
            ]
        ],
        resize_keyboard=True,
        persistent=True
    )

def get_running_task_keyboard(cascade_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="🛑 Прервать", callback_data=f"cancel:{cascade_id}"),
            InlineKeyboardButton(text="🔄 Статус", callback_data=f"status:{cascade_id}"),
            InlineKeyboardButton(text="📸 Экран", callback_data="screen")
        ]
    ])

def get_completed_task_keyboard(cascade_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="🔄 Сброс контекста", callback_data="reset_context"),
            InlineKeyboardButton(text="📸 Скриншот", callback_data="screen")
        ],
        [
            InlineKeyboardButton(text="📄 Git Diff", callback_data="diff"),
            InlineKeyboardButton(text="📂 Сессии", callback_data="sessions")
        ]
    ])

def get_disconnected_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="🚀 Запустить Antigravity на ПК", callback_data="launch_antigravity")
        ],
        [
            InlineKeyboardButton(text="📸 Скриншот экрана", callback_data="screen"),
            InlineKeyboardButton(text="💻 Нагрузка ПК", callback_data="metrics")
        ]
    ])

def get_main_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="📊 Статус Antigravity", callback_data="status:current"),
            InlineKeyboardButton(text="📸 Скриншот экрана", callback_data="screen")
        ],
        [
            InlineKeyboardButton(text="🔄 Сброс контекста", callback_data="reset_context"),
            InlineKeyboardButton(text="📂 Список диалогов", callback_data="sessions")
        ]
    ])
