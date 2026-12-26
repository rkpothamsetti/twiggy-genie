"""Settings come from environment variables, so the same code runs locally and live."""

from functools import lru_cache
from typing import Literal
from urllib.parse import urlsplit

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str
    environment: Literal["local", "test", "production"] = "local"
    public_base_url: str = "http://localhost:8000"

    db_pool_size: int = 20
    db_pool_wait_seconds: float = 2
    db_statement_timeout_ms: int = 3000
    db_lock_timeout_ms: int = 2000

    web_session_days: int = 7
    mcp_token_days: int = 30
    eval_token_days: int = 7

    login_per_minute_email: int = 5
    login_per_minute_ip: int = 30
    signup_per_minute_ip: int = 10
    eval_token_per_minute_ip: int = 60
    mcp_calls_per_minute_user: int = 120

    @field_validator("database_url")
    @classmethod
    def use_async_driver(cls, url: str) -> str:
        """Hosts hand out postgres:// URLs; SQLAlchemy needs the async driver named."""
        for prefix in ("postgres://", "postgresql://"):
            if url.startswith(prefix):
                url = "postgresql+asyncpg://" + url.removeprefix(prefix)
        # asyncpg calls this option "ssl", and does not know channel_binding.
        url = url.replace("sslmode=", "ssl=")
        for extra in ("&channel_binding=require", "channel_binding=require&"):
            url = url.replace(extra, "")
        return url

    @field_validator("public_base_url")
    @classmethod
    def no_trailing_slash(cls, url: str) -> str:
        return url.rstrip("/")

    @model_validator(mode="after")
    def live_site_needs_https(self) -> "Settings":
        if self.is_production and not self.public_base_url.startswith("https://"):
            raise ValueError("PUBLIC_BASE_URL must start with https:// in production")
        return self

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    @property
    def public_host(self) -> str:
        return urlsplit(self.public_base_url).netloc


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
