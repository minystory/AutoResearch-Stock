"""
test_main.py — Tests for src.main FastAPI app
"""
from __future__ import annotations

import os
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client():
    """Create a TestClient with a minimal .env for settings."""
    os.environ["DB_URL"] = "postgresql+psycopg://user:pass@localhost:5432/test"
    from src.main import app
    return TestClient(app)


def test_root_endpoint(client):
    """GET / returns service info."""
    response = client.get("/")
    assert response.status_code == 200
    data = response.json()
    assert data["service"] == "AutoResearchStock"
    assert data["status"] == "running"


def test_health_endpoint(client):
    """GET /health returns 200 with health info."""
    response = client.get("/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "healthy"
    assert "app_env" in data
    assert "tz" in data
    assert data["db_configured"] is True


def test_ready_endpoint(client):
    """GET /ready returns readiness status."""
    response = client.get("/ready")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ready"
    assert "checks" in data
    assert data["checks"]["db_url_set"] == "ok"


def test_config_endpoint(client):
    """GET /config returns non-sensitive config summary."""
    response = client.get("/config")
    assert response.status_code == 200
    data = response.json()
    assert "app_env" in data
    assert "tz" in data
    assert "log_level" in data
    # Should NOT contain secrets
    assert "token" not in str(data).lower()
    assert "password" not in str(data).lower()
