import pytest
from src.core.discovery import AntigravityDiscovery

@pytest.mark.asyncio
async def test_antigravity_discovery():
    discovery = AntigravityDiscovery()
    instance = await discovery.get_instance()
    # Antigravity is currently running, so discovery should find it
    assert instance is not None, "Antigravity language_server.exe was not detected"
    assert instance.pid > 0
    assert instance.port > 0
    assert len(instance.csrf_token) > 10
    assert instance.base_url.startswith("https://127.0.0.1:")
