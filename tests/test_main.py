"""
test_main.py — Tests for src.main FastAPI app
"""
from __future__ import annotations

import os
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client() -> TestClient:
    """Create a TestClient with a minimal .env for settings."""
    os.environ["DB_URL"] = "postgresql+psycopg://user:pass@localhost:5432/test"
    from src.main import app
    return TestClient(app)


def test_root_endpoint(client: TestClient) -> None:
    """GET / returns service info."""
    response = client.get("/")
    assert response.status_code == 200
    data = response.json()
    assert data["service"] == "AutoResearchStock"
    assert data["status"] == "running"


def test_health_endpoint(client: TestClient) -> None:
    """GET /health returns 200 with health info."""
    response = client.get("/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "healthy"
    assert "app_env" in data
    assert "tz" in data
    assert data["db_configured"] is True


def test_ready_endpoint_db_reachable(client: TestClient) -> None:
    """GET /ready returns 'ready' when DB ping succeeds."""
    with patch("src.main.asyncpg.connect", new_callable=AsyncMock) as mock_connect:
        mock_conn = AsyncMock()
        mock_conn.execute = AsyncMock(return_value="SELECT 1")
        mock_conn.close = AsyncMock()
        mock_connect.return_value = mock_conn

        response = client.get("/ready")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "ready"
        assert data["checks"]["db_reachable"] == "ok"
        assert data["checks"]["db_url_set"] == "ok"


def test_ready_endpoint_db_unreachable(client: TestClient) -> None:
    """GET /ready returns 'not_ready' when DB ping fails."""
    with patch("src.main.asyncpg.connect", new_callable=AsyncMock) as mock_connect:
        mock_connect.side_effect = ConnectionRefusedError("DB down")

        response = client.get("/ready")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "not_ready"
        assert "error" in data["checks"]["db_reachable"]


def test_metrics_endpoint(client: TestClient) -> None:
    """GET /metrics returns Prometheus-format metrics."""
    response = client.get("/metrics")
    assert response.status_code == 200
    assert "text/plain" in response.headers["content-type"]
    body = response.text
    assert "# HELP" in body or "# TYPE" in body


def test_config_endpoint(client: TestClient) -> None:
    """GET /config returns non-sensitive config summary (ConfigResponse model)."""
    response = client.get("/config")
    assert response.status_code == 200
    data: dict[str, Any] = response.json()
    assert data["app_env"] == "development"
    assert data["tz"] == "Asia/Seoul"
    assert "log_level" in data
    assert isinstance(data["grafana_port"], int)
    assert isinstance(data["nas_configured"], bool)
    assert isinstance(data["portainer_configured"], bool)
    body_text = str(data).lower()
    assert "github_token" not in body_text
    assert "password" not in body_text


def test_strip_sqlalchemy_driver() -> None:
    """_strip_sqlalchemy_driver correctly handles SQLAlchemy-style URLs."""
    from src.main import _strip_sqlalchemy_driver
    assert _strip_sqlalchemy_driver("postgresql+psycopg://u:p@host:5432/db") == \
        "postgresql://u:p@host:5432/db"
    assert _strip_sqlalchemy_driver("postgresql+asyncpg://u:p@host:5432/db") == \
        "postgresql://u:p@host:5432/db"
    assert _strip_sqlalchemy_driver("postgresql://u:p@host:5432/db") == \
        "postgresql://u:p@host:5432/db"
    assert _strip_sqlalchemy_driver("not-a-url") == "not-a-url"
    assert _strip_sqlalchemy_driver("") == ""
