import pytest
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
    new_cid = await client.start_cascade("test ping task", workspace_path="F:\\")
    assert new_cid is not None
    assert len(new_cid) > 10
    
    # Cancel immediately
    res = await client.cancel_cascade(new_cid)
    assert isinstance(res, dict)
