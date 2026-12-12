"""App settings, read from SANDBOX_APP_* environment variables."""

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="SANDBOX_APP_",  # SANDBOX_APP_LOG_JSON=true
        extra="forbid",  # a typo in config fails at startup
    )

    currency: str = Field(
        default="USD", min_length=3, max_length=3, description="ISO 4217 code."
    )
    max_discount_percent: int = Field(
        default=50, ge=0, le=100, description="Largest discount an order may get."
    )
    log_json: bool = Field(
        default=False, description="JSON log lines instead of console ones."
    )
