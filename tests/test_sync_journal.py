"""저널 동기화 테스트 (ADR-031). SQLite 실DB 대상 멱등·갱신 검증."""

from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from sync_journal import (
    add_market_event,
    sync_reports,
)

from src.database import Base
from src.database.models import MarketEvent, PaperTrade, SignalDaily

SYMBOL = "005930"
EXPECTED_SIGNALS = 2
EXPECTED_TRADES = 1
MOVED_PRICE = 270000.0
MOVED_UPNL = 208755.0
DAY1 = {
    "date": "2026-08-24",
    "signals": [
        {
            "strategy_id": "S-003", "symbol": SYMBOL, "signal_date": "2026-08-24",
            "signal_close": 257000.0, "market_regime": "NEUTRAL",
            "benchmark_20d_return": -1.84, "symbol_20d_return": 3.01,
            "symbol_5d_return": -6.38, "signal": "ENTRY",
            "execution_date": "2026-08-25", "expected_entry_price": 257000.0,
            "expected_exit_date": "2026-09-22",
        },
        {
            "strategy_id": "S-003", "symbol": "005380", "signal_date": "2026-08-24",
            "signal_close": 414000.0, "market_regime": "NEUTRAL",
            "benchmark_20d_return": -1.84, "symbol_20d_return": 1.0,
            "symbol_5d_return": -2.0, "signal": "HOLD",
            "execution_date": None, "expected_entry_price": None,
            "expected_exit_date": None,
        },
    ],
    "entries": 1,
}
POSITION_OPEN = {
    "symbol": SYMBOL, "signal_date": "2026-08-24", "entry_date": "2026-08-25",
    "expected_entry_price": 257000.0, "market_open_price": 249000.0,
    "actual_entry_price": 249124.5, "quantity": 10,
    "expected_exit_date": "2026-09-22", "status": "OPEN",
    "exit_date": None, "exit_price": None, "gross_pnl": None,
    "buy_slippage_cost": 1245.0, "sell_slippage_cost": None,
    "buy_fee": 373.69, "sell_fee": None, "tax": None, "total_cost": None,
    "net_pnl": None, "current_price": 269500.0, "unrealized_pnl": 203755.0,
}
TRADE_CLOSED = {
    **POSITION_OPEN,
    "status": "CLOSED", "exit_date": "2026-09-22", "exit_price": 276361.75,
    "gross_pnl": 272372.5, "sell_slippage_cost": 1382.5,
    "sell_fee": 414.54, "tax": 4974.51, "total_cost": 5762.74,
    "net_pnl": 266609.76, "current_price": 276500.0, "unrealized_pnl": 266609.76,
}


def _write_reports(tmp_path: Path, position: dict) -> Path:
    reports = tmp_path / "reports"
    reports.mkdir()
    (reports / "signals.json").write_text(json.dumps([DAY1]), encoding="utf-8")
    (reports / "positions.json").write_text(json.dumps({"positions": [position]}), encoding="utf-8")
    (reports / "trades.json").write_text(json.dumps({"trades": []}), encoding="utf-8")
    return reports


def _session_factory(db_url: str) -> async_sessionmaker[AsyncSession]:
    engine = create_async_engine(db_url)
    return async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


async def _count(session: AsyncSession, model: type) -> int:
    result = await session.scalar(select(func.count()).select_from(model))
    return int(result or 0)


async def test_sync_inserts_and_rerun_is_idempotent(tmp_path: Path) -> None:
    """최초 적재 후 재실행 시 중복 0건."""
    reports = _write_reports(tmp_path, POSITION_OPEN)
    db_url = f"sqlite+aiosqlite:///{tmp_path}/journal.db"

    first = await sync_reports(reports, db_url)
    assert first["signals_inserted"] == EXPECTED_SIGNALS
    assert first["inserted"] == EXPECTED_TRADES

    second = await sync_reports(reports, db_url)
    assert second["signals_inserted"] == 0
    assert second["inserted"] == 0

    factory = _session_factory(db_url)
    async with factory() as session:
        assert await _count(session, SignalDaily) == EXPECTED_SIGNALS
        assert await _count(session, PaperTrade) == EXPECTED_TRADES


async def test_mtm_update_on_resync(tmp_path: Path) -> None:
    """MTM 변경 재동기화 시 update 반영 (행 증가 없음)."""
    reports = _write_reports(tmp_path, POSITION_OPEN)
    db_url = f"sqlite+aiosqlite:///{tmp_path}/journal.db"
    await sync_reports(reports, db_url)

    moved = {**POSITION_OPEN, "current_price": MOVED_PRICE, "unrealized_pnl": MOVED_UPNL}
    (reports / "positions.json").write_text(json.dumps({"positions": [moved]}), encoding="utf-8")
    result = await sync_reports(reports, db_url)
    assert result["updated"] == 1
    assert result["inserted"] == 0

    factory = _session_factory(db_url)
    async with factory() as session:
        row = await session.scalar(select(PaperTrade).where(PaperTrade.symbol == SYMBOL))
        assert row is not None
        assert row.current_price == MOVED_PRICE
        assert row.unrealized_pnl == MOVED_UPNL


async def test_closed_trade_overwrites_position(tmp_path: Path) -> None:
    """청산이 같은 키 포지션을 덮어씀 (PENDING→OPEN→CLOSED 수명주기)."""
    reports = _write_reports(tmp_path, POSITION_OPEN)
    db_url = f"sqlite+aiosqlite:///{tmp_path}/journal.db"
    await sync_reports(reports, db_url)

    (reports / "positions.json").write_text(json.dumps({"positions": []}), encoding="utf-8")
    # 실제 trades.json은 status 필드 없음 → CLOSED 기본값 검증
    trade_no_status = {
        k: v for k, v in TRADE_CLOSED.items() if k != "status"
    }
    (reports / "trades.json").write_text(
        json.dumps({"trades": [trade_no_status]}), encoding="utf-8",
    )
    await sync_reports(reports, db_url)

    factory = _session_factory(db_url)
    async with factory() as session:
        assert await _count(session, PaperTrade) == 1
        row = await session.scalar(select(PaperTrade).where(PaperTrade.symbol == SYMBOL))
        assert row is not None
        assert row.status == "CLOSED"
        assert row.net_pnl == pytest.approx(266609.76)


async def test_market_event_dedupe(tmp_path: Path) -> None:
    """이벤트 중복 등록 방지."""
    db_url = f"sqlite+aiosqlite:///{tmp_path}/journal.db"
    engine = create_async_engine(db_url)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    holiday = (date(2026, 9, 24), "holiday", "추석 연휴 휴장")
    async with factory() as session:
        assert await add_market_event(session, *holiday) is True
        assert await add_market_event(session, *holiday) is False
        await session.commit()
        assert await _count(session, MarketEvent) == 1
    await engine.dispose()
