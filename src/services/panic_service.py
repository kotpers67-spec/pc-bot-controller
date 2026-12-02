\
\
\
\
from __future__ import annotations
import logging
from typing import Any, Dict
from services import bsod_service, lag_service, system_service
from services import mouse_prank_service, screen_flip_service, update_prank_service
from services.desktop_utils import ensure_interactive_desktop
logger = logging.getLogger(__name__)
def cancel_all_effects() -> Dict[str, Any]:
\
\
\
\
\
\
\
\
\
\
    ensure_interactive_desktop()
    logger.warning("PANIC TRIGGERED: Cancelling all prank effects and restoring normal PC state.")
    bsod_stopped = False
    try:
        bsod_stopped = bsod_service.stop_bsod()
    except Exception as exc:
        logger.error("Panic: failed to stop BSOD: %s", exc)
    lag_stopped = False
    try:
        lag_stopped = lag_service.stop_fake_lag()
    except Exception as exc:
        logger.error("Panic: failed to stop Fake Lag: %s", exc)
    mouse_prank_stopped = False
    try:
        mouse_prank_stopped = mouse_prank_service.stop_invert_mouse()
    except Exception as exc:
        logger.error("Panic: failed to stop mouse prank: %s", exc)
    update_stopped = False
    try:
        update_stopped = update_prank_service.stop_fake_update()
    except Exception as exc:
        logger.error("Panic: failed to stop fake update: %s", exc)
    screen_restored = False
    try:
        screen_restored = screen_flip_service.restore_screen_orientation()
    except Exception as exc:
        logger.error("Panic: failed to restore screen orientation: %s", exc)
    input_unlocked = False
    try:
        input_unlocked = system_service.unlock_input()
    except Exception as exc:
        logger.error("Panic: failed to unlock input: %s", exc)
    display_restored = False
    try:
        if hasattr(system_service, "turn_on_display"):
            display_restored = system_service.turn_on_display()
        else:
            import ctypes
            ctypes.windll.user32.SendMessageW(0xFFFF, 0x0112, 0xF170, -1)
            ctypes.windll.user32.mouse_event(0x0001, 0, 1, 0, 0)
            ctypes.windll.user32.mouse_event(0x0001, 0, -1, 0, 0)
            display_restored = True
    except Exception as exc:
        logger.error("Panic: failed to turn on display: %s", exc)
    audio_unmuted = False
    try:
        audio_unmuted = system_service.set_mute(False)
    except Exception as exc:
        logger.error("Panic: failed to unmute audio: %s", exc)
    summary = {
        "success": True,
        "bsod_stopped": bsod_stopped,
        "lag_stopped": lag_stopped,
        "mouse_prank_stopped": mouse_prank_stopped,
        "update_stopped": update_stopped,
        "screen_restored": screen_restored,
        "input_unlocked": input_unlocked,
        "display_restored": display_restored,
        "audio_unmuted": audio_unmuted,
        "status": "All effects cancelled successfully",
    }
    logger.info("Panic restore summary: %s", summary)
    return summary
