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
from datetime import datetime
from zoneinfo import ZoneInfo

import asyncpg
import holidays
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from pydantic import BaseModel
from starlette.responses import Response

from src.core.settings import Settings, get_settings

HTTP_REQUESTS_TOTAL = Counter(
    "http_requests_total",
    "Total HTTP requests",
    ["method", "endpoint", "status"],
)
HTTP_REQUEST_DURATION = Histogram(
    "http_request_duration_seconds",
    "HTTP request duration in seconds",
    ["method", "endpoint"],
)

WEEKDAY_COUNT = 5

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
    trading: dict[str, bool]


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

# CORS middleware (origins from CORS_ORIGINS; wildcard rejected in production)
_settings = get_settings()
if _settings.is_production and _settings.cors_origins == ["*"]:
    raise RuntimeError("CORS_ORIGINS must be restricted in production")
app.add_middleware(
    CORSMiddleware,
    allow_origins=_settings.cors_origins,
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

    checks["db_url_set"] = "ok" if settings.db_url else "missing"

    db_status = await _check_database(settings.db_url)
    checks["db_reachable"] = db_status

    checks["github_token"] = "ok" if settings.github_token else "missing"
    checks["telegram_bot"] = "ok" if settings.telegram_bot_token else "missing"
    checks["llm_ops"] = "ok" if settings.llm_api_key_ops else "missing"

    db_ok = checks.get("db_url_set") == "ok" and checks.get("db_reachable") == "ok"
    overall = "ready" if db_ok else "not_ready"
    return ReadinessResponse(status=overall, checks=checks, trading=_trading_status(settings))


def _trading_status(settings: Settings) -> dict[str, bool]:
    """Informational trading readiness. Never drives the overall ready status."""
    try:
        today = datetime.now(ZoneInfo(settings.tz)).date()
        kr_holidays = holidays.KR(years=today.year)
        today_is_trading_day = today.weekday() < WEEKDAY_COUNT and today not in kr_holidays
    except Exception:
        logger.debug("trading-day check failed; assuming non-trading day", exc_info=True)
        today_is_trading_day = False
    return {
        "paper_mode": settings.kis_account_type != "real",
        "today_is_trading_day": today_is_trading_day,
        "kis_base_configured": bool(settings.kis_base_url),
    }


async def _check_database(db_url: str) -> str:
    """Ping the database to verify it's reachable. Returns 'ok' or error string."""
    if not db_url:
        return "missing"
    try:
        pg_url = _strip_sqlalchemy_driver(db_url)
        conn = await asyncpg.connect(pg_url, timeout=3.0)
        await conn.execute("SELECT 1")
        await conn.close()
        return "ok"
    except Exception as e:
        return f"error: {type(e).__name__}"


def _strip_sqlalchemy_driver(db_url: str) -> str:
    """Strip SQLAlchemy driver suffix (e.g. postgresql+psycopg -> postgresql).

    asyncpg and other PEP-249 drivers expect a plain postgresql:// URL.
    """
    if "://" not in db_url:
        return db_url
    scheme, rest = db_url.split("://", 1)
    if "+" in scheme:
        scheme = scheme.split("+", 1)[0]
    return f"{scheme}://{rest}"


@app.get("/metrics", include_in_schema=False)
async def metrics() -> Response:
    """Prometheus metrics endpoint for Grafana scraping."""
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)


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
