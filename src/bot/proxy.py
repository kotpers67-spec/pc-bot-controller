import asyncio
import logging
import socket
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit, urlunsplit
from aiogram import Bot
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from src.core.config import settings
logger = logging.getLogger(__name__)
LOCAL_PROXY_CANDIDATES = [
    ("127.0.0.1", 10800, "socks5://127.0.0.1:10800", "SOCKS5 (ByeDPI/Local)"),
    ("127.0.0.1", 10808, "socks5://127.0.0.1:10808", "SOCKS5 (V2Ray/Xray)"),
    ("127.0.0.1", 7890, "http://127.0.0.1:7890", "HTTP (Clash/Mihomo)"),
    ("127.0.0.1", 2080, "socks5://127.0.0.1:2080", "SOCKS5 (Sing-box/Nekoray)"),
    ("127.0.0.1", 10809, "http://127.0.0.1:10809", "HTTP (V2Ray/Nekoray)"),
    ("127.0.0.1", 9050, "socks5://127.0.0.1:9050", "SOCKS5 (Tor)"),
    ("127.0.0.1", 9150, "socks5://127.0.0.1:9150", "SOCKS5 (Tor Browser)"),
    ("127.0.0.1", 1080, "socks5://127.0.0.1:1080", "SOCKS5 (Shadowsocks/Local)"),
]
BYPASS_MODES = ("auto", "combined", "cloudflare", "byedpi", "proxy", "direct")
@dataclass(frozen=True)
class BypassRoute:
    mode: str
    label: str
    proxy_url: Optional[str] = None
    api_base: Optional[str] = None
def check_port_open(host: str, port: int, timeout: float = 0.4) -> bool:
\
\
\
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            res = s.connect_ex((host, port))
            return res == 0
    except Exception as e:
        logger.debug("Port check %s:%d failed: %s", host, port, e)
        return False
def normalize_proxy_url(proxy_url: str) -> str:
\
\
\
\
\
\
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
\
\
\
\
\
\
\
\
    from src.services.proxy_service import ensure_local_proxy_running
    proxy_val = configured_url
    if proxy_val is None:
        proxy_val = getattr(settings, "telegram_proxy_url", None)
    if proxy_val and str(proxy_val).strip():
        resolved = str(proxy_val).strip()
        if "10800" in resolved:
            ensure_local_proxy_running(10800)
        logger.info("Using configured Telegram proxy: %s", resolved)
        return resolved
    if ensure_local_proxy_running(10800):
        logger.info("Auto-started / verified ByeDPI SOCKS5 proxy on 127.0.0.1:10800")
        return "socks5://127.0.0.1:10800"
    for host, port, url, desc in LOCAL_PROXY_CANDIDATES:
        if check_port_open(host, port):
            logger.info("Auto-detected local %s proxy at %s:%d -> %s", desc, host, port, url)
            return url
    logger.warning(
        "No Telegram proxy configured and no local proxy detected. "
        "Connecting directly to Telegram API."
    )
    return None
def resolve_telegram_api_base(configured_base: Optional[str] = None) -> Optional[str]:
\
\
\
\
    base = configured_base
    if base is None:
        base = getattr(settings, "telegram_api_base", None)
    if base and str(base).strip():
        clean = str(base).strip().rstrip("/")
        logger.info("Using Telegram API relay base: %s", clean)
        return clean
    return None
def create_bot_session(
    proxy_url: Optional[str] = None,
    api_base: Optional[str] = None,
) -> Optional[AiohttpSession]:
\
\
\
\
\
\
\
    clean_url = str(proxy_url).strip() if proxy_url and str(proxy_url).strip() else ""
    api = TelegramAPIServer.from_base(api_base) if api_base else None
    if not clean_url and api is None:
        return None
    normalized_url = normalize_proxy_url(clean_url) if clean_url else None
    try:
        if normalized_url:
            logger.info(
                "Initializing aiogram AiohttpSession with proxy: %s%s",
                normalized_url,
                f" (normalized from {clean_url})" if normalized_url != clean_url else "",
            )
        if api is not None:
            logger.info("Initializing aiogram AiohttpSession with API base: %s", api.base)
        return AiohttpSession(proxy=normalized_url, api=api)
    except Exception as e:
        logger.warning(
            "Failed to initialize aiogram AiohttpSession (proxy '%s', api '%s'): %s. "
            "Falling back to direct connection.",
            clean_url,
            api_base,
            e,
        )
        return None
def _resolve_best_proxy_only(configured_proxy: Optional[str] = None, allow_byedpi: bool = True) -> Optional[str]:
    from src.services.proxy_service import ensure_local_proxy_running
    if configured_proxy and configured_proxy.strip():
        p = configured_proxy.strip()
        if "10800" in p and allow_byedpi:
            ensure_local_proxy_running(10800)
        return p
    if allow_byedpi and ensure_local_proxy_running(10800):
        return "socks5://127.0.0.1:10800"
    for host, port, url, _ in LOCAL_PROXY_CANDIDATES:
        if port == 10800 and not allow_byedpi:
            continue
        if check_port_open(host, port):
            return url
    return None
def build_bypass_candidates(
    mode: Optional[str] = None,
    configured_proxy: Optional[str] = None,
    configured_api_base: Optional[str] = None,
) -> List[BypassRoute]:
\
\
\
\
\
\
\
\
    raw_mode = (mode if mode is not None else getattr(settings, "telegram_bypass_mode", "auto")) or "auto"
    m = raw_mode.strip().lower()
    if m not in BYPASS_MODES:
        m = "auto"
    api_base = resolve_telegram_api_base(configured_api_base)
    explicit_proxy = (
        configured_proxy.strip()
        if configured_proxy is not None and str(configured_proxy).strip()
        else (getattr(settings, "telegram_proxy_url", None) or "").strip() or None
    )
    routes: List[BypassRoute] = []
    seen: set = set()
    def _add(route: BypassRoute) -> None:
        key = (route.proxy_url or "", route.api_base or "")
        if key not in seen:
            seen.add(key)
            routes.append(route)
    if m == "direct":
        _add(BypassRoute(mode="direct", label="Прямое подключение"))
        return routes
    if m == "cloudflare":
        if api_base:
            _add(BypassRoute(mode="cloudflare", label=f"Cloudflare Relay ({api_base})", api_base=api_base))
        _add(BypassRoute(mode="direct", label="Прямое подключение (резерв)"))
        return routes
    if m == "byedpi":
        p = _resolve_best_proxy_only("socks5://127.0.0.1:10800", allow_byedpi=True)
        if p:
            _add(BypassRoute(mode="byedpi", label="ByeDPI (127.0.0.1:10800)", proxy_url=p))
        _add(BypassRoute(mode="direct", label="Прямое подключение (резерв)"))
        return routes
    if m == "proxy":
        if explicit_proxy:
            _add(BypassRoute(mode="proxy", label=f"Прокси ({explicit_proxy})", proxy_url=explicit_proxy))
        for host, port, url, desc in LOCAL_PROXY_CANDIDATES:
            if port == 10800:
                continue
            if check_port_open(host, port):
                _add(BypassRoute(mode="proxy", label=desc, proxy_url=url))
        _add(BypassRoute(mode="direct", label="Прямое подключение (резерв)"))
        return routes
    if m == "combined":
        best_proxy = _resolve_best_proxy_only(explicit_proxy, allow_byedpi=True)
        if api_base and best_proxy:
            _add(
                BypassRoute(
                    mode="combined",
                    label="Комбинированный (Cloudflare + Прокси/ByeDPI)",
                    proxy_url=best_proxy,
                    api_base=api_base,
                )
            )
        if api_base:
            _add(BypassRoute(mode="cloudflare", label="Cloudflare Relay", api_base=api_base))
        if best_proxy:
            _add(BypassRoute(mode="proxy", label=f"Прокси/ByeDPI ({best_proxy})", proxy_url=best_proxy))
        _add(BypassRoute(mode="direct", label="Прямое подключение (резерв)"))
        return routes
    best_proxy = _resolve_best_proxy_only(explicit_proxy, allow_byedpi=True)
    if api_base:
        _add(BypassRoute(mode="cloudflare", label="Cloudflare Relay", api_base=api_base))
        if best_proxy:
            _add(
                BypassRoute(
                    mode="combined",
                    label="Комбинированный (Cloudflare + Прокси/ByeDPI)",
                    proxy_url=best_proxy,
                    api_base=api_base,
                )
            )
    if explicit_proxy:
        _add(BypassRoute(mode="proxy", label=f"Прокси ({explicit_proxy})", proxy_url=explicit_proxy))
    if best_proxy and best_proxy != explicit_proxy:
        _add(BypassRoute(mode="byedpi" if "10800" in best_proxy else "proxy", label=f"Локальный прокси ({best_proxy})", proxy_url=best_proxy))
    for host, port, url, desc in LOCAL_PROXY_CANDIDATES:
        if check_port_open(host, port):
            _add(BypassRoute(mode="proxy", label=desc, proxy_url=url))
    _add(BypassRoute(mode="direct", label="Прямое подключение"))
    return routes
async def probe_single_route(token: str, route: BypassRoute, timeout: float = 4.5) -> Dict[str, Any]:
    t0 = time.perf_counter()
    session = create_bot_session(proxy_url=route.proxy_url, api_base=route.api_base)
    bot = Bot(token=token, session=session)
    try:
        me = await asyncio.wait_for(bot.get_me(), timeout=timeout)
        latency_ms = round((time.perf_counter() - t0) * 1000, 1)
        return {
            "mode": route.mode,
            "label": route.label,
            "proxy_url": route.proxy_url,
            "api_base": route.api_base,
            "ok": True,
            "latency_ms": latency_ms,
            "bot_username": me.username,
            "error": None,
        }
    except Exception as exc:
        latency_ms = round((time.perf_counter() - t0) * 1000, 1)
        return {
            "mode": route.mode,
            "label": route.label,
            "proxy_url": route.proxy_url,
            "api_base": route.api_base,
            "ok": False,
            "latency_ms": latency_ms,
            "bot_username": None,
            "error": str(exc),
        }
    finally:
        try:
            await bot.session.close()
        except Exception:
            pass
async def probe_all_bypass_routes(
    token: str,
    mode: Optional[str] = None,
    configured_proxy: Optional[str] = None,
    configured_api_base: Optional[str] = None,
    timeout: float = 4.5,
) -> List[Dict[str, Any]]:
    candidates = build_bypass_candidates(
        mode=mode,
        configured_proxy=configured_proxy,
        configured_api_base=configured_api_base,
    )
    if not token:
        return [
            {
                "mode": r.mode,
                "label": r.label,
                "proxy_url": r.proxy_url,
                "api_base": r.api_base,
                "ok": False,
                "latency_ms": 0.0,
                "error": "Токен бота не задан",
            }
            for r in candidates
        ]
    return list(await asyncio.gather(*(probe_single_route(token, r, timeout=timeout) for r in candidates)))
async def select_working_route(
    token: str,
    mode: Optional[str] = None,
    configured_proxy: Optional[str] = None,
    configured_api_base: Optional[str] = None,
    timeout: float = 4.5,
) -> Tuple[Optional[BypassRoute], List[Dict[str, Any]]]:
    candidates = build_bypass_candidates(
        mode=mode,
        configured_proxy=configured_proxy,
        configured_api_base=configured_api_base,
    )
    results = await probe_all_bypass_routes(
        token=token,
        mode=mode,
        configured_proxy=configured_proxy,
        configured_api_base=configured_api_base,
        timeout=timeout,
    )
    for route, res in zip(candidates, results):
        if res.get("ok"):
            return route, results
    return (candidates[0] if candidates else None), results
