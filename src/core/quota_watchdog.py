import asyncio
import logging
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

from src.core.account_manager import AccountInfo, AccountManager
from src.core.antigravity_client import AntigravityClient

logger = logging.getLogger(__name__)

DEFAULT_RESUME_PROMPT = (
    "Учётная запись автоматически переключена из-за достижения лимита. "
    "Пожалуйста, продолжай выполнение задачи с того места, где остановился."
)

_STRICT_QUOTA_LOG_RE = re.compile(
    r"(?:RESOURCE_EXHAUSTED|Quota exceeded|rateLimitExceeded|rate_limit_exceeded|Too Many Requests.*429|429.*Too Many Requests|status[=:\s]+429)",
    re.IGNORECASE,
)


def is_strict_quota_error(text: str) -> bool:
    """Strict matcher that avoids false positives on arbitrary '429' substrings in prose."""
    if not text:
        return False
    return bool(_STRICT_QUOTA_LOG_RE.search(str(text)))


class QuotaWatchdog:
    """
    Monitors Antigravity IDE for real HTTP 429 / RESOURCE_EXHAUSTED quota exhaustion.
    When triggered:
      1. Snapshots only actively RUNNING agent chats (or chats explicitly interrupted by 429).
      2. Rotates to the next ready Google account (putting the exhausted one in cooldown).
      3. Waits for language_server to respawn with new credentials.
      4. Resumes only the snapshotted running agent chats.
    """

    def __init__(
        self,
        account_manager: AccountManager,
        client: AntigravityClient,
        notify_admins: Optional[Callable[[str, Optional[Any]], Any]] = None,
        log_path: Optional[Path] = None,
        conversations_dir: Optional[Path] = None,
        poll_interval: float = 8.0,
        rotation_debounce_sec: float = 15.0,
        resume_dedup_sec: float = 60.0,
    ):
        self.account_manager = account_manager
        self.client = client
        self.notify_admins = notify_admins
        self.poll_interval = poll_interval
        self.rotation_debounce_sec = rotation_debounce_sec
        self.resume_dedup_sec = resume_dedup_sec

        app_data = os.environ.get("APPDATA") or os.path.expanduser("~\\AppData\\Roaming")
        self.log_path: Path = log_path or (
            Path(app_data) / "Antigravity" / "logs" / "language_server.log"
        )
        self.conversations_dir: Path = conversations_dir or (
            Path.home() / ".gemini" / "antigravity" / "conversations"
        )

        self._log_offset: Optional[int] = None
        self._baseline_seeded: bool = False
        self._last_rotation_time: float = 0.0
        self._last_manual_alert_time: float = 0.0
        self._rotation_timestamps: List[float] = []
        self._exhausted_pause_until: float = 0.0
        self._seen_quota_step_keys: Set[str] = set()
        self._recently_resumed: Dict[str, float] = {}
        self._last_threshold_check_time: float = 0.0
        self._lock = asyncio.Lock()

    def _read_new_log_lines(self) -> List[str]:
        """Reads only newly appended lines from language_server.log (tailing)."""
        if not self.log_path.is_file():
            return []
        try:
            size = self.log_path.stat().st_size
            if self._log_offset is None:
                self._log_offset = size
                return []
            if size < self._log_offset:
                self._log_offset = 0
            if size == self._log_offset:
                return []
            with open(self.log_path, "r", encoding="utf-8", errors="replace") as f:
                f.seek(self._log_offset)
                chunk = f.read()
                self._log_offset = f.tell()
            return [line for line in chunk.splitlines() if line.strip()]
        except Exception as e:
            logger.debug("Failed to tail %s: %s", self.log_path, e)
            return []

    @staticmethod
    def _is_recent_iso(iso_str: str, max_age_seconds: int = 120) -> bool:
        if not iso_str:
            return False
        try:
            dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return (datetime.now(timezone.utc) - dt).total_seconds() <= max_age_seconds
        except Exception:
            return False

    async def snapshot_working_cascades(
        self,
        extra_ids: Optional[Iterable[str]] = None,
    ) -> List[str]:
        """
        Collects ONLY currently RUNNING agent chats (plus any chat explicitly passed in extra_ids).
        Never picks up already-completed/idle chats so finished conversations are not disturbed.
        """
        collected: List[str] = []
        seen: Set[str] = set()

        def _add(cid: Optional[str]) -> None:
            if cid and cid not in seen:
                seen.add(cid)
                collected.append(cid)

        if extra_ids:
            for cid in extra_ids:
                _add(cid)

        try:
            summaries = await self.client.get_all_trajectories()
            if isinstance(summaries, dict):
                for cid, info in summaries.items():
                    if not isinstance(info, dict):
                        continue
                    if str(info.get("status", "")) == "CASCADE_RUN_STATUS_RUNNING":
                        _add(cid)
        except Exception as e:
            logger.debug("Could not snapshot running cascades via RPC: %s", e)

        return collected

    async def _confirm_quota_exhausted_via_rpc(self) -> bool:
        """
        Cross-checks RetrieveUserQuotaSummary when available:
        returns True if any quota bucket is at 0% (or if RPC summary is unavailable).
        """
        try:
            summary = await self.client.get_parsed_quota_summary()
            if not summary:
                return True
            for grp in summary.values():
                for bucket in (grp.five_hour, grp.weekly):
                    if bucket is not None and bucket.remaining_fraction <= 0.01:
                        return True
            return False
        except Exception:
            return True

    async def detect_quota_exhaustion(self) -> Tuple[bool, List[str]]:
        """
        Checks language_server.log tail and currently RUNNING cascades for real 429 / RESOURCE_EXHAUSTED.
        On the first call, seeds baseline step keys without triggering on historical errors.
        """
        new_lines = self._read_new_log_lines()
        log_hit = any(is_strict_quota_error(line) for line in new_lines)

        affected_cids: List[str] = []
        rpc_hit = False

        try:
            summaries = await self.client.get_all_trajectories()
            if isinstance(summaries, dict):
                for cid, info in summaries.items():
                    if not isinstance(info, dict):
                        continue
                    status = str(info.get("status", ""))
                    if status != "CASCADE_RUN_STATUS_RUNNING":
                        continue
                    try:
                        traj_data = await self.client.get_trajectory(cid)
                        steps = traj_data.get("trajectory", {}).get("steps", [])
                        start_idx = max(0, len(steps) - 3)
                        for idx, s in enumerate(steps[start_idx:], start=start_idx):
                            step_id = s.get("id") or s.get("stepId") or f"idx_{idx}"
                            step_key = f"{cid}:{step_id}"
                            err = s.get("errorMessage") or s.get("error") or ""
                            p_resp = s.get("plannerResponse")
                            p_err = p_resp.get("error") if isinstance(p_resp, dict) else ""
                            has_err = bool(
                                (err and is_strict_quota_error(str(err)))
                                or (p_err and is_strict_quota_error(str(p_err)))
                            )
                            if not self._baseline_seeded:
                                if has_err:
                                    self._seen_quota_step_keys.add(step_key)
                                continue
                            if step_key in self._seen_quota_step_keys:
                                continue
                            if has_err:
                                self._seen_quota_step_keys.add(step_key)
                                rpc_hit = True
                                if cid not in affected_cids:
                                    affected_cids.append(cid)
                    except Exception as e:
                        if is_strict_quota_error(str(e)):
                            rpc_hit = True
                            if cid not in affected_cids:
                                affected_cids.append(cid)
        except Exception as e:
            if is_strict_quota_error(str(e)):
                rpc_hit = True

        self._baseline_seeded = True

        if not (log_hit or rpc_hit):
            return False, []

        # Confirm with quota summary if available so a stray log line never triggers a false rotation
        confirmed = await self._confirm_quota_exhausted_via_rpc()
        if not confirmed:
            logger.info("Quota marker seen, but RetrieveUserQuotaSummary still has remaining quota; ignoring false trigger.")
            return False, []

        return True, affected_cids

    async def detect_proactive_threshold_breach(self) -> Tuple[bool, str]:
        """
        Checks active account quota percentages against configured thresholds
        (default: 5h <= 10% or weekly <= 5%).
        Never auto-rotates away from a manually selected reserve account.
        """
        thresholds = self.account_manager.get_rotation_thresholds()
        if not thresholds.get("enabled", True):
            return False, ""

        try:
            active = await self.account_manager.get_active_account()
            if active and active.is_reserve:
                return False, ""
        except Exception:
            pass

        five_h_limit = int(thresholds.get("five_hour_pct", 10))
        weekly_limit = int(thresholds.get("weekly_pct", 5))
        if five_h_limit <= 0 and weekly_limit <= 0:
            return False, ""

        try:
            summary = await self.client.get_parsed_quota_summary()
            if not summary:
                return False, ""
            for grp in summary.values():
                if grp.five_hour is not None and five_h_limit > 0 and grp.five_hour.percentage <= five_h_limit:
                    return True, f"Порог 5ч квоты: {grp.group_name} ({grp.five_hour.percentage:.0f}% ≤ {five_h_limit}%)"
                if grp.weekly is not None and weekly_limit > 0 and grp.weekly.percentage <= weekly_limit:
                    return True, f"Порог недельной квоты: {grp.group_name} ({grp.weekly.percentage:.0f}% ≤ {weekly_limit}%)"
        except Exception as exc:
            logger.debug("Proactive threshold check failed: %s", exc)
        return False, ""

    async def _wait_for_language_server_ready(self, timeout: float = 12.0) -> bool:
        if hasattr(self.client.discovery, "_cached_instance"):
            self.client.discovery._cached_instance = None

        deadline = asyncio.get_event_loop().time() + timeout
        while asyncio.get_event_loop().time() < deadline:
            try:
                inst = await self.client.discovery.get_instance(force_refresh=True)
                if inst:
                    return True
            except Exception:
                pass
            await asyncio.sleep(1.0)
        return False

    async def resume_cascades(
        self,
        cascade_ids: List[str],
        prompt: str = DEFAULT_RESUME_PROMPT,
    ) -> Tuple[List[str], List[str]]:
        if not cascade_ids:
            return [], []

        await self._wait_for_language_server_ready(timeout=12.0)

        now = time.monotonic()
        resumed: List[str] = []
        failed: List[str] = []

        for cid in cascade_ids:
            last_ts = self._recently_resumed.get(cid)
            if last_ts is not None and (now - last_ts) < self.resume_dedup_sec:
                continue
            try:
                await self.client.send_message(cid, prompt)
                self._recently_resumed[cid] = time.monotonic()
                resumed.append(cid)
                logger.info("Resumed agent chat %s after account rotation", cid)
            except Exception as e:
                logger.warning("Failed to resume agent chat %s: %s", cid, e)
                failed.append(cid)

        return resumed, failed

    async def handle_quota_exhaustion(
        self,
        extra_cascade_ids: Optional[Iterable[str]] = None,
        reason: str = "QuotaExhausted_429",
    ) -> Tuple[Optional[AccountInfo], List[str]]:
        async with self._lock:
            now = time.monotonic()
            if now < self._exhausted_pause_until:
                return None, []
            if (now - self._last_rotation_time) < self.rotation_debounce_sec:
                return None, []

            working_ids = await self.snapshot_working_cascades(extra_ids=extra_cascade_ids)
            is_auto = self.account_manager.is_auto_rotation_enabled()

            if not is_auto:
                if (now - self._last_manual_alert_time) >= 120.0 and self.notify_admins:
                    self._last_manual_alert_time = now
                    msg = (
                        "⚠️ *Достигнут лимит квоты (HTTP 429 / RESOURCE_EXHAUSTED)!*\n\n"
                        "Авто-ротация отключена. Выберите аккаунт вручную в меню «👥 Аккаунты»."
                    )
                    await self._safe_notify(msg)
                return None, []

            # Anti-infinite-rotation guard: stop if we already cycled through all regular accounts within 10 minutes
            self._rotation_timestamps = [ts for ts in self._rotation_timestamps if (now - ts) < 600.0]
            try:
                all_accs = await self.account_manager.list_accounts()
                total_accounts = len([a for a in all_accs if not a.is_reserve])
            except Exception:
                total_accounts = 0
            max_rotations_in_window = max(2, total_accounts)
            if len(self._rotation_timestamps) >= max_rotations_in_window:
                self._exhausted_pause_until = now + 900.0
                logger.warning("All %d accounts exhausted in <10m; pausing auto-rotation for 15 minutes.", total_accounts)
                if (now - self._last_manual_alert_time) >= 120.0 and self.notify_admins:
                    self._last_manual_alert_time = now
                    msg = (
                        "🛑 *Авто-ротация приостановлена на 15 минут!*\n\n"
                        "Лимиты закончились на всех аккаунтах — защита от бесконечного переключения сработала."
                    )
                    await self._safe_notify(msg)
                return None, []

            logger.warning("Quota exhaustion (%s). Rotating account; working chats=%d", reason, len(working_ids))
            next_acc = await self.account_manager.rotate_next(cooldown_minutes=60)
            self._last_rotation_time = time.monotonic()

            if not next_acc:
                self._exhausted_pause_until = now + 300.0
                if (now - self._last_manual_alert_time) >= 120.0 and self.notify_admins:
                    self._last_manual_alert_time = now
                    msg = (
                        "⚠️ *Все аккаунты исчерпали квоты или в кулдауне!*\n\n"
                        "Авто-ротация приостановлена на 5 минут, чтобы избежать зацикливания."
                    )
                    await self._safe_notify(msg)
                return None, []

            self._rotation_timestamps.append(self._last_rotation_time)

            resumed_ids, failed_ids = await self.resume_cascades(working_ids)
            if self.notify_admins:
                chats_note = (
                    f"\n🚀 Перезапущено рабочих чатов: *{len(resumed_ids)}*"
                    if resumed_ids
                    else "\nℹ️ Активных рабочих чатов для перезапуска не было."
                )
                if failed_ids:
                    chats_note += f"\n⚠️ Не удалось перезапустить: {len(failed_ids)}"
                msg = (
                    "🔄 *Авто-ротация аккаунта!*\n\n"
                    f"• Причина: `{reason}`\n"
                    f"✅ Активный аккаунт: `{next_acc.email}`"
                    f"{chats_note}"
                )
                await self._safe_notify(msg)

            return next_acc, resumed_ids

    async def _safe_notify(self, text: str, reply_markup: Optional[Any] = None) -> None:
        if not self.notify_admins:
            return
        try:
            res = self.notify_admins(text, reply_markup)
            if asyncio.iscoroutine(res):
                await res
        except Exception as e:
            logger.warning("QuotaWatchdog notify failed: %s", e)

    async def run_loop(self, shutdown_event: asyncio.Event) -> None:
        logger.info("QuotaWatchdog background monitor started (interval=%.1fs)", self.poll_interval)
        while not shutdown_event.is_set():
            try:
                detected, affected_cids = await self.detect_quota_exhaustion()
                if detected:
                    await self.handle_quota_exhaustion(extra_cascade_ids=affected_cids)
                else:
                    now_m = time.monotonic()
                    if (now_m - self._last_threshold_check_time) >= 16.0:
                        self._last_threshold_check_time = now_m
                        breached, threshold_reason = await self.detect_proactive_threshold_breach()
                        if breached:
                            await self.handle_quota_exhaustion(reason=threshold_reason)
            except Exception as e:
                logger.debug("QuotaWatchdog tick error: %s", e)
            try:
                await asyncio.wait_for(shutdown_event.wait(), timeout=self.poll_interval)
            except asyncio.TimeoutError:
                pass
