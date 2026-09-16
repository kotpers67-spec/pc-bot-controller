import pytest
from src.core.system_tools import SystemTools

@pytest.mark.asyncio
async def test_system_tools_run_powershell():
    code, stdout, stderr = await SystemTools.run_powershell("Write-Output 'AntigravityRemoteOK'")
    assert code == 0
    assert "AntigravityRemoteOK" in stdout

@pytest.mark.asyncio
async def test_system_tools_screenshot():
    img_bytes = await SystemTools.capture_screenshot()
    assert isinstance(img_bytes, bytes)
    assert len(img_bytes) > 1000  # Non-trivial image size

def test_system_metrics():
    metrics = SystemTools.get_system_metrics()
    assert "cpu_percent" in metrics
    assert "ram_used_gb" in metrics
    assert "disks" in metrics
    assert "C:" in metrics["disks"] or "F:" in metrics["disks"]
