"""
AutoResearchStock — Application Settings
Loads from .env via pydantic-settings. Validates at startup.
"""
from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Project root (parent of src/core/)
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent


class Settings(BaseSettings):
    """Application settings loaded from environment variables / .env file."""

    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ── System ──
    tz: str = Field(default="Asia/Seoul", alias="TZ")

    # ── Application ──
    app_env: Literal["development", "staging", "production", "test"] = Field(
        default="development", alias="APP_ENV"
    )
    debug: bool = Field(default=False, alias="DEBUG")
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = Field(
        default="INFO", alias="LOG_LEVEL"
    )
    app_port: int = Field(default=8000, alias="APP_PORT")
    cors_origins: list[str] = Field(default=["*"], alias="CORS_ORIGINS")

    # ── Database ──
    db_url: str = Field(..., alias="DB_URL")
    db_host_port: int = Field(default=5432, alias="DB_HOST_PORT")

    # ── Grafana ──
    grafana_host_port: int = Field(default=3000, alias="GRAFANA_HOST_PORT")
    grafana_service_account_token: str = Field(
        default="", alias="GRAFANA_SERVICE_ACCOUNT_TOKEN"
    )

    # ── GitHub ──
    github_token: str = Field(default="", alias="GITHUB_TOKEN")

    # ── Telegram ──
    telegram_bot_token: str = Field(default="", alias="TELEGRAM_BOT_TOKEN")
    telegram_chat_id: str = Field(default="", alias="TELEGRAM_CHAT_ID")
    telegram_chat_id_checker: str = Field(default="", alias="TELEGRAM_CHAT_ID_CHECKER")

    # ── AI / LLM ──
    llm_api_key_ops: str = Field(default="", alias="LLM_API_KEY_OPS")
    llm_api_key_dev: str = Field(default="", alias="LLM_API_KEY_DEV")

    # ── KIS (Korea Investment & Securities) ──
    kis_app_key: str = Field(default="", alias="KIS_APP_KEY")
    kis_app_secret: str = Field(default="", alias="KIS_APP_SECRET")
    kis_account_number: str = Field(default="", alias="KIS_ACCOUNT_NUMBER")
    kis_account_type: str = Field(default="paper", alias="KIS_ACCOUNT_TYPE")
    kis_base_url: str = Field(default="", alias="KIS_BASE_URL")

    # ── NAS ──
    nas_ssh_host: str = Field(default="", alias="NAS_SSH_HOST")
    nas_ssh_port: int = Field(default=22, alias="NAS_SSH_PORT")
    nas_ssh_user: str = Field(default="", alias="NAS_SSH_USER")
    nas_ssh_password: str = Field(default="", alias="NAS_SSH_PASSWORD")
    nas_domain: str = Field(default="", alias="NAS_DOMAIN")
    nas_mcp_url: str = Field(default="", alias="NAS_MCP_URL")

    # ── Portainer ──
    portainer_domain: str = Field(default="", alias="PORTAINER_DOMAIN")
    portainer_user: str = Field(default="", alias="PORTAINER_USER")
    portainer_password: str = Field(default="", alias="PORTAINER_PASSWORD")

    @field_validator("db_url")
    @classmethod
    def validate_db_url(cls, v: str) -> str:
        if not v or "postgresql" not in v:
            raise ValueError(
                "DB_URL must be a valid PostgreSQL connection string "
                "(e.g. postgresql+psycopg://user:pass@host:port/dbname)"
            )
        return v

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def is_development(self) -> bool:
        return self.app_env == "development"

    @property
    def effective_telegram_chat_id(self) -> str:
        """Return the checker chat ID if set, otherwise the main chat ID."""
        return self.telegram_chat_id_checker or self.telegram_chat_id


# Singleton accessor with lazy init (so import doesn't fail if .env is missing)
_settings: Settings | None = None


def get_settings() -> Settings:
    """Get or create the singleton settings instance."""
    global _settings
    if _settings is None:
        _settings = Settings()  # type: ignore[call-arg]
    return _settings
