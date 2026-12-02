import os
from typing import List, Optional
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from src.core.secret_crypto import decrypt_secret, migrate_env_secrets
_ROOT_ENV_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), ".env")
try:
    from pathlib import Path as _Path
    migrate_env_secrets(_Path(_ROOT_ENV_PATH))
except Exception:
    pass
class Settings(BaseSettings):
    telegram_bot_token: str = Field(..., alias="TELEGRAM_BOT_TOKEN")
    admin_user_ids: List[int] = Field(default_factory=list, alias="ADMIN_USER_IDS")
    default_workspace: str = Field(default="H:\\", alias="DEFAULT_WORKSPACE")
    auto_screenshot_on_finish: bool = Field(default=True, alias="AUTO_SCREENSHOT_ON_FINISH")
    step_poll_interval: float = Field(default=2.0, alias="STEP_POLL_INTERVAL")
    antigravity_executable_path: Optional[str] = Field(default=None, alias="ANTIGRAVITY_EXECUTABLE_PATH")
    telegram_proxy_url: Optional[str] = Field(default=None, alias="TELEGRAM_PROXY_URL")
    telegram_api_base: Optional[str] = Field(default=None, alias="TELEGRAM_API_BASE")
    telegram_bypass_mode: str = Field(default="auto", alias="TELEGRAM_BYPASS_MODE")
    byedpi_args: Optional[str] = Field(default=None, alias="BYEDPI_ARGS")
    amnezia_exe_path: str = Field(default=r"C:\Program Files\AmneziaVPN\AmneziaVPN.exe", alias="AMNEZIA_EXE_PATH")
    vpn_interface_keywords: List[str] = Field(
        default_factory=lambda: ["Amnezia", "wintun", "WireGuard", "tun"],
        alias="VPN_INTERFACE_KEYWORDS"
    )
    telegram_webapp_url: Optional[str] = Field(default=None, alias="TELEGRAM_WEBAPP_URL")
    webapp_port: int = Field(default=8090, alias="WEBAPP_PORT")
    gemini_api_key: Optional[str] = Field(default=None, alias="GEMINI_API_KEY")
    model_config = SettingsConfigDict(
        env_file=os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), ".env"),
        env_file_encoding="utf-8",
        extra="ignore"
    )
    @field_validator("telegram_bot_token", "gemini_api_key", mode="before")
    @classmethod
    def decrypt_dpapi_secret(cls, v):
        if isinstance(v, str):
            return decrypt_secret(v)
        return v
    @field_validator("admin_user_ids", mode="before")
    @classmethod
    def parse_admin_ids(cls, v):
        if isinstance(v, str):
            parts = [p.strip() for p in v.split(",") if p.strip()]
            return [int(p) for p in parts]
        elif isinstance(v, (int, float)):
            return [int(v)]
        elif isinstance(v, list):
            return [int(x) for x in v]
        return []
settings = Settings()
