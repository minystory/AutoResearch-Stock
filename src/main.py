"""
AutoResearchStock — FastAPI Application Entry Point
Usage:
    uvicorn src.main:app --reload --host 0.0.0.0 --port 8000
"""
from __future__ import annotations

import logging
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from src.core.settings import get_settings

# ── Logging setup ──
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    stream=sys.stdout,
)
logger = logging.getLogger("autoresearchstock")


# ── Response models ──
class HealthResponse(BaseModel):
    status: str
    app_env: str
    tz: str
    db_configured: bool


class ReadinessResponse(BaseModel):
    status: str
    checks: dict[str, str]


class ConfigResponse(BaseModel):
    app_env: str
    tz: str
    log_level: str
    db_host: str
    grafana_port: int
    nas_configured: bool
    portainer_configured: bool


# ── Lifespan context ──
@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Application startup/shutdown lifecycle."""
    settings = get_settings()
    logger.info(
        "Starting AutoResearchStock | env=%s | tz=%s | debug=%s",
        settings.app_env,
        settings.tz,
        settings.debug,
    )
    yield
    logger.info("Shutting down AutoResearchStock")


# ── App instance ──
app = FastAPI(
    title="AutoResearchStock",
    description="AI-driven quantitative stock trading system for Korean markets",
    version="0.1.0",
    lifespan=lifespan,
)

# CORS middleware (configure origins based on deployment)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # TODO: restrict to specific origins in production
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ── Endpoints ──
@app.get("/", response_model=dict[str, str])
async def root() -> dict[str, str]:
    """Root endpoint - service info."""
    return {
        "service": "AutoResearchStock",
        "version": "0.1.0",
        "status": "running",
    }


@app.get("/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    """Liveness check - returns 200 if the process is alive."""
    settings = get_settings()
    return HealthResponse(
        status="healthy",
        app_env=settings.app_env,
        tz=settings.tz,
        db_configured=bool(settings.db_url),
    )


@app.get("/ready", response_model=ReadinessResponse)
async def ready() -> ReadinessResponse:
    """Readiness check - verifies external dependencies are reachable."""
    settings = get_settings()
    checks: dict[str, str] = {}

    # Check DB URL is set
    checks["db_url_set"] = "ok" if settings.db_url else "missing"

    # Check critical API keys (warn if missing, but don't fail readiness)
    checks["github_token"] = "ok" if settings.github_token else "missing"
    checks["telegram_bot"] = "ok" if settings.telegram_bot_token else "missing"
    checks["llm_ops"] = "ok" if settings.llm_api_key_ops else "missing"

    # Overall: ready if DB is configured
    overall = "ready" if checks["db_url_set"] == "ok" else "not_ready"
    return ReadinessResponse(status=overall, checks=checks)


@app.get("/config", response_model=ConfigResponse)
async def config_summary() -> ConfigResponse:
    """Configuration summary (non-sensitive values only)."""
    settings = get_settings()
    return ConfigResponse(
        app_env=settings.app_env,
        tz=settings.tz,
        log_level=settings.log_level,
        db_host=settings.db_url.split("@")[-1] if "@" in settings.db_url else "unknown",
        grafana_port=settings.grafana_host_port,
        nas_configured=bool(settings.nas_ssh_host),
        portainer_configured=bool(settings.portainer_domain),
    )
