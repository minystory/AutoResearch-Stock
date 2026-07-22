"""BASELINE v1 진단 스크립트.

BASELINE_DIAGNOSTICS.md §13 근거.
51개 거래 전수 분석 → MFE/MAE/Cost/Exit/Entry/Holding/LossType.
전략을 변경하지 않는다 (§16).
"""

from __future__ import annotations

import json
import os
from datetime import date, datetime
from decimal import Decimal

import pandas as pd

from trading_engine.backtest.engine import BacktestConfig, BacktestEngine
from trading_engine.common import Side
from trading_engine.evaluation.diagnostics import (
    TradeDiagnostic,
    classify_loss,
    compute_mfe_mae,
)
from trading_engine.execution.execution_models import ExecutionBar, OrderIntent
from trading_engine.execution.execution_simulator import ExecutionSimulator
from trading_engine.features.engine import FeatureEngine
from trading_engine.portfolio.portfolio_manager import PortfolioManager
from trading_engine.strategy.baseline import create_baseline
from trading_engine.strategy.context import StrategyContext

INITIAL_CAPITAL = Decimal("10000000")
CSV_PATH = "data/processed/005930.csv"
OUT_DIR = "reports/baseline"


def run() -> None:
    os.makedirs(OUT_DIR, exist_ok=True)
    df = pd.read_csv(CSV_PATH, parse_dates=["timestamp"])
    timeline = [t.to_pydatetime() for t in df["timestamp"]]

    portfolio = PortfolioManager(INITIAL_CAPITAL)
    execution = ExecutionSimulator()
    fe = FeatureEngine()
    strategy = create_baseline()
    diagnostics: list[TradeDiagnostic] = []

    for ts in timeline:
        i = df[df["timestamp"] == pd.Timestamp(ts)].index[0]
        snap = fe.compute_latest(df.iloc[: i + 1], "005930")
        if snap.rsi_14 is None or snap.cci_20 is None:
            continue

        pos = portfolio.get_position("005930")
        close_price = float(df["close"].iloc[i])

        ctx = StrategyContext(
            timestamp=ts, symbol="005930",
            position_held=pos is not None,
            has_sufficient_history=True,
            features={"rsi_14": snap.rsi_14, "cci_20": snap.cci_20},
            entry_price=float(pos.average_entry_price) if pos else 0.0,
            current_price=close_price,
        )
        signal = strategy.on_bar(ctx)

        if signal is None:
            continue

        row = df.iloc[i]
        bar = ExecutionBar(
            symbol="005930", timestamp=ts,
            open=Decimal(str(row["open"])), high=Decimal(str(row["high"])),
            low=Decimal(str(row["low"])), close=Decimal(str(row["close"])),
            volume=Decimal(str(row["volume"])),
        )

        action = signal.action.value
        if action == "BUY" and pos is None:
            order = OrderIntent(order_id=f"D-{ts.isoformat()}", symbol="005930",
                               side=Side.BUY, quantity=Decimal("10"))
            status, fill, _ = execution.execute(order, bar)
            if fill:
                portfolio.apply_buy(fill)
                diagnostics.append(TradeDiagnostic(
                    trade_id=f"T-{len(diagnostics):03d}",
                    symbol="005930",
                    entry_date=ts.date(),
                    exit_date=date.today(),
                    entry_price=float(fill.price),
                    exit_price=0.0,
                    quantity=10,
                    holding_days=0,
                    entry_reason=signal.reason,
                    entry_rsi=snap.rsi_14,
                    entry_cci=snap.cci_20,
                ))

        elif action == "SELL" and pos is not None:
            order = OrderIntent(order_id=f"D-{ts.isoformat()}", symbol="005930",
                               side=Side.SELL, quantity=pos.quantity)
            status, fill, _ = execution.execute(order, bar)
            if fill:
                portfolio.apply_sell(fill)
                if diagnostics and diagnostics[-1].exit_price == 0.0:
                    diag = diagnostics[-1]
                    exit_price = float(fill.price)
                    cost_basis = diag.entry_price * diag.quantity
                    proceeds = float(fill.gross_value)
                    fee = float(fill.fee)
                    tax = float(fill.tax)
                    realized = proceeds - cost_basis - fee - tax
                    gross = (exit_price - diag.entry_price) * diag.quantity

                    diag.exit_date = ts.date()
                    diag.exit_price = exit_price
                    diag.exit_reason = signal.reason
                    diag.holding_days = (diag.exit_date - diag.entry_date).days
                    diag.gross_pnl = gross
                    diag.total_cost = fee + tax
                    diag.net_pnl = realized
                    diag.gross_return_pct = gross / (diag.entry_price * diag.quantity) * 100
                    diag.net_return_pct = realized / (diag.entry_price * diag.quantity) * 100

                    # MFE/MAE 계산
                    entry_idx = df[df["timestamp"] >= pd.Timestamp(diag.entry_date)].index
                    exit_idx = df[df["timestamp"] <= pd.Timestamp(diag.exit_date)].index
                    if len(entry_idx) > 0 and len(exit_idx) > 0:
                        period_df = df.loc[entry_idx[0]:exit_idx[-1]]
                        prices = period_df["high"].tolist()
                        lows = period_df["low"].tolist()
                        mfe, mae, mfe_w, mae_w = compute_mfe_mae(prices, diag.entry_price)
                        mae_f, _, _, mae_w = compute_mfe_mae(lows, diag.entry_price)
                        diag.mfe_total = mfe
                        diag.mae_total = mae_f
                        diag.mfe_1d = mfe_w.get("1d")
                        diag.mfe_3d = mfe_w.get("3d")
                        diag.mfe_5d = mfe_w.get("5d")
                        diag.mfe_10d = mfe_w.get("10d")
                        diag.mae_1d = mae_w.get("1d")
                        diag.mae_3d = mae_w.get("3d")
                        diag.mae_5d = mae_w.get("5d")
                        diag.mae_10d = mae_w.get("10d")
                        if diag.mfe_total > 0:
                            diag.mfe_capture_pct = (diag.net_return_pct / diag.mfe_total) * 100

                    diag.loss_type = classify_loss(diag)

    # ─── 집계 ───
    trades = [d for d in diagnostics if d.exit_price > 0]
    n = len(trades)
    wins = [t for t in trades if t.is_winner]
    gross_total = sum(t.gross_pnl for t in trades)
    cost_total = sum(t.total_cost for t in trades)
    net_total = sum(t.net_pnl for t in trades)
    mfe_mean = sum(t.mfe_total for t in trades) / n if n else 0
    mae_mean = sum(t.mae_total for t in trades) / n if n else 0
    cap_mean = sum(t.mfe_capture_pct for t in trades if t.mfe_capture_pct) / max(1, len([t for t in trades if t.mfe_capture_pct]))

    print(f"\n{'='*50}")
    print(f"  BASELINE v1 DIAGNOSTICS")
    print(f"{'='*50}")
    print(f"  Trades analyzed:     {n}")
    print(f"  Winners:             {len(wins)} ({len(wins)/n*100:.1f}%)" if n else "  N/A")
    print(f"  Gross P&L:           {gross_total:>+12,.0f}")
    print(f"  Total Cost:          {cost_total:>12,.0f}")
    print(f"  Net P&L:             {net_total:>12,.0f}")
    print(f"  Avg MFE:             {mfe_mean:>+11.2f}%")
    print(f"  Avg MAE:             {mae_mean:>+11.2f}%")
    print(f"  Avg MFE Capture:     {cap_mean:>11.1f}%")
    print(f"{'='*50}")

    # Case 판정 (§7.3)
    print(f"\n  [Case Analysis]")
    if gross_total > 0 and net_total < 0:
        print(f"  CASE A: Strategy Edge exists but costs consume it")
    elif gross_total < 0:
        print(f"  CASE B: No strategy edge - review entry logic")
    else:
        print(f"  CASE C: Mixed - further analysis needed")

    reason_groups: dict[str, list[TradeDiagnostic]] = {}
    for t in trades:
        r = t.exit_reason or "UNKNOWN"
        r_type = r.split(":")[0].strip() if ":" in r else r
        reason_groups.setdefault(r_type, []).append(t)
    print(f"\n  [Exit Reason Analysis]")
    for r_type, group in sorted(reason_groups.items(), key=lambda x: -len(x[1])):
        avg_ret = sum(t.net_return_pct for t in group) / len(group)
        avg_mfe = sum(t.mfe_total for t in group) / len(group)
        wr = len([t for t in group if t.is_winner]) / len(group) * 100
        print(f"  {r_type:<25s} N={len(group):>3}  WR={wr:>5.1f}%  AvgRet={avg_ret:>+6.2f}%  AvgMFE={avg_mfe:>+6.2f}%")

    # RSI 구간 분석 (§9.2)
    rsi_bins = [(0, 25, "RSI<25"), (25, 30, "25-30"), (30, 35, "30-35")]
    print(f"\n  [RSI Entry Bins]")
    for lo, hi, label in rsi_bins:
        group = [t for t in trades if t.entry_rsi and lo <= t.entry_rsi < hi]
        if group:
            wr = len([t for t in group if t.is_winner]) / len(group) * 100
            avg_ret = sum(t.net_return_pct for t in group) / len(group)
            print(f"  {label:<10s} N={len(group):>3}  WR={wr:>5.1f}%  AvgRet={avg_ret:>+6.2f}%")

    # Loss Type (§12)
    loss_types: dict[str, int] = {}
    for t in trades:
        loss_types[t.loss_type] = loss_types.get(t.loss_type, 0) + 1
    print(f"\n  [Loss Type Classification]")
    for lt, cnt in sorted(loss_types.items(), key=lambda x: -x[1]):
        print(f"  {lt:<20s} {cnt:>3}")

    # ─── CSV 저장 ───
    rows = []
    for t in trades:
        rows.append({
            "trade_id": t.trade_id, "entry_date": str(t.entry_date), "exit_date": str(t.exit_date),
            "entry_price": t.entry_price, "exit_price": t.exit_price,
            "quantity": t.quantity, "holding_days": t.holding_days,
            "entry_rsi": t.entry_rsi, "entry_cci": t.entry_cci,
            "gross_pnl": t.gross_pnl, "net_pnl": t.net_pnl, "total_cost": t.total_cost,
            "gross_return_pct": t.gross_return_pct, "net_return_pct": t.net_return_pct,
            "mfe_total": t.mfe_total, "mae_total": t.mae_total,
            "mfe_capture_pct": t.mfe_capture_pct,
            "exit_reason": t.exit_reason, "loss_type": t.loss_type,
        })
    pd.DataFrame(rows).to_csv(f"{OUT_DIR}/trade_diagnostics.csv", index=False)

    summary = {
        "trades": n, "winners": len(wins), "win_rate_pct": len(wins)/n*100 if n else 0,
        "gross_pnl": gross_total, "net_pnl": net_total, "total_cost": cost_total,
        "avg_mfe": mfe_mean, "avg_mae": mae_mean, "avg_mfe_capture": cap_mean,
    }
    with open(f"{OUT_DIR}/baseline_summary.json", "w") as f:
        json.dump(summary, f, indent=2)

    print(f"\n  Reports saved to {OUT_DIR}/")
    print(f"  {'='*50}")


if __name__ == "__main__":
    run()
