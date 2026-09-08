"""
test_settings.py — Tests for src.core.settings
"""
from __future__ import annotations

import pytest


def test_settings_loads_from_env_file():
    """Settings can be loaded with minimal env vars."""
    from src.core.settings import Settings
    s = Settings(_env_file=None, DB_URL="postgresql+psycopg://user:pass@localhost:5432/db")  # type: ignore[call-arg]
    assert s.tz == "Asia/Seoul"  # default
    assert s.app_port == 8000  # default
    assert s.debug is False  # default


def test_settings_validates_db_url():
    """Settings rejects invalid DB_URL."""
    from pydantic import ValidationError

    from src.core.settings import Settings
    with pytest.raises(ValidationError) as exc_info:
        Settings(_env_file=None, DB_URL="not-a-postgres-url")  # type: ignore[call-arg]
    assert "postgresql" in str(exc_info.value).lower()


def test_settings_accepts_valid_db_url():
    """Settings accepts valid PostgreSQL URL."""
    from src.core.settings import Settings
    s = Settings(_env_file=None, DB_URL="postgresql+psycopg://user:pass@localhost:5432/mydb")  # type: ignore[call-arg]
    assert "postgresql" in s.db_url
    assert "mydb" in s.db_url


def test_is_production_property():
    """is_production returns True only when app_env is 'production'."""
    from src.core.settings import Settings
    s_dev = Settings(_env_file=None, DB_URL="postgresql+psycopg://u:p@h:5432/d", APP_ENV="development")  # type: ignore[call-arg]
    s_prod = Settings(_env_file=None, DB_URL="postgresql+psycopg://u:p@h:5432/d", APP_ENV="production")  # type: ignore[call-arg]
    assert s_dev.is_production is False
    assert s_prod.is_production is True


def test_effective_telegram_chat_id():
    """effective_telegram_chat_id returns checker ID if set, else main."""
    from src.core.settings import Settings
    s1 = Settings(_env_file=None, DB_URL="postgresql+psycopg://u:p@h:5432/d", TELEGRAM_CHAT_ID="main", TELEGRAM_CHAT_ID_CHECKER="")  # type: ignore[call-arg]
    s2 = Settings(_env_file=None, DB_URL="postgresql+psycopg://u:p@h:5432/d", TELEGRAM_CHAT_ID="main", TELEGRAM_CHAT_ID_CHECKER="checker")  # type: ignore[call-arg]
    assert s1.effective_telegram_chat_id == "main"
    assert s2.effective_telegram_chat_id == "checker"


def test_settings_field_count():
    """Settings has all expected fields."""
    from src.core.settings import Settings
    # 24 fields: tz, app_env, debug, log_level, app_port, db_url, db_host_port,
    # grafana_host_port, grafana_service_account_token, github_token,
    # telegram_bot_token, telegram_chat_id, telegram_chat_id_checker,
    # llm_api_key_ops, llm_api_key_dev,
    # nas_ssh_host, nas_ssh_port, nas_ssh_user, nas_ssh_password, nas_domain, nas_mcp_url,
    # portainer_domain, portainer_user, portainer_password
    # kis_app_key, kis_app_secret, kis_account_number, kis_account_type, kis_base_url
    # cors_origins
    assert len(Settings.model_fields) == 30
