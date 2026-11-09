"""
Screen capture and system telemetry service.
Provides high-speed desktop screenshots via mss and hardware metrics via psutil.
Includes a graceful fallback image if the screen is locked or GDI DC is inaccessible.
"""

from datetime import datetime
import io
import logging

import mss
from PIL import Image, ImageDraw, ImageFont
import psutil

from services.desktop_utils import ensure_interactive_desktop, run_in_desktop_thread

logger = logging.getLogger(__name__)


def _create_locked_screen_image(error_text: str = "Экран заблокирован или выключен") -> bytes:
    """Creates a placeholder image when the Windows desktop GDI is locked or inaccessible."""
    img = Image.new("RGB", (1280, 720), color=(30, 30, 35))
    draw = ImageDraw.Draw(img)

    text = f"🖥️ Дисплей недоступен\n\nПричина: {error_text}\nВремя: {datetime.now():%Y-%m-%d %H:%M:%S}"
    draw.text((80, 260), text, fill=(220, 220, 220))

    buffer = io.BytesIO()
    img.save(buffer, format="JPEG", quality=85)
    return buffer.getvalue()


def _capture_primary_monitor() -> bytes:
    """Internal helper executed on an interactive desktop worker thread."""
    with mss.MSS() as sct:
        target_monitor = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
        captured_frame = sct.grab(target_monitor)

        image = Image.frombytes(
            "RGB",
            captured_frame.size,
            captured_frame.bgra,
            "raw",
            "BGRX",
        )

        buffer = io.BytesIO()
        image.save(buffer, format="JPEG", quality=85, optimize=True)
        return buffer.getvalue()


def take_screenshot() -> bytes:
    """
    Captures the primary desktop monitor at high speed using mss.
    Guarantees execution on the interactive 'WinSta0\\Default' desktop via run_in_desktop_thread.
    If the desktop is locked or GDI BitBlt fails, returns an informational fallback image.
    """
    try:
        return run_in_desktop_thread(_capture_primary_monitor)
    except Exception as exc:
        logger.warning("Desktop capture failed (session may be locked/headless): %s", exc)
        return _create_locked_screen_image(str(exc))


def get_system_telemetry() -> str:
    """
    Collects system metrics (CPU %, RAM %, and current timestamp).
    """
    cpu_percent = psutil.cpu_percent(interval=0.3)
    ram = psutil.virtual_memory()
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    used_gb = ram.used / (1024 ** 3)
    total_gb = ram.total / (1024 ** 3)

    return (
        f"📊 <b>Системная телеметрия</b>\n"
        f"⏰ Время: <code>{now_str}</code>\n"
        f"⚡ Загрузка CPU: <code>{cpu_percent:.1f}%</code>\n"
        f"💾 RAM: <code>{ram.percent:.1f}%</code> ({used_gb:.1f} / {total_gb:.1f} GB)"
    )
