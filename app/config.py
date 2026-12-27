"""Settings come from environment variables, so the same code runs locally and live."""

from functools import lru_cache
from typing import Literal
from urllib.parse import urlsplit

from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", populate_by_name=True)

    # Neon gives two addresses. We hold a few connections of our own, so we want the direct one:
    # its shared pool refuses the time limits that we set on every connection.
    database_url: str = Field(
        validation_alias=AliasChoices("DATABASE_URL_UNPOOLED", "DATABASE_URL")
    )
    environment: Literal["local", "test", "production"] = "local"
    public_base_url: str = "http://localhost:8000"

    # Vercel sets VERCEL=1. It runs us behind its own proxy, in several copies at once.
    vercel: bool = False

    db_pool_size: int = 20
    # The pool is our waiting line: in a burst, requests queue here for a free connection.
    db_pool_wait_seconds: float = 10
    db_statement_timeout_ms: int = 3000
    db_lock_timeout_ms: int = 2000

    web_session_days: int = 7
    mcp_token_days: int = 30
    eval_token_days: int = 7

    # Sign in with Google. Without both, the button is hidden and passwords still work.
    google_client_id: str = ""
    google_client_secret: SecretStr = SecretStr("")

    login_per_minute_email: int = 5
    login_per_minute_ip: int = 30
    signup_per_minute_ip: int = 10
    eval_token_per_minute_ip: int = 60
    calls_per_minute_user: int = 120

    confirmation_minutes: int = 10
    second_confirmation_above: int = 2000

    # Delivery time: straight-line distance, made longer because roads bend, at a steady speed.
    road_factor: float = 1.3
    rider_km_per_hour: float = 25

    # The order simulator: seconds after placing at which each status begins.
    accepted_after_seconds: int = 30
    preparing_after_seconds: int = 90
    out_for_delivery_after_seconds: int = 150
    delivered_after_seconds: int = 210

    # How often a live tracking stream looks for a change, such as a cancellation.
    tracking_check_seconds: float = 2
    group_hours: int = 3
    # Asks open-meteo.com about the city centre. Off: Genie still knows the time.
    weather: bool = True

    # Search may show prices this old. Cart, preview and place always read the database.
    catalogue_cache_seconds: int = 30

    # Genie. One key is enough. With both, the second AI takes over when the first is down.
    # Without a key everything else still works and the chat says it is not set up.
    anthropic_api_key: SecretStr | None = None
    gemini_api_key: SecretStr | None = None
    genie_first_provider: Literal["anthropic", "gemini"] = "anthropic"
    anthropic_model: str = "claude-opus-5-6"
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_backup_model: str = "gemini-3.8-flash"  # empty: none
    genie_effort: Literal["low", "medium", "high"] = "medium"
    genie_max_tool_rounds: int = 8
    genie_turn_seconds: int = 90
    genie_tool_seconds: int = 10
    genie_messages_per_minute_user: int = 10
    genie_messages_per_minute_ip: int = 30
    genie_chats_at_once: int = 20
    genie_chats_waiting: int = 50
    genie_wait_seconds: int = 15
    # Anyone can create test users, so a limit per user alone would not protect the bill.
    genie_dollars_per_day: float = 5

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
