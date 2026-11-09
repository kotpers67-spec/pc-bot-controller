import pytest
from unittest.mock import AsyncMock, patch
from src.core.antigravity_client import AntigravityClient

@pytest.mark.asyncio
async def test_client_get_trajectories():
    client = AntigravityClient()
    summaries = await client.get_all_trajectories()
    assert isinstance(summaries, dict)
    assert len(summaries) > 0, "Expected at least one cascade trajectory"
    
    active_cid = await client.get_latest_active_cascade_id()
    assert active_cid is not None
    assert active_cid in summaries

    # Fetch trajectory details for the active one
    data = await client.get_trajectory(active_cid)
    assert "trajectory" in data
    assert "status" in data
    assert "steps" in data["trajectory"]

@pytest.mark.asyncio
async def test_client_start_and_cancel_cascade():
    client = AntigravityClient()
    # Mock _call_rpc and send_message to prevent creating unwanted real chats in IDE
    with patch.object(client, "_call_rpc", new_callable=AsyncMock) as mock_rpc, \
         patch.object(client, "send_message", new_callable=AsyncMock) as mock_send:
        mock_rpc.return_value = {"status": "ok"}
        mock_send.return_value = {"status": "ok"}

        new_cid = await client.start_cascade("internal_dryrun_verification", workspace_path="F:\\")
        assert new_cid is not None
        assert len(new_cid) > 10
        assert mock_rpc.called
        assert mock_send.called
        
        # Cancel cascade
        res = await client.cancel_cascade(new_cid)
        assert isinstance(res, dict)
