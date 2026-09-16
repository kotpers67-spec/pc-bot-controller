import asyncio
import logging
import ssl
import uuid
from typing import Optional, Dict, Any, List
import aiohttp
from src.core.discovery import AntigravityDiscovery, AntigravityInstanceInfo

logger = logging.getLogger(__name__)

class AntigravityClient:
    """
    ConnectRPC client for interacting with the Antigravity Language Server.
    Supports starting tasks, sending prompts, streaming execution steps, and cancellation.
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
                if resp.status != 200:
                    text = await resp.text()
                    raise RuntimeError(f"RPC error {resp.status} on {method}: {text}")
                return await resp.json()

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
