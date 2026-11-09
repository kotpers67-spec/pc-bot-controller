import asyncio
import logging
import ssl
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple, Union
import aiohttp
from pydantic import BaseModel
from src.core.discovery import AntigravityDiscovery, AntigravityInstanceInfo

logger = logging.getLogger(__name__)


class QuotaExhaustedError(RuntimeError):
    """Raised when Antigravity language server returns HTTP 429 or RESOURCE_EXHAUSTED."""
    def __init__(self, message: str, status_code: int = 429, details: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.status_code = status_code
        self.details = details or {}


def is_quota_exhausted_error(error: Union[Exception, str, Dict[str, Any], int]) -> bool:
    """
    Detects 429 / RESOURCE_EXHAUSTED from an exception, HTTP/gRPC status code, error string, or RPC response dict.
    """
    if isinstance(error, int):
        # HTTP 429 (Too Many Requests) or gRPC Status 8 (RESOURCE_EXHAUSTED)
        return error == 429 or error == 8

    if isinstance(error, QuotaExhaustedError):
        return True

    if isinstance(error, dict):
        code = error.get("code")
        if code in (8, "RESOURCE_EXHAUSTED", 429, "429"):
            return True
        msg = str(error.get("message", "")).lower()
        markers = ["resource_exhausted", "quota exceeded", "rate limit", "429", "rate_limit_exceeded"]
        return any(term in msg for term in markers)

    err_str = str(error).lower()
    markers = [
        "resource_exhausted",
        "429",
        "quota exceeded",
        "rate limit",
        "rate_limit_exceeded",
        "grpc_status: 8",
        "grpc_status:8",
        "code: 8",
        "code 8",
    ]
    return any(m in err_str for m in markers)


def format_cooldown_timer(
    reset_time: Union[str, datetime],
    ref_time: Optional[datetime] = None,
) -> Tuple[float, str]:
    """
    Computes remaining seconds and human-readable Russian time description from an ISO reset time.
    Returns (remaining_seconds, formatted_string).
    """
    if not reset_time:
        return 0.0, "0 мин (лимит сброшен)"

    try:
        if isinstance(reset_time, str):
            dt = datetime.fromisoformat(reset_time.replace("Z", "+00:00"))
        else:
            dt = reset_time

        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)

        current_time = ref_time or datetime.now(timezone.utc)
        if current_time.tzinfo is None:
            current_time = current_time.replace(tzinfo=timezone.utc)

        diff = (dt - current_time).total_seconds()
        if diff <= 0:
            return 0.0, "0 мин (лимит сброшен)"

        total_seconds = int(diff)
        days = total_seconds // 86400
        hours = (total_seconds % 86400) // 3600
        minutes = (total_seconds % 3600) // 60
        seconds = total_seconds % 60

        if days > 0:
            if hours > 0:
                text = f"{days} дн. {hours} ч"
            else:
                text = f"{days} дн."
        elif hours > 0:
            if minutes > 0:
                text = f"{hours} ч {minutes} мин"
            else:
                text = f"{hours} ч"
        elif minutes > 0:
            text = f"{minutes} мин"
        else:
            text = f"{seconds} сек"

        return diff, text
    except Exception as e:
        logger.warning("Failed to parse reset_time %s: %s", reset_time, e)
        return 0.0, "0 мин (лимит сброшен)"


class QuotaBucketInfo(BaseModel):
    bucket_id: str
    display_name: str
    window: str  # "weekly", "5h"
    remaining_fraction: float
    percentage: float
    estimated_requests: int
    reset_time: Optional[str] = None
    time_left_seconds: Optional[float] = None
    time_left_str: str = ""
    description: Optional[str] = None


class GroupQuotaInfo(BaseModel):
    group_name: str
    description: Optional[str] = None
    weekly: Optional[QuotaBucketInfo] = None
    five_hour: Optional[QuotaBucketInfo] = None


class ModelQuotaInfo(BaseModel):
    model_id: str
    display_name: str
    remaining_fraction: float
    percentage: float
    is_available: bool
    reset_time: Optional[str] = None
    time_left_str: str = ""
    max_tokens: Optional[int] = None


def parse_quota_bucket(
    bucket_dict: Dict[str, Any],
    ref_time: Optional[datetime] = None,
) -> QuotaBucketInfo:
    """
    Parses a single bucket dictionary from RetrieveUserQuotaSummary into QuotaBucketInfo.
    """
    fraction = float(bucket_dict.get("remainingFraction", 1.0))
    # Cap fraction in 0.0 .. 1.0 range
    fraction = max(0.0, min(1.0, fraction))
    percentage = round(fraction * 100.0, 1)
    estimated_requests = max(0, round(fraction * 100))

    reset_time = bucket_dict.get("resetTime")
    time_left_sec, time_left_str = format_cooldown_timer(reset_time, ref_time=ref_time)

    return QuotaBucketInfo(
        bucket_id=str(bucket_dict.get("bucketId", "")),
        display_name=str(bucket_dict.get("displayName", "")),
        window=str(bucket_dict.get("window", "")),
        remaining_fraction=fraction,
        percentage=percentage,
        estimated_requests=estimated_requests,
        reset_time=reset_time,
        time_left_seconds=time_left_sec,
        time_left_str=time_left_str,
        description=bucket_dict.get("description"),
    )


def parse_quota_summary(
    summary_data: Dict[str, Any],
    ref_time: Optional[datetime] = None,
) -> Dict[str, GroupQuotaInfo]:
    """
    Parses RetrieveUserQuotaSummary output into structured GroupQuotaInfo for Gemini and Claude/GPT models.
    Returns a dict mapping group keys ("gemini", "claude_gpt") to GroupQuotaInfo.
    """
    res_data = summary_data.get("response", summary_data)
    groups = res_data.get("groups", [])
    result: Dict[str, GroupQuotaInfo] = {}

    for g in groups:
        display_name = g.get("displayName", "")
        desc = g.get("description")
        buckets = g.get("buckets", [])

        weekly_info: Optional[QuotaBucketInfo] = None
        five_h_info: Optional[QuotaBucketInfo] = None

        for b in buckets:
            bucket_info = parse_quota_bucket(b, ref_time=ref_time)
            window = bucket_info.window.lower()
            bucket_id = bucket_info.bucket_id.lower()

            if "week" in window or "weekly" in bucket_id:
                weekly_info = bucket_info
            elif "5h" in window or "5h" in bucket_id or "five" in bucket_info.display_name.lower():
                five_h_info = bucket_info

        group_info = GroupQuotaInfo(
            group_name=display_name,
            description=desc,
            weekly=weekly_info,
            five_hour=five_h_info,
        )

        name_lower = display_name.lower()
        if "gemini" in name_lower:
            result["gemini"] = group_info
        elif "claude" in name_lower or "gpt" in name_lower or "3p" in name_lower:
            result["claude_gpt"] = group_info
        else:
            result[name_lower.replace(" ", "_")] = group_info

    return result


def parse_available_models(
    models_data: Dict[str, Any],
    ref_time: Optional[datetime] = None,
) -> Dict[str, ModelQuotaInfo]:
    """
    Parses GetAvailableModels output into a mapping of model_id to ModelQuotaInfo.
    """
    res_data = models_data.get("response", models_data)
    models_dict = res_data.get("models", {})
    if not isinstance(models_dict, dict):
        return {}

    parsed: Dict[str, ModelQuotaInfo] = {}
    for model_id, info in models_dict.items():
        if not isinstance(info, dict):
            continue

        quota_info = info.get("quotaInfo", {})
        fraction = float(quota_info.get("remainingFraction", 1.0))
        fraction = max(0.0, min(1.0, fraction))
        percentage = round(fraction * 100.0, 1)
        is_available = fraction > 0.0

        reset_time = quota_info.get("resetTime")
        _, time_left_str = format_cooldown_timer(reset_time, ref_time=ref_time)

        parsed[model_id] = ModelQuotaInfo(
            model_id=model_id,
            display_name=info.get("displayName", model_id),
            remaining_fraction=fraction,
            percentage=percentage,
            is_available=is_available,
            reset_time=reset_time,
            time_left_str=time_left_str,
            max_tokens=info.get("maxTokens"),
        )

    return parsed


class AntigravityClient:
    """
    ConnectRPC client for interacting with the Antigravity Language Server.
    Supports starting tasks, sending prompts, streaming execution steps, cancellation,
    and retrieving quota summaries & available models.
    """
    def __init__(self, discovery: Optional[AntigravityDiscovery] = None):
        self.discovery = discovery or AntigravityDiscovery()
        self._ssl_ctx = ssl.create_default_context()
        self._ssl_ctx.check_hostname = False
        self._ssl_ctx.verify_mode = ssl.CERT_NONE

    async def _call_rpc(self, method: str, data: Dict[str, Any]) -> Dict[str, Any]:
        instance = await self.discovery.get_instance()
        if not instance:
            raise ConnectionError("Antigravity instance is not currently running or reachable.")

        url = f"{instance.base_url}/exa.language_server_pb.LanguageServerService/{method}"
        headers = {
            "Content-Type": "application/json",
            "x-codeium-csrf-token": instance.csrf_token
        }

        connector = aiohttp.TCPConnector(ssl=self._ssl_ctx)
        async with aiohttp.ClientSession(connector=connector) as session:
            async with session.post(url, headers=headers, json=data, timeout=aiohttp.ClientTimeout(total=30)) as resp:
                if resp.status == 429:
                    text = await resp.text()
                    raise QuotaExhaustedError(f"RPC error 429 on {method}: {text}", status_code=429)
                elif resp.status != 200:
                    text = await resp.text()
                    if is_quota_exhausted_error(text):
                        raise QuotaExhaustedError(
                            f"RPC error {resp.status} (RESOURCE_EXHAUSTED) on {method}: {text}",
                            status_code=resp.status,
                        )
                    raise RuntimeError(f"RPC error {resp.status} on {method}: {text}")
                return await resp.json()

    # --- Quota & Models (R4) ---

    async def retrieve_user_quota_summary(self) -> Dict[str, Any]:
        """
        ConnectRPC call to RetrieveUserQuotaSummary.
        Returns the raw quota summary dictionary with groups and buckets.
        """
        res = await self._call_rpc("RetrieveUserQuotaSummary", {})
        return res.get("response", res)

    async def get_available_models(self) -> Dict[str, Any]:
        """
        ConnectRPC call to GetAvailableModels.
        Returns available models dictionary with quotaInfo, displayName, maxTokens, etc.
        """
        res = await self._call_rpc("GetAvailableModels", {})
        return res.get("response", res)

    async def get_parsed_quota_summary(
        self, ref_time: Optional[datetime] = None
    ) -> Dict[str, GroupQuotaInfo]:
        """
        Fetches and parses the quota summary into structured GroupQuotaInfo objects.
        """
        raw = await self.retrieve_user_quota_summary()
        return parse_quota_summary(raw, ref_time=ref_time)

    async def get_parsed_available_models(
        self, ref_time: Optional[datetime] = None
    ) -> Dict[str, ModelQuotaInfo]:
        """
        Fetches and parses available models into structured ModelQuotaInfo objects.
        """
        raw = await self.get_available_models()
        return parse_available_models(raw, ref_time=ref_time)

    # --- Cascades & Tasks ---

    async def get_all_trajectories(self) -> Dict[str, Any]:
        """Fetch all existing cascades/conversations and their metadata."""
        res = await self._call_rpc("GetAllCascadeTrajectories", {})
        return res.get("trajectorySummaries", {})

    async def get_trajectory(self, cascade_id: str) -> Dict[str, Any]:
        """Fetch full step history and current execution status for a cascade."""
        return await self._call_rpc("GetCascadeTrajectory", {"cascadeId": cascade_id})

    async def get_latest_active_cascade_id(self) -> Optional[str]:
        """
        Finds the most recent conversation/cascade.
        Prioritizes RUNNING cascades, then falls back to the most recently modified one.
        """
        summaries = await self.get_all_trajectories()
        if not summaries:
            return None

        # Check for any RUNNING cascade first
        for cid, info in summaries.items():
            if info.get("status") == "CASCADE_RUN_STATUS_RUNNING":
                return cid

        # Sort by lastModifiedTime descending
        sorted_items = sorted(
            summaries.items(),
            key=lambda item: item[1].get("lastModifiedTime", ""),
            reverse=True
        )
        return sorted_items[0][0] if sorted_items else None

    async def start_cascade(self, initial_prompt: str, workspace_path: Optional[str] = None) -> str:
        """
        Starts a brand new autonomous Cascade task in Antigravity.
        Returns the newly created cascadeId.
        """
        new_cascade_id = str(uuid.uuid4())
        payload = {
            "cascadeId": new_cascade_id,
            "trajectoryType": "CORTEX_TRAJECTORY_TYPE_CASCADE",
            "source": "CORTEX_TRAJECTORY_SOURCE_CASCADE_CLIENT"
        }
        if workspace_path:
            norm_path = workspace_path.replace("\\", "/")
            uri = f"file:///{norm_path}" if not norm_path.startswith("file:") else norm_path
            payload["workspaceUri"] = uri

        await self._call_rpc("StartCascade", payload)
        if initial_prompt:
            await self.send_message(new_cascade_id, initial_prompt)
        logger.info("Started new Antigravity cascade %s with prompt: %s", new_cascade_id, initial_prompt[:50])
        return new_cascade_id

    async def send_message(self, cascade_id: str, prompt: str) -> Dict[str, Any]:
        """
        Appends a user prompt to an existing active cascade.
        """
        payload = {
            "cascadeId": cascade_id,
            "items": [{"text": prompt}],
            "cascadeConfig": {
                "executionMode": "CASCADE_EXECUTION_MODE_ACCEPT_EDITS"
            }
        }
        res = await self._call_rpc("SendUserCascadeMessage", payload)
        logger.info("Sent user message to cascade %s: %s", cascade_id, prompt[:50])
        return res

    async def cancel_cascade(self, cascade_id: str) -> Dict[str, Any]:
        """Cancels a running task in Antigravity."""
        try:
            return await self._call_rpc("CancelCascadeInvocation", {"cascadeId": cascade_id})
        except Exception as e:
            err_str = str(e).lower()
            if "not currently running" in err_str or "not found" in err_str:
                return {"status": "already_stopped"}
            logger.warning("CancelCascadeInvocation failed, attempting ForceStopCascadeTree: %s", e)
            try:
                return await self._call_rpc("ForceStopCascadeTree", {"cascadeId": cascade_id})
            except Exception as e2:
                if "could not find" in str(e2).lower() or "not running" in str(e2).lower():
                    return {"status": "already_stopped"}
                raise e2
