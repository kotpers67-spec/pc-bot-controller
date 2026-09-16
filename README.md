# 🤖 Antigravity Telegram Remote Controller

Промышленный Telegram-бот на Python (**aiogram 3** / **asyncio**) для удалённого управления средой **Antigravity**, автономного выполнения инженерных задач, отслеживания прогресса в реальном времени и получения отчётов со скриншотами на мобильный телефон.

Проект разработан по стандартам **Senior AI Software Engineer & Agentic Orchestrator** и полностью изолирован на диске **`F:\Projects\antigravity-tg-bot`**.

---

## 🌟 Основные возможности

1. **Прямое подключение к Antigravity (Zero-Config ConnectRPC)**:
   - Автоматически находит запущенный процесс `language_server.exe`.
   - На лету считывает динамический CSRF-токен и рабочий HTTPS-порт.
   - Работает бесшовно при перезапуске IDE Antigravity.
2. **Живой стриминг прогресса (Live Reporter)**:
   - Транслирует шаги агента в Telegram: запуск терминальных команд, чтение и правку файлов.
   - По завершении присылает структурированный отчет и скриншот экрана ПК.
3. **Безопасность корпоративного уровня (OWASP)**:
   - Доступ строго по белому списку `ADMIN_USER_IDS`. Любые посторонние запросы отсекаются на уровне middleware.
   - Секретные токены хранятся исключительно в `.env`.
4. **Удалённый системный пульт**:
   - `/screen` — снимок экрана монитора в реальном времени.
   - `/cmd <команда>` — выполнение PowerShell-команд на ПК с возвратом вывода.
   - `/metrics` — загрузка CPU, оперативной памяти и свободное место на дисках `C:` и `F:`.
   - `/diff` — статус и дифф измененных файлов в репозитории.
   - `/cancel` — моментальная отмена зависшей или ошибочной задачи.

---

## 📁 Структура проекта

```
F:\Projects\antigravity-tg-bot\
├── .env                  # Локальные настройки и секреты (токен, админы)
├── .env.example          # Пример конфигурации
├── pyproject.toml        # Зависимости и параметры сборки
├── start_bot.bat         # Скрипт запуска в один клик
├── src\
│   ├── main.py           # Точка входа, жизненный цикл бота
│   ├── core\
│   │   ├── config.py     # Валидация настроек через Pydantic Settings
│   │   ├── discovery.py  # Авто-обнаружение процесса и портов Antigravity
│   │   ├── antigravity_client.py # ConnectRPC клиент к language_server
│   │   └── system_tools.py # Захват экрана, PowerShell, метрики
│   └── bot\
│       ├── handlers.py   # Обработчики команд и сообщений Telegram
│       ├── keyboards.py  # Интерактивные Inline-кнопки
│       ├── live_reporter.py # Стример шагов и генератор отчетов
│       └── security.py   # Middleware белого списка ID пользователей
└── tests\                # Автоматические тесты (pytest)
```

---

## 🚀 Быстрый запуск

### 1. Запуск в один клик
Дважды щелкните по файлу:
```
F:\Projects\antigravity-tg-bot\start_bot.bat
```

### 2. Запуск через терминал
```powershell
cd F:\Projects\antigravity-tg-bot
& ".venv\Scripts\python.exe" src\main.py
```

---

## 📱 Список команд в Telegram

| Команда | Описание |
|---|---|
| *Текст задачи* | Отправить задачу в текущую активную сессию Antigravity |
| `/new <задача>` | Запустить задачу в *новом* изолированном диалоге Antigravity |
| `/status` | Статус связи с Antigravity, порт, PID и статус активного агента |
| `/screen` | Моментальный скриншот экрана вашего ПК |
| `/cmd <команда>` | Выполнить команду в PowerShell (например: `/cmd dir F:\`) |
| `/metrics` | Нагрузка процессора, оперативной памяти и место на дисках |
| `/diff` | Проверить не закоммиченные изменения в Git |
| `/sessions` | Список последних диалогов Antigravity |
| `/cancel` | Принудительно остановить текущую задачу |

---

## ⚙️ Настройка (.env)

В файле `F:\Projects\antigravity-tg-bot\.env` задаются ключевые параметры:

```ini
# Токен бота из @BotFather
TELEGRAM_BOT_TOKEN=8362827539:AAFx03z53ba6ioLWBWywuEYXHFV9pFg4jKw

# Telegram ID администратора (только этот ID сможет управлять ботом)
ADMIN_USER_IDS=6678621161

# Рабочий каталог для команд по умолчанию
DEFAULT_WORKSPACE=F:\

# Автоматически отправлять скриншот по завершении длительной задачи
AUTO_SCREENSHOT_ON_FINISH=true

# Интервал опроса статуса выполнения (сек)
STEP_POLL_INTERVAL=2.0
```

---

## 🧪 Запуск тестов

```powershell
cd F:\Projects\antigravity-tg-bot
& ".venv\Scripts\python.exe" -m pytest tests -v
```
Все 5 тестов (ConnectRPC, Discovery, PowerShell, Screenshot, Metrics) выполняются со 100% успешным результатом.
