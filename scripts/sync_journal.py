"""NAS JSON → PostgreSQL 저널 동기화 (ADR-031).

대상: signals.json (일자별 신호), positions.json (포지션+MTM),
      trades.json (청산 전항목). 재실행 멱등 (unique 키 upsert).

사용법:
    python scripts/sync_journal.py --reports-dir /volume1/docker/s003/reports \\
        --db-url postgresql+asyncpg://user:pass@localhost:5432/autoresearch
    python scripts/sync_journal.py --reports-dir ./reports \\
        --db-url sqlite+aiosqlite:///./journal.db
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from datetime import date
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.database import Base
from src.database.models import MarketEvent, PaperTrade, SignalDaily

logger = logging.getLogger("sync_journal")

DEFAULT_STRATEGY = "S-003"

_TRADE_FIELDS = (
    "entry_date", "expected_entry_price", "market_open_price",
    "actual_entry_price", "quantity", "expected_exit_date", "status",
    "exit_date", "exit_price", "gross_pnl", "buy_fee", "sell_fee", "tax",
    "total_cost", "net_pnl", "current_price", "unrealized_pnl",
)
_TRADE_SLIPPAGE = (("buy_slippage_cost", "buy_slippage"), ("sell_slippage_cost", "sell_slippage"))


def to_date(value: Any) -> date | None:
    """ISO 일자 문자열을 date로 변환 (빈 값은 None)."""
    if not value:
        return None
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


def to_float(value: Any) -> float | None:
    """숫자 변환 (빈 값은 None)."""
    if value is None or value == "":
        return None
    return float(value)


def load_reports(
    reports_dir: Path,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """3종 JSON 로드 → (일자별 신호, 포지션, 청산) 튜플."""
    signals_raw: Any = json.loads((reports_dir / "signals.json").read_text(encoding="utf-8"))
    positions_raw: Any = json.loads((reports_dir / "positions.json").read_text(encoding="utf-8"))
    trades_raw: Any = json.loads((reports_dir / "trades.json").read_text(encoding="utf-8"))
    signal_days = signals_raw if isinstance(signals_raw, list) else signals_raw.get("days", [])
    if isinstance(positions_raw, dict):
        positions = positions_raw.get("positions", positions_raw)
    else:
        positions = positions_raw
    trades = trades_raw.get("trades", trades_raw) if isinstance(trades_raw, dict) else trades_raw
    return signal_days, positions, trades


async def sync_signals(session: AsyncSession, signal_days: list[dict[str, Any]]) -> tuple[int, int]:
    """신호 적재 → (신규, 스킵) 건수."""
    inserted = 0
    skipped = 0
    for day in signal_days:
        for sig in day.get("signals", []):
            strategy_id = str(sig.get("strategy_id") or DEFAULT_STRATEGY)
            symbol = str(sig.get("symbol", ""))
            signal_date = to_date(sig.get("signal_date"))
            if not symbol or signal_date is None:
                skipped += 1
                continue
            existing = await session.scalar(
                select(SignalDaily).where(
                    SignalDaily.strategy_id == strategy_id,
                    SignalDaily.symbol == symbol,
                    SignalDaily.signal_date == signal_date,
                )
            )
            if existing is not None:
                skipped += 1
                continue
            session.add(SignalDaily(
                strategy_id=strategy_id,
                symbol=symbol,
                signal_date=signal_date,
                signal=str(sig.get("signal", "")),
                signal_close=to_float(sig.get("signal_close")),
                regime=sig.get("market_regime"),
                bench_r20=to_float(sig.get("benchmark_20d_return")),
                sym_r20=to_float(sig.get("symbol_20d_return")),
                sym_r5=to_float(sig.get("symbol_5d_return")),
                execution_date=to_date(sig.get("execution_date")),
                expected_entry_price=to_float(sig.get("expected_entry_price")),
                expected_exit_date=to_date(sig.get("expected_exit_date")),
            ))
            inserted += 1
    return inserted, skipped


def _trade_key(strategy_id: str, symbol: str, signal_date: date) -> tuple[Any, ...]:
    return (
        PaperTrade.strategy_id == strategy_id,
        PaperTrade.symbol == symbol,
        PaperTrade.signal_date == signal_date,
    )


async def _upsert_trade(
    session: AsyncSession,
    record: dict[str, Any],
    strategy_id: str,
    counts: dict[str, int],
    default_status: str = "",
) -> None:
    symbol = str(record.get("symbol", ""))
    signal_date = to_date(record.get("signal_date"))
    if not symbol or signal_date is None:
        counts["skipped"] += 1
        return
    existing = await session.scalar(
        select(PaperTrade).where(*_trade_key(strategy_id, symbol, signal_date))
    )
    values: dict[str, Any] = {
        "entry_date": to_date(record.get("entry_date")),
        "expected_entry_price": to_float(record.get("expected_entry_price")),
        "market_open_price": to_float(record.get("market_open_price")),
        "actual_entry_price": to_float(record.get("actual_entry_price")),
        "quantity": int(record["quantity"]) if record.get("quantity") is not None else None,
        "expected_exit_date": to_date(record.get("expected_exit_date")),
        "status": str(record.get("status") or default_status),
        "exit_date": to_date(record.get("exit_date")),
        "exit_price": to_float(record.get("exit_price")),
        "gross_pnl": to_float(record.get("gross_pnl")),
        "buy_fee": to_float(record.get("buy_fee")),
        "sell_fee": to_float(record.get("sell_fee")),
        "tax": to_float(record.get("tax")),
        "total_cost": to_float(record.get("total_cost")),
        "net_pnl": to_float(record.get("net_pnl")),
        "current_price": to_float(record.get("current_price")),
        "unrealized_pnl": to_float(record.get("unrealized_pnl")),
    }
    for src_key, dst_key in _TRADE_SLIPPAGE:
        values[dst_key] = to_float(record.get(src_key))
    if existing is None:
        session.add(PaperTrade(
            strategy_id=strategy_id, symbol=symbol, signal_date=signal_date, **values,
        ))
        counts["inserted"] += 1
    else:
        for key, value in values.items():
            setattr(existing, key, value)
        counts["updated"] += 1


async def sync_trades(
    session: AsyncSession,
    positions: list[dict[str, Any]],
    trades: list[dict[str, Any]],
    strategy_id: str = DEFAULT_STRATEGY,
) -> dict[str, int]:
    """포지션+청산 적재 (청산이 MTM을 덮어씀) → 건수 dict."""
    counts = {"inserted": 0, "updated": 0, "skipped": 0}
    for pos in positions:
        await _upsert_trade(session, pos, strategy_id, counts)
    for trade in trades:
        # trades.json 레코드는 status 필드 없음 → 청산 확정분
        await _upsert_trade(session, trade, strategy_id, counts, default_status="CLOSED")
    return counts


async def add_market_event(
    session: AsyncSession,
    event_date: date,
    event_type: str,
    title: str,
    detail: str | None = None,
) -> bool:
    """시장 이벤트 수기 등록. 신규 True, 중복 False."""
    existing = await session.scalar(
        select(MarketEvent).where(
            MarketEvent.date == event_date, MarketEvent.title == title,
        )
    )
    if existing is not None:
        return False
    session.add(MarketEvent(
        date=event_date, event_type=event_type, title=title, detail=detail,
    ))
    return True


async def sync_reports(
    reports_dir: Path, db_url: str, strategy_id: str = DEFAULT_STRATEGY,
) -> dict[str, Any]:
    """전체 동기화 실행 → 건수 리포트."""
    signal_days, positions, trades = load_reports(reports_dir)
    engine = create_async_engine(db_url)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as session:
        sig_new, sig_skip = await sync_signals(session, signal_days)
        trade_counts = await sync_trades(session, positions, trades, strategy_id)
        await session.commit()
    await engine.dispose()
    result = {"signals_inserted": sig_new, "signals_skipped": sig_skip, **trade_counts}
    logger.info("동기화 완료: %s", result)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="NAS JSON → 저널 DB 동기화 (ADR-031)")
    parser.add_argument(
        "--reports-dir", required=True, help="signals/positions/trades.json 디렉토리",
    )
    parser.add_argument("--db-url", required=True, help="SQLAlchemy URL (postgres/sqlite)")
    parser.add_argument("--strategy", default=DEFAULT_STRATEGY)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    asyncio.run(sync_reports(Path(args.reports_dir), args.db_url, args.strategy))


if __name__ == "__main__":
    main()
