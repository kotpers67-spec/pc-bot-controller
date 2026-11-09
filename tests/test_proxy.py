import logging
from unittest.mock import patch, MagicMock
from aiogram.client.session.aiohttp import AiohttpSession
from src.bot.proxy import (
    resolve_telegram_proxy,
    create_bot_session,
    check_port_open,
)
from src.core.config import settings


def test_resolve_proxy_explicit_urls():
    """Validates that explicit proxy URLs are preserved and returned."""
    assert resolve_telegram_proxy("http://proxy.corp.com:8080") == "http://proxy.corp.com:8080"
    assert resolve_telegram_proxy("https://secure.proxy:8443") == "https://secure.proxy:8443"
    assert resolve_telegram_proxy("socks5://127.0.0.1:10808") == "socks5://127.0.0.1:10808"
    assert resolve_telegram_proxy("  http://127.0.0.1:7890  ") == "http://127.0.0.1:7890"


def test_resolve_proxy_from_settings():
    """Validates that settings.telegram_proxy_url is used when configured_url argument is None."""
    with patch.object(settings, "telegram_proxy_url", "socks5://proxy.local:1080"):
        resolved = resolve_telegram_proxy(configured_url=None)
        assert resolved == "socks5://proxy.local:1080"


def test_resolve_proxy_autodetect_10808():
    """
    Validates auto-detection of local SOCKS5 proxy on port 10808 (V2Ray/Xray)
    when no explicit configuration is provided.
    """
    def mock_connect_ex(addr):
        host, port = addr
        if host == "127.0.0.1" and port == 10808:
            return 0  # Port is open
        return 111  # Connection refused

    with patch.object(settings, "telegram_proxy_url", None):
        with patch("socket.socket.connect_ex", side_effect=mock_connect_ex):
            resolved = resolve_telegram_proxy(configured_url=None)
            assert resolved == "socks5://127.0.0.1:10808"


def test_resolve_proxy_autodetect_7890():
    """
    Validates auto-detection of local HTTP proxy on port 7890 (Clash/Mihomo)
    when port 10808 is closed and no explicit configuration is provided.
    """
    def mock_connect_ex(addr):
        host, port = addr
        if host == "127.0.0.1" and port == 7890:
            return 0  # Port is open
        return 111  # Port 10808 is closed

    with patch.object(settings, "telegram_proxy_url", None):
        with patch("socket.socket.connect_ex", side_effect=mock_connect_ex):
            resolved = resolve_telegram_proxy(configured_url=None)
            assert resolved == "http://127.0.0.1:7890"


def test_resolve_proxy_direct_fallback_with_warning(caplog):
    """
    Validates fallback to direct connection (returns None) with warning
    when neither explicit URL nor local open proxy ports are found.
    """
    with patch.object(settings, "telegram_proxy_url", None):
        with patch("socket.socket.connect_ex", return_value=111):  # all closed
            with caplog.at_level(logging.WARNING):
                resolved = resolve_telegram_proxy(configured_url=None)
                assert resolved is None
                assert any("Connecting directly to Telegram API" in record.message for record in caplog.records)


def test_create_bot_session_proxy_and_direct():
    """Validates creation of AiohttpSession with proxy and None for direct connection."""
    # SOCKS5 proxy session
    session_socks = create_bot_session("socks5://127.0.0.1:10808")
    assert isinstance(session_socks, AiohttpSession)
    assert session_socks.proxy == "socks5://127.0.0.1:10808"

    # HTTP proxy session
    session_http = create_bot_session("http://127.0.0.1:7890")
    assert isinstance(session_http, AiohttpSession)
    assert session_http.proxy == "http://127.0.0.1:7890"

    # HTTPS proxy session (normalized to http)
    session_https = create_bot_session("https://proxy.example.com:8443")
    assert isinstance(session_https, AiohttpSession)
    assert session_https.proxy == "http://proxy.example.com:8443"

    # SOCKS5H proxy session (normalized to socks5)
    session_socks5h = create_bot_session("socks5h://127.0.0.1:10808")
    assert isinstance(session_socks5h, AiohttpSession)
    assert session_socks5h.proxy == "socks5://127.0.0.1:10808"

    # Direct connection fallback
    assert create_bot_session(None) is None
    assert create_bot_session("") is None
    assert create_bot_session("   ") is None
    assert create_bot_session("ftp://invalid:21") is None


def test_check_port_open_closed_port():
    """Validates check_port_open returns False for unused port."""
    # Port 59999 is typically unused on local test machine
    with patch("socket.socket.connect_ex", return_value=10061):
        assert check_port_open("127.0.0.1", 59999, timeout=0.1) is False
