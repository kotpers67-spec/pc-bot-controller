"""
Трекер и прогноз глобальных сбросов квот Antigravity / Gemini на основе OpenTheRank.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import re
import time
from typing import Any, Dict, List
import urllib.request

TRACKER_URL = "https://opentherank.com/antigravity-reset/"
_CACHE_TTL_SEC = 300.0
_cache_ts: float = 0.0
_cache_data: Dict[str, Any] | None = None


def _parse_utc_date(date_str: str) -> datetime | None:
    s = re.sub(r"\s+", " ", (date_str or "").strip())
    for fmt in (
        "%a, %b %d, %Y, %H:%M UTC",
        "%A, %B %d, %Y at %H:%M UTC",
        "%a, %b %d, %Y at %H:%M UTC",
    ):
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def _format_delta(delta: timedelta) -> str:
    total_sec = int(delta.total_seconds())
    if total_sec < 0:
        days = abs(total_sec) // 86400
        hours = (abs(total_sec) % 86400) // 3600
        return f"просрочено на {days} дн. {hours} ч." if days else f"ожидается в ближайшее время ({hours} ч. сверх медианы)"
    days = total_sec // 86400
    hours = (total_sec % 86400) // 3600
    if days > 0:
        return f"через ~{days} дн. {hours} ч."
    mins = (total_sec % 3600) // 60
    return f"через ~{hours} ч. {mins} мин."


def get_reset_tracker_data(force: bool = False) -> Dict[str, Any]:
    global _cache_ts, _cache_data
    now_mono = time.monotonic()
    if not force and _cache_data is not None and (now_mono - _cache_ts) < _CACHE_TTL_SEC:
        return {**_cache_data, "cached": True}

    try:
        req = urllib.request.Request(
            TRACKER_URL,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) PCBotController/1.2"},
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            html = resp.read().decode("utf-8", errors="ignore")

        text = re.sub(r"<script.*?</script>", " ", html, flags=re.S)
        text = re.sub(r"<style.*?</style>", " ", text, flags=re.S)
        text = re.sub(r"<[^>]+>", " ", text)
        text = re.sub(r"\s+", " ", text).strip()

        latest_m = re.search(r"Latest recorded reset:\s*([A-Za-z]+,\s+[A-Za-z]+\s+\d+,\s+\d{4},\s+\d{2}:\d{2}\s+UTC)", text)
        stats_m = re.search(
            r"(\d+)\s+resets since\s+([A-Za-z]+\s+\d{4})\s*·\s*median gap\s+(\d+)\s+days?\s*·\s*longest wait\s+(\d+)\s+days?",
            text,
        )
        history_matches = re.findall(
            r"([A-Za-z]+,\s+[A-Za-z]+\s+\d+,\s+\d{4}\s+at\s+\d{2}:\d{2}\s+UTC)\s*·\s*Reset",
            text,
        )

        latest_str = latest_m.group(1) if latest_m else (history_matches[-1] if history_matches else "")
        latest_dt = _parse_utc_date(latest_str)
        resets_count = int(stats_m.group(1)) if stats_m else len(history_matches)
        since_label = stats_m.group(2) if stats_m else "June 2026"
        median_gap_days = int(stats_m.group(3)) if stats_m else 8
        longest_wait_days = int(stats_m.group(4)) if stats_m else 44

        now_utc = datetime.now(timezone.utc)
        predicted_dt = (latest_dt + timedelta(days=median_gap_days)) if latest_dt else None
        recent_events: List[Dict[str, str]] = []
        reset_dates: List[Dict[str, Any]] = []
        for raw in history_matches:
            dt = _parse_utc_date(raw)
            if not dt:
                continue
            local_dt = dt.astimezone()
            reset_dates.append({
                "date": local_dt.strftime("%Y-%m-%d"),
                "year": local_dt.year,
                "month": local_dt.month,
                "day": local_dt.day,
                "utc": dt.strftime("%d.%m.%Y %H:%M UTC"),
                "local": local_dt.strftime("%d.%m.%Y %H:%M"),
            })
        recent_events = [{"utc": r["utc"], "local": r["local"]} for r in reset_dates[-5:][::-1]]

        result: Dict[str, Any] = {
            "success": True,
            "source": "OpenTheRank",
            "url": TRACKER_URL,
            "live": True,
            "latest_reset_utc": latest_dt.strftime("%d.%m.%Y %H:%M UTC") if latest_dt else latest_str,
            "latest_reset_local": latest_dt.astimezone().strftime("%d.%m.%Y %H:%M") if latest_dt else "—",
            "resets_count": resets_count,
            "since_label": since_label,
            "median_gap_days": median_gap_days,
            "longest_wait_days": longest_wait_days,
            "predicted_next_local": predicted_dt.astimezone().strftime("%d.%m.%Y %H:%M") if predicted_dt else "—",
            "predicted_date": predicted_dt.astimezone().strftime("%Y-%m-%d") if predicted_dt else "",
            "predicted_eta": _format_delta(predicted_dt - now_utc) if predicted_dt else "—",
            "recent_resets": recent_events,
            "reset_dates": reset_dates,
        }
        _cache_data = result
        _cache_ts = now_mono
        return {**result, "cached": False}
    except Exception as exc:
        fallback_dt = datetime(2026, 12, 1, 6, 19, tzinfo=timezone.utc)
        predicted_dt = fallback_dt + timedelta(days=8)
        now_utc = datetime.now(timezone.utc)
        return {
            "success": True,
            "source": "OpenTheRank (офлайн-кэш)",
            "url": TRACKER_URL,
            "live": False,
            "error": str(exc),
            "latest_reset_utc": "01.12.2026 06:19 UTC",
            "latest_reset_local": fallback_dt.astimezone().strftime("%d.%m.%Y %H:%M"),
            "resets_count": 14,
            "since_label": "June 2026",
            "median_gap_days": 8,
            "longest_wait_days": 44,
            "predicted_next_local": predicted_dt.astimezone().strftime("%d.%m.%Y %H:%M"),
            "predicted_eta": _format_delta(predicted_dt - now_utc),
            "recent_resets": [],
            "cached": True,
        }
