\
\
\
\
\
\
\
\
\
\
\
\
import asyncio
import logging
import os
from typing import Optional, Dict, Any
logger = logging.getLogger(__name__)
GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta"
class GeminiClient:
\
\
\
\
\
\
    def __init__(self, api_key: str, use_proxy: bool = True, use_vpn: bool = False):
        self.api_key = api_key
        self.use_proxy = use_proxy
        self.use_vpn = use_vpn
        self.session: Optional[Any] = None
        self.proxy_url: Optional[str] = None
        self.api_base = GEMINI_API_BASE
    async def initialize(self) -> bool:
\
\
\
\
        if self.use_proxy:
            from src.services.proxy_service import ensure_local_proxy_running, get_local_proxy_url
            if await asyncio.to_thread(ensure_local_proxy_running):
                self.proxy_url = get_local_proxy_url()
                logger.info("Local SOCKS5 proxy (ciadpi) is running: %s", self.proxy_url)
            else:
                logger.warning("Could not start local proxy, falling back")
                self.use_proxy = False
        if self.use_vpn:
            from src.services.vpn_service import connect_amnezia_sync
            vpn_result = await asyncio.to_thread(connect_amnezia_sync)
            if vpn_result.get("success"):
                logger.info("VPN connected: %s", vpn_result.get("message"))
                from src.services.vpn_service import query_public_ip
                ip_info = await asyncio.to_thread(query_public_ip)
                logger.info("Public IP after VPN: %s (%s)", ip_info.get("ip"), ip_info.get("country"))
            else:
                logger.warning("VPN connection failed: %s", vpn_result.get("message"))
                self.use_vpn = False
        return await self._create_session()
    async def _create_session(self) -> bool:
\
\
        try:
            import aiohttp
            from aiohttp import ClientSession
            proxy = None
            if self.use_proxy and self.proxy_url:
                proxy = self.proxy_url
                logger.info("Using proxy for Gemini API: %s", proxy)
            else:
                logger.info("Using direct connection for Gemini API")
            connector = None
            if proxy:
                connector = aiohttp.ProxyConnector.from_url(proxy)
            timeout = aiohttp.ClientTimeout(total=30)
            self.session = ClientSession(
                connector=connector,
                timeout=timeout,
            )
            test_url = f"{self.api_base}/model:generateContent?key={self.api_key}"
            test_payload = {
                "contents": [{"role": "user", "parts": [{"text": "Test"}]}],
                "generationConfig": {"temperature": 0.0, "maxOutputTokens": 1}
            }
            async with self.session.post(test_url, json=test_payload) as resp:
                if resp.status == 200:
                    logger.info("Gemini API session established successfully")
                    return True
                elif resp.status == 400:
                    error_text = await resp.text()
                    if "User location is not supported" in error_text:
                        logger.error("Gemini API location error: %s", error_text)
                        return await self._handle_location_error(resp)
                    return False
                else:
                    logger.warning("Gemini API test returned status: %d", resp.status)
                    return False
        except Exception as e:
            logger.warning("Failed to create Gemini session: %s", e)
            return False
    async def _handle_location_error(self, resp) -> bool:
\
\
        logger.info("Attempting to handle location error...")
        if self.proxy_url:
            from src.services.proxy_service import restart_local_proxy
            await asyncio.to_thread(restart_local_proxy)
            self.proxy_url = None                      
        return await self._create_session(use_proxy=False)
    async def generate_content(self, prompt: str, **kwargs) -> Optional[Dict[str, Any]]:
\
\
\
\
        if not self.session:
            logger.error("Gemini session not initialized. Call initialize() first.")
            return None
        url = f"{self.api_base}/model:generateContent?key={self.api_key}"
        contents = [{"role": "user", "parts": [{"text": prompt}]}]
        generation_config = kwargs.get("generationConfig", {"temperature": 0.5, "maxOutputTokens": 1000})
        payload = {
            "contents": contents,
            "generationConfig": generation_config
        }
        try:
            async with self.session.post(url, json=payload) as resp:
                if resp.status == 200:
                    import json
                    result = await resp.json()
                    return result
                elif resp.status == 400:
                    error_text = await resp.text()
                    logger.error("Gemini API error 400: %s", error_text)
                    if "User location is not supported" in error_text:
                        logger.info("Location error detected, re-initializing...")
                        await self.shutdown()
                        await self.initialize()
                        return await self.generate_content(prompt, **kwargs)
                    return None
                else:
                    logger.error("Gemini API error: status %d", resp.status)
                    return None
        except Exception as e:
            logger.error("Gemini API request exception: %s", e)
            try:
                await self.shutdown()
                await self.initialize()
                return await self.generate_content(prompt, **kwargs)
            except Exception:
                return None
    async def shutdown(self) -> None:
        if self.session:
            await self.session.close()
            self.session = None
        try:
            from src.services.proxy_service import stop_local_proxy
            await asyncio.to_thread(stop_local_proxy)
        except Exception:
            pass
async def generate_with_gemini(
    api_key: str,
    prompt: str,
    use_proxy: bool = True,
    use_vpn: bool = False,
    **kwargs
) -> Optional[Dict[str, Any]]:
\
\
\
\
\
\
\
\
\
\
\
    client = GeminiClient(api_key=api_key, use_proxy=use_proxy, use_vpn=use_vpn)
    if await client.initialize():
        return await client.generate_content(prompt, **kwargs)
    else:
        logger.error("Failed to initialize Gemini client")
        return None
_gemini_client: Optional[GeminiClient] = None
async def get_gemini_client(api_key: str, use_proxy: bool = True, use_vpn: bool = False) -> GeminiClient:
    global _gemini_client
    _gemini_client = GeminiClient(api_key=api_key, use_proxy=use_proxy, use_vpn=use_vpn)
    await _gemini_client.initialize()
    return _gemini_client
async def cleanup_gemini_client() -> None:
    global _gemini_client
    if _gemini_client:
        await _gemini_client.shutdown()
        _gemini_client = None
