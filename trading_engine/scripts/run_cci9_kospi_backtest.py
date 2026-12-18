"""KOSPI 개별주 CCI9 A2 눌림목 전략 — 슬롯 1/5/10 비교 러너 (IS 전용).

사용:
  PYTHONPATH=trading_engine/src;. python trading_engine/scripts/run_cci9_kospi_backtest.py
OOS(2024+)는 --allow-oos 없이는 fail-closed로 차단한다.
"""

# ruff: noqa: T201, PLR0913, PLR0915, PLR0917, PLR2004, DTZ001

from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pandas as pd

# 라이브러리는 src.* 비의존이지만, 러너 스크립트는 CoreRegime v2 어댑터용 루트 src를 사용
_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from trading_engine.backtest.engine import BacktestConfig, BacktestEngine  # noqa: E402
from trading_engine.execution.execution_models import ExecutionBar  # noqa: E402
from trading_engine.execution.execution_simulator import ExecutionSimulator  # noqa: E402
from trading_engine.features.engine import FeatureEngine  # noqa: E402
from trading_engine.portfolio.portfolio_manager import PortfolioManager  # noqa: E402
from trading_engine.risk.risk_manager import RiskManager  # noqa: E402
from trading_engine.risk.risk_models import RiskConfig  # noqa: E402
from trading_engine.strategy.baseline import create_baseline  # noqa: E402
from trading_engine.strategy.cci9_pullback import create_cci9_pullback  # noqa: E402
from trading_engine.strategy.context import StrategyContext  # noqa: E402
from trading_engine.strategy.models import MarketState  # noqa: E402

IS_END = datetime(2023, 12, 31)
INITIAL_CAPITAL = Decimal("10000000")
DEFAULT_SLOTS = (1, 5, 10)


class CoreRegimeGate:
    """CoreRegimeEngine v2 스냅샷을 trading_engine RegimeGate Protocol에 맞춘 어댑터."""

    def __init__(self, snapshot: Any | None) -> None:
        self._snap = snapshot

    @property
    def allow_new_entry(self) -> bool:
        return bool(self._snap is not None and self._snap.allow_new_entry)

    @property
    def max_gross_exposure(self) -> float:
        return float(self._snap.max_gross_exposure) if self._snap is not None else 0.0

    @property
    def forced_reduce_pct(self) -> float:
        return float(self._snap.forced_reduce_pct) if self._snap is not None else 0.0


def _market_state_from_regime(snapshot: Any | None) -> MarketState:
    if snapshot is None:
        return MarketState.UNKNOWN
    state = snapshot.state.value if hasattr(snapshot.state, "value") else str(snapshot.state)
    if state == "NORMAL_TREND":
        return MarketState.TREND_UP
    if state == "NORMAL_RANGE":
        return MarketState.RANGE
    if state == "STRESS":
        return MarketState.HIGH_VOLATILITY
    if state in {"BEAR", "CRISIS"}:
        return MarketState.TREND_DOWN
    return MarketState.UNKNOWN


def _load_symbol_csv(path: Path) -> pd.DataFrame:
    df = pd.read_csv(path, parse_dates=["timestamp"])
    df["symbol"] = path.stem
    return df.sort_values("timestamp").reset_index(drop=True)


def _metrics(equity: list[float]) -> dict[str, float]:
    if len(equity) < 2 or equity[0] <= 0:
        return {"total_return_pct": 0.0, "max_drawdown_pct": 0.0, "sharpe_ratio": 0.0}
    total_return = (equity[-1] / equity[0] - 1.0) * 100.0
    peak = equity[0]
    max_dd = 0.0
    for value in equity:
        peak = max(peak, value)
        max_dd = min(max_dd, (value / peak - 1.0) * 100.0)
    rets = [equity[i] / equity[i - 1] - 1.0 for i in range(1, len(equity))]
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / len(rets)
    sharpe = mean / math.sqrt(var) * math.sqrt(252) if var > 0 else 0.0
    return {
        "total_return_pct": round(total_return, 2),
        "max_drawdown_pct": round(abs(max_dd), 2),
        "sharpe_ratio": round(sharpe, 2),
    }


def run_one(
    dfs: dict[str, pd.DataFrame],
    strategy_kind: str,
    slot_count: int,
    start: datetime,
    end: datetime,
    regime_snapshots: dict[Any, Any],
    use_regime: bool = True,
) -> dict[str, Any]:
    symbols = sorted(dfs)
    filtered: dict[str, pd.DataFrame] = {}
    features_by_symbol: dict[str, pd.DataFrame] = {}
    fe = FeatureEngine()
    for sym, df in dfs.items():
        sub = df[(df["timestamp"] >= pd.Timestamp(start)) & (df["timestamp"] <= pd.Timestamp(end))]
        if sub.empty:
            continue
        sub = sub.reset_index(drop=True)
        filtered[sym] = sub
        features_by_symbol[sym] = fe.compute(sub)
    symbols = sorted(filtered)
    if not symbols:
        raise SystemExit("no data in requested range")
    timeline = sorted({ts.to_pydatetime() for df in filtered.values() for ts in df["timestamp"]})

    portfolio = PortfolioManager(INITIAL_CAPITAL)
    execution = ExecutionSimulator()
    risk = RiskManager(
        config=RiskConfig(
            max_position_pct=Decimal("1") / Decimal(slot_count),
            max_total_invested_pct=Decimal("1"),
            min_cash_pct=Decimal("0"),
            max_positions=slot_count,
            max_order_pct=Decimal("1"),
        )
    )
    strategy = create_baseline() if strategy_kind == "baseline" else create_cci9_pullback()
    engine = BacktestEngine(
        config=BacktestConfig(
            initial_capital=INITIAL_CAPITAL,
            start_date=min(timeline),
            end_date=max(timeline),
            symbols=symbols,
            slot_count=slot_count,
        ),
        portfolio=portfolio,
        execution=execution,
        risk=risk,
    )
    row_lookup = {
        sym: {ts.to_pydatetime(): i for i, ts in enumerate(df["timestamp"])}
        for sym, df in filtered.items()
    }
    entry_bar: dict[str, int] = {}
    bar_index_by_ts = {ts: i for i, ts in enumerate(timeline)}

    def get_bar(symbol: str, ts: datetime) -> ExecutionBar:
        idx = row_lookup.get(symbol, {}).get(ts)
        if idx is None:
            return ExecutionBar(symbol=symbol, timestamp=ts, open=Decimal("0"), high=Decimal("0"),
                                low=Decimal("0"), close=Decimal("0"), volume=Decimal("0"))
        r = filtered[symbol].iloc[idx]
        return ExecutionBar(
            symbol=symbol, timestamp=ts,
            open=Decimal(str(int(r["open"]))), high=Decimal(str(int(r["high"]))),
            low=Decimal(str(int(r["low"]))), close=Decimal(str(int(r["close"]))),
            volume=Decimal(str(int(r["volume"]))),
        )

    def get_regime(ts: datetime) -> CoreRegimeGate | None:
        if not use_regime:
            return None
        key = ts.date()
        # bench_dates 기준 최신 스냅샷 매핑은 regime_snapshots에 date key로 저장되어 있다.
        snap = regime_snapshots.get(key)
        return CoreRegimeGate(snap)

    def get_signal(symbol: str, ts: datetime) -> Any:
        idx = row_lookup[symbol].get(ts)
        if idx is None or idx < 120:
            return None
        frow = features_by_symbol[symbol].iloc[idx]
        pos = portfolio.get_position(symbol)
        if pos is not None:
            entry_bar.setdefault(symbol, bar_index_by_ts.get(ts, 0))
            bars_held = bar_index_by_ts.get(ts, 0) - entry_bar[symbol]
        else:
            entry_bar.pop(symbol, None)
            bars_held = 0
        prev_cci9 = (
            float(features_by_symbol[symbol]["cci_9"].iloc[idx - 1])
            if idx >= 1 and pd.notna(features_by_symbol[symbol]["cci_9"].iloc[idx - 1])
            else None
        )
        cur = filtered[symbol].iloc[idx]
        features = {
            "rsi_14": None if pd.isna(frow["rsi_14"]) else float(frow["rsi_14"]),
            "cci_20": None if pd.isna(frow["cci_20"]) else float(frow["cci_20"]),
            "cci_9": None if pd.isna(frow["cci_9"]) else float(frow["cci_9"]),
            "cci_9_prev": prev_cci9,
            "atr_pct": None if pd.isna(frow["atr_pct"]) else float(frow["atr_pct"]),
            "close_ma20": None if pd.isna(frow["close_ma20"]) else float(frow["close_ma20"]),
            "volume_ratio_20": (
                None if pd.isna(frow["volume_ratio_20"]) else float(frow["volume_ratio_20"])
            ),
        }
        snap = None
        if use_regime:
            # get_regime과 동일한 스냅샷 조회
            snap = regime_snapshots.get(ts.date())
        ctx = StrategyContext(
            timestamp=ts,
            symbol=symbol,
            market_state=_market_state_from_regime(snap) if use_regime else MarketState.RANGE,
            position_held=pos is not None,
            bars_since_entry=bars_held,
            has_sufficient_history=True,
            features=features,
            entry_price=float(pos.average_entry_price) if pos is not None else 0.0,
            current_price=float(cur["close"]),
        )
        return strategy.on_bar(ctx)

    result = engine.run(
        timeline=timeline, get_bar=get_bar, get_signal=get_signal, get_regime=get_regime
    )
    eq = [float(e.total_equity) for e in result.equity_curve]
    metrics = _metrics(eq)
    buys = sum(1 for e in strategy.events if e.event_type == "BUY")
    sells = sum(1 for e in strategy.events if e.event_type in ("SELL", "EXIT"))
    final_prices = {p.symbol: p.current_price for p in portfolio.get_positions()}
    violations = portfolio.verify_invariants(final_prices)
    return {
        "strategy": strategy_kind,
        "slot_count": slot_count,
        "symbols": symbols,
        "final_equity": float(portfolio.get_equity(final_prices)),
        **metrics,
        "buys": buys,
        "sells": sells,
        "open_positions": portfolio.get_position_count(),
        "invariants_ok": not violations,
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="KOSPI CCI9 A2 pullback strategy slot comparison")
    parser.add_argument(
        "--data-dir", type=Path, default=_REPO_ROOT / "trading_engine" / "data" / "processed"
    )
    parser.add_argument(
        "--bench-file",
        type=Path,
        default=_REPO_ROOT / "data" / "shared_cache" / "krx_etf" / "102110.pkl",
    )
    parser.add_argument("--start", default="2020-01-01")
    parser.add_argument("--end", default="2023-12-31")
    parser.add_argument("--strategy", choices=("baseline", "cci9", "both"), default="both")
    parser.add_argument("--slots", default="1,5,10")
    parser.add_argument("--allow-oos", action="store_true")
    parser.add_argument("--out-json", type=Path, default=None)
    args = parser.parse_args(argv)
    start = datetime.fromisoformat(args.start)
    end = datetime.fromisoformat(args.end)
    if end > IS_END and not args.allow_oos:
        raise SystemExit("OOS evaluation blocked without --allow-oos (sealed until IS PASS)")

    from src.regime.core_regime import evaluate_series  # noqa: PLC0415

    bench_df = pd.read_pickle(args.bench_file)
    bench_df["timestamp"] = pd.to_datetime(bench_df.index)
    bench = bench_df.set_index("timestamp")
    snaps = evaluate_series(bench)
    regime_snapshots = {s.asof: s for s in snaps}
    csv_files = sorted(Path(args.data_dir).glob("*.csv"))
    if not csv_files:
        raise SystemExit(f"CSV 없음: {args.data_dir}")
    dfs = {p.stem: _load_symbol_csv(p) for p in csv_files}
    slots = [int(x) for x in args.slots.split(",") if x.strip()]
    kinds = ("baseline", "cci9") if args.strategy == "both" else (args.strategy,)
    rows: list[dict[str, Any]] = []
    print(f"Universe: {sorted(dfs)} | IS {args.start} ~ {args.end} | CoreRegime v2 gate applied")
    for kind in kinds:
        for slot in slots:
            r = run_one(dfs, kind, slot, start, end, regime_snapshots)
            rows.append(r)
            print(
                f"{kind:<8} slots={slot:<2} Net={r['total_return_pct']:+7.2f}% "
                f"MDD={r['max_drawdown_pct']:6.2f}% SR={r['sharpe_ratio']:5.2f} "
                f"Buys={r['buys']:>3} Sells={r['sells']:>3} Open={r['open_positions']} "
                f"Inv={'OK' if r['invariants_ok'] else 'FAIL'}"
            )
    if args.out_json is not None:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
