"""
Screen Flip & Orientation Prank Service.
Provides instantaneous 180-degree screen rotation and restoration
using Win32 ChangeDisplaySettingsEx via rotatescreen with an automatic safety watchdog timer.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Optional

try:
    import rotatescreen
except ImportError:
    rotatescreen = None

from services.desktop_utils import ensure_interactive_desktop, run_in_desktop_thread

logger = logging.getLogger(__name__)

_is_flipped = False
_watchdog_timer: Optional[threading.Timer] = None
_lock = threading.Lock()


def is_screen_flipped() -> bool:
    """Checks whether screen is currently flipped upside-down."""
    global _is_flipped
    with _lock:
        return _is_flipped


def flip_screen_180(duration: float = 60.0) -> bool:
    """
    Rotates the primary display 180 degrees upside down.
    Schedules an automatic watchdog timer to revert the display after `duration` seconds.

    Returns:
        bool: True if flipped, False if rotatescreen is missing or failed.
    """
    global _is_flipped, _watchdog_timer
    if rotatescreen is None:
        logger.error("rotatescreen library not available")
        return False

    def _do_flip():
        ensure_interactive_desktop()
        display = rotatescreen.get_primary_display()
        if display:
            display.rotate_to(180)
            return True
        return False

    with _lock:
        try:
            ok = run_in_desktop_thread(_do_flip)
            if ok:
                _is_flipped = True
                if _watchdog_timer is not None:
                    _watchdog_timer.cancel()
                if duration > 0:
                    _watchdog_timer = threading.Timer(duration, restore_screen_orientation)
                    _watchdog_timer.daemon = True
                    _watchdog_timer.start()
                logger.info("Screen flipped 180 degrees. Watchdog: %ss", duration)
                return True
        except Exception as exc:
            logger.error("Error flipping screen: %s", exc)
            return False
    return False


def restore_screen_orientation() -> bool:
    """
    Restores the primary display to normal landscape orientation (0 degrees).

    Returns:
        bool: True if restored successfully, False otherwise.
    """
    global _is_flipped, _watchdog_timer
    if rotatescreen is None:
        return False

    def _do_restore():
        ensure_interactive_desktop()
        display = rotatescreen.get_primary_display()
        if display:
            display.rotate_to(0)
            return True
        return False

    with _lock:
        if _watchdog_timer is not None:
            _watchdog_timer.cancel()
            _watchdog_timer = None

        try:
            ok = run_in_desktop_thread(_do_restore)
            _is_flipped = False
            logger.info("Screen orientation restored to normal (0 degrees).")
            return bool(ok)
        except Exception as exc:
            logger.error("Error restoring screen orientation: %s", exc)
            _is_flipped = False
            return False
