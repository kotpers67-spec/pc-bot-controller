import asyncio
import os
import socket
import time
from typing import Tuple
from unittest.mock import patch
import psutil
import pytest
from aiogram.client.session.aiohttp import AiohttpSession

from src.bot.proxy import (
    LOCAL_PROXY_CANDIDATES,
    check_port_open,
    create_bot_session,
    resolve_telegram_proxy,
)
from src.core.config import settings


def _create_mock_listener() -> Tuple[socket.socket, int]:
    """Helper to bind and listen on a free ephemeral port on localhost."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    s.listen(5)
    port = s.getsockname()[1]
    return s, port


def test_proxy_precedence_configured_url_over_open_ports():
    """
    Stress-tests precedence:
    Explicit configured_url MUST take precedence even when ALL candidate ports are open.
    """
    srv1, port1 = _create_mock_listener()
    srv2, port2 = _create_mock_listener()

    try:
        mock_candidates = [
            ("127.0.0.1", port1, f"socks5://127.0.0.1:{port1}", "Mock SOCKS5"),
            ("127.0.0.1", port2, f"http://127.0.0.1:{port2}", "Mock HTTP"),
        ]

        with patch("src.bot.proxy.LOCAL_PROXY_CANDIDATES", mock_candidates):
            # 1. configured_url passed directly
            res = resolve_telegram_proxy(configured_url="http://my-corporate-proxy.com:3128")
            assert res == "http://my-corporate-proxy.com:3128"

            # 2. settings.telegram_proxy_url configured
            with patch.object(settings, "telegram_proxy_url", "socks5://settings-proxy:1080"):
                res_settings = resolve_telegram_proxy(configured_url=None)
                assert res_settings == "socks5://settings-proxy:1080"

            # 3. configured_url overrides settings.telegram_proxy_url
            with patch.object(settings, "telegram_proxy_url", "socks5://settings-proxy:1080"):
                res_override = resolve_telegram_proxy(configured_url="http://override-proxy:8080")
                assert res_override == "http://override-proxy:8080"
    finally:
        srv1.close()
        srv2.close()


def test_proxy_port_selection_combinations():
    """
    Stress-tests port selection logic across all 4 availability permutations:
    1. Both 10808 and 7890 open -> 10808 (SOCKS5) chosen.
    2. Only 7890 open -> 7890 (HTTP) chosen.
    3. Only 10808 open -> 10808 (SOCKS5) chosen.
    4. Neither open -> None returned.
    """
    srv1, port1 = _create_mock_listener()
    srv2, port2 = _create_mock_listener()

    mock_candidates = [
        ("127.0.0.1", port1, f"socks5://127.0.0.1:{port1}", "Mock SOCKS5"),
        ("127.0.0.1", port2, f"http://127.0.0.1:{port2}", "Mock HTTP"),
    ]

    try:
        with patch("src.bot.proxy.LOCAL_PROXY_CANDIDATES", mock_candidates):
            with patch.object(settings, "telegram_proxy_url", None):
                # Permutation 1: Both open
                assert resolve_telegram_proxy() == f"socks5://127.0.0.1:{port1}"

                # Permutation 2: Close port1 -> port2 open
                srv1.close()
                assert resolve_telegram_proxy() == f"http://127.0.0.1:{port2}"

                # Permutation 3: Reopen port1, close port2
                srv1_new, port1_new = _create_mock_listener()
                srv2.close()
                mock_candidates_3 = [
                    ("127.0.0.1", port1_new, f"socks5://127.0.0.1:{port1_new}", "Mock SOCKS5"),
                    ("127.0.0.1", port2, f"http://127.0.0.1:{port2}", "Mock HTTP (Closed)"),
                ]
                with patch("src.bot.proxy.LOCAL_PROXY_CANDIDATES", mock_candidates_3):
                    assert resolve_telegram_proxy() == f"socks5://127.0.0.1:{port1_new}"
                srv1_new.close()

                # Permutation 4: Both closed -> None
                mock_candidates_4 = [
                    ("127.0.0.1", port1, f"socks5://127.0.0.1:{port1}", "Mock SOCKS5 (Closed)"),
                    ("127.0.0.1", port2, f"http://127.0.0.1:{port2}", "Mock HTTP (Closed)"),
                ]
                with patch("src.bot.proxy.LOCAL_PROXY_CANDIDATES", mock_candidates_4):
                    assert resolve_telegram_proxy() is None
    finally:
        try:
            srv1.close()
        except Exception:
            pass
        try:
            srv2.close()
        except Exception:
            pass


def test_check_port_open_rapid_stress_no_leaks():
    """
    Empirical stress-test:
    Runs repeated port checks against a closed port and verifies:
    - Returns False
    - Context manager ensures zero OS socket handle leaks (psutil.num_handles invariant)
    - Bounded execution time on Windows (< 3.0s for 25 checks)
    """
    closed_port = 58912  # Ephemeral closed port
    proc = psutil.Process(os.getpid())
    handles_before = proc.num_handles()

    start_time = time.perf_counter()
    for _ in range(25):
        is_open = check_port_open("127.0.0.1", closed_port, timeout=0.05)
        assert is_open is False
    elapsed = time.perf_counter() - start_time

    handles_after = proc.num_handles()
    # Handle count must not grow proportionally with checks (delta <= 2 for runtime fluctuations)
    delta = handles_after - handles_before
    assert elapsed < 3.0, f"25 socket checks took too long: {elapsed:.2f}s"
    assert delta <= 2, f"Handle leak detected: before={handles_before}, after={handles_after}, delta={delta}"


def test_check_port_open_blackhole_timeout_bounded():
    """
    Empirical timeout boundary test:
    Queries non-routable TEST-NET-1 (192.0.2.1) where TCP SYN packets are discarded.
    Verifies that the timeout parameter strictly bounds execution time.
    """
    target_timeout = 0.25
    start_time = time.perf_counter()
    res = check_port_open("192.0.2.1", 80, timeout=target_timeout)
    elapsed = time.perf_counter() - start_time

    assert res is False
    assert elapsed < 1.0, f"Socket did not timeout promptly: elapsed={elapsed:.2f}s"


def test_check_port_open_malformed_inputs_graceful():
    """
    Edge case mining:
    Verifies that invalid IPs, non-resolvable DNS, and out-of-range ports
    fail gracefully with False and do not raise unhandled exceptions.
    """
    # Empty host
    assert check_port_open("", 80, timeout=0.05) is False
    # Out of range port
    assert check_port_open("127.0.0.1", 999999, timeout=0.05) is False
    # Negative port
    assert check_port_open("127.0.0.1", -5, timeout=0.05) is False


def test_create_bot_session_supported_schemes():
    """
    Verifies creation of AiohttpSession for valid supported proxy schemes (HTTP, SOCKS5).
    """
    for url in [
        "http://proxy.example.com:8080",
        "socks5://127.0.0.1:10808",
    ]:
        session = create_bot_session(url)
        assert isinstance(session, AiohttpSession)
        assert session.proxy == url

    # Whitespace padding stripped
    session_padded = create_bot_session("   socks5://127.0.0.1:10808   \n")
    assert isinstance(session_padded, AiohttpSession)
    assert session_padded.proxy == "socks5://127.0.0.1:10808"

    # Falsy inputs return None
    assert create_bot_session(None) is None
    assert create_bot_session("") is None
    assert create_bot_session("   \t  ") is None


def test_create_bot_session_robustness():
    """
    Robustness test for proxy session creation:
    1. HTTP and HTTPS schemes are supported and create valid AiohttpSession (HTTPS normalized to http).
    2. SOCKS5 and SOCKS5H schemes are supported and create valid AiohttpSession (SOCKS5H normalized to socks5).
    3. Unsupported/malformed schemes (e.g. ftp://, invalid) do NOT raise exceptions,
       but log an error and safely return None (direct connection fallback).
    """
    # 1. HTTP
    sess_http = create_bot_session("http://proxy.example.com:8080")
    assert isinstance(sess_http, AiohttpSession)
    assert sess_http.proxy == "http://proxy.example.com:8080"

    # 2. HTTPS (normalized to http for CONNECT proxy)
    sess_https = create_bot_session("https://proxy.example.com:8443")
    assert isinstance(sess_https, AiohttpSession)
    assert sess_https.proxy == "http://proxy.example.com:8443"

    # 3. SOCKS5
    sess_socks5 = create_bot_session("socks5://127.0.0.1:10808")
    assert isinstance(sess_socks5, AiohttpSession)
    assert sess_socks5.proxy == "socks5://127.0.0.1:10808"

    # 4. SOCKS5H (normalized to socks5)
    sess_socks5h = create_bot_session("socks5h://127.0.0.1:10808")
    assert isinstance(sess_socks5h, AiohttpSession)
    assert sess_socks5h.proxy == "socks5://127.0.0.1:10808"

    # 5. Unsupported schemes safely fallback to None without unhandled crash
    assert create_bot_session("ftp://proxy.local:21") is None
    assert create_bot_session("gopher://old.proxy:70") is None
    assert create_bot_session("://broken-url") is None


@pytest.mark.asyncio
async def test_async_port_check_does_not_starve_event_loop():
    """
    Stress-tests event loop responsiveness:
    Ensures that concurrent coroutines continue ticking while port checks occur.
    """
    tick_counter = 0
    stop_ticks = False

    async def ticker():
        nonlocal tick_counter
        while not stop_ticks:
            tick_counter += 1
            await asyncio.sleep(0.01)

    ticker_task = asyncio.create_task(ticker())

    for _ in range(15):
        await asyncio.to_thread(check_port_open, "127.0.0.1", 58913, 0.05)

    stop_ticks = True
    await ticker_task

    assert tick_counter >= 3, f"Ticker was starved: ticks={tick_counter}"
