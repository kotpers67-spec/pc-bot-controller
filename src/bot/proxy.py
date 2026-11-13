import logging
import socket
from typing import Optional
from urllib.parse import urlsplit, urlunsplit
from aiogram.client.session.aiohttp import AiohttpSession
from src.core.config import settings

logger = logging.getLogger(__name__)

# Known local proxy ports for ByeDPI / V2Ray / Xray / Clash
LOCAL_PROXY_CANDIDATES = [
    ("127.0.0.1", 10800, "socks5://127.0.0.1:10800", "SOCKS5 (ByeDPI/Local)"),
    ("127.0.0.1", 10808, "socks5://127.0.0.1:10808", "SOCKS5 (V2Ray/Xray)"),
    ("127.0.0.1", 7890, "http://127.0.0.1:7890", "HTTP (Clash/Mihomo)"),
]


def check_port_open(host: str, port: int, timeout: float = 0.4) -> bool:
    """
    Performs a fast non-blocking TCP handshake check to determine
    if a local proxy port is actively listening.
    """
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            res = s.connect_ex((host, port))
            return res == 0
    except Exception as e:
        logger.debug("Port check %s:%d failed: %s", host, port, e)
        return False


def normalize_proxy_url(proxy_url: str) -> str:
    """
    Normalizes proxy URL schemes for aiogram / aiohttp-socks compatibility:
    - 'https://' -> 'http://' (aiohttp-socks / python_socks expects http for CONNECT tunneling)
    - 'socks5h://' -> 'socks5://' (aiohttp-socks handles remote DNS resolution by default)
    - 'socks4a://' -> 'socks4://'
    Preserves all other schemes, credentials, hosts, and ports.
    """
    clean_url = str(proxy_url).strip()
    if not clean_url:
        return clean_url
    try:
        parts = urlsplit(clean_url)
        scheme_lower = parts.scheme.lower()
        if scheme_lower == "https":
            return urlunsplit(("http", parts.netloc, parts.path, parts.query, parts.fragment))
        elif scheme_lower == "socks5h":
            return urlunsplit(("socks5", parts.netloc, parts.path, parts.query, parts.fragment))
        elif scheme_lower == "socks4a":
            return urlunsplit(("socks4", parts.netloc, parts.path, parts.query, parts.fragment))
        return clean_url
    except Exception as e:
        logger.debug("Failed to normalize proxy URL '%s': %s", clean_url, e)
        return clean_url


def resolve_telegram_proxy(configured_url: Optional[str] = None) -> Optional[str]:
    """
    Resolves the Telegram API proxy URL following the precedence:
    1. Explicit `configured_url` argument (or `TELEGRAM_PROXY_URL` in settings/.env if configured_url is None).
    2. Auto-detection on localhost:
       - ByeDPI (127.0.0.1:10800) self-healed and verified.
       - V2Ray / Xray (127.0.0.1:10808 socks5).
       - Clash / Mihomo (127.0.0.1:7890 http).
    3. Direct connection fallback with a logging warning.
    """
    from src.services.proxy_service import ensure_local_proxy_running

    proxy_val = configured_url
    if proxy_val is None:
        proxy_val = getattr(settings, "telegram_proxy_url", None)

    # 1. Configured URL
    if proxy_val and str(proxy_val).strip():
        resolved = str(proxy_val).strip()
        if "10800" in resolved:
            ensure_local_proxy_running(10800)
        logger.info("Using configured Telegram proxy: %s", resolved)
        return resolved

    # 2. Check if local ByeDPI can be auto-started or is open
    if ensure_local_proxy_running(10800):
        logger.info("Auto-started / verified ByeDPI SOCKS5 proxy on 127.0.0.1:10800")
        return "socks5://127.0.0.1:10800"

    # 3. Other local proxy candidates
    for host, port, url, desc in LOCAL_PROXY_CANDIDATES:
        if check_port_open(host, port):
            logger.info("Auto-detected local %s proxy at %s:%d -> %s", desc, host, port, url)
            return url

    # 4. Direct connection fallback
    logger.warning(
        "No Telegram proxy configured and no local proxy detected. "
        "Connecting directly to Telegram API."
    )
    return None


def create_bot_session(proxy_url: Optional[str] = None) -> Optional[AiohttpSession]:
    """
    Creates an aiogram AiohttpSession configured with a proxy URL (HTTP, HTTPS, or SOCKS5).
    Normalizes 'https://' to 'http://' and 'socks5h://' to 'socks5://' for aiohttp-socks.
    If proxy_url is None or empty, returns None so aiogram defaults to standard direct session.
    If proxy session initialization fails (e.g. invalid scheme or connector error),
    logs a warning and gracefully falls back to None (direct connection).
    """
    if not proxy_url or not str(proxy_url).strip():
        return None

    clean_url = str(proxy_url).strip()
    normalized_url = normalize_proxy_url(clean_url)

    try:
        logger.info(
            "Initializing aiogram AiohttpSession with proxy: %s%s",
            normalized_url,
            f" (normalized from {clean_url})" if normalized_url != clean_url else "",
        )
        return AiohttpSession(proxy=normalized_url)
    except Exception as e:
        logger.warning(
            "Failed to initialize aiogram AiohttpSession with proxy '%s' (normalized: '%s'): %s. "
            "Falling back to direct connection.",
            clean_url,
            normalized_url,
            e,
        )
        return None
