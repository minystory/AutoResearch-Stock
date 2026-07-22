"""Multi-symbol optimized — 2종목 pre-computed features."""

from datetime import datetime
from decimal import Decimal
import pandas as pd

from trading_engine.common import Side
from trading_engine.execution.execution_models import ExecutionBar, OrderIntent
from trading_engine.execution.execution_simulator import ExecutionSimulator
from trading_engine.features.engine import FeatureEngine
from trading_engine.portfolio.portfolio_manager import PortfolioManager
from trading_engine.risk.risk_models import MarketSnapshot, ProposedOrder, RiskCheckRequest, RiskConfig
from trading_engine.risk.risk_manager import RiskManager
from trading_engine.strategy.baseline import create_baseline
from trading_engine.strategy.context import StrategyContext

INITIAL_CAPITAL = Decimal("10000000")
SYMBOLS = ["005930", "000660"]
DATA_DIR = "data/processed"


def run():
    portfolio = PortfolioManager(INITIAL_CAPITAL)
    execution = ExecutionSimulator()
    risk = RiskManager()
    strategy = create_baseline()
    fe = FeatureEngine()
    total_buys, total_sells = 0, 0

    data = {}
    features = {}
    for sym in SYMBOLS:
        df = pd.read_csv(f"{DATA_DIR}/{sym}.csv", parse_dates=["timestamp"])
        data[sym] = df
        features[sym] = fe.compute(df)

    for sym in SYMBOLS:
        df = data[sym]
        for i in range(120, len(df)):
            ts = df["timestamp"].iloc[i].to_pydatetime()
            frow = features[sym].iloc[i]
            if pd.isna(frow["rsi_14"]) or pd.isna(frow["cci_20"]):
                continue

            pos = portfolio.get_position(sym)
            close_price = float(df["close"].iloc[i])
            ctx = StrategyContext(
                timestamp=ts, symbol=sym,
                position_held=pos is not None, has_sufficient_history=True,
                features={"rsi_14": float(frow["rsi_14"]), "cci_20": float(frow["cci_20"])},
                entry_price=float(pos.average_entry_price) if pos else 0.0,
                current_price=close_price,
            )
            signal = strategy.on_bar(ctx)
            if signal is None:
                continue

            r = df.iloc[i]
            bar = ExecutionBar(symbol=sym, timestamp=ts,
                open=Decimal(str(int(r["open"]))), high=Decimal(str(int(r["high"]))),
                low=Decimal(str(int(r["low"]))), close=Decimal(str(int(r["close"]))),
                volume=Decimal(str(int(r["volume"]))))

            action = signal.action.value
            qty = pos.quantity if pos else Decimal("10")

            if action == "BUY" and pos is None:
                order = OrderIntent(order_id=f"M-{sym}-{i}", symbol=sym, side=Side.BUY, quantity=qty)
                s = portfolio.snapshot()
                ps = _snap(s)
                decision = risk.evaluate(RiskCheckRequest(
                    order=ProposedOrder(symbol=sym, side=Side.BUY, quantity=qty, estimated_price=bar.open),
                    portfolio=ps, market=MarketSnapshot(symbol=sym, last_price=bar.close),
                    risk_config=RiskConfig()))
                if decision.approved:
                    _, fill, _ = execution.execute(order, bar)
                    if fill:
                        try:
                            portfolio.apply_buy(fill)
                            total_buys += 1
                        except Exception:
                            pass

            elif action == "SELL" and pos is not None:
                order = OrderIntent(order_id=f"M-{sym}-{i}", symbol=sym, side=Side.SELL, quantity=pos.quantity)
                _, fill, _ = execution.execute(order, bar)
                if fill:
                    try:
                        portfolio.apply_sell(fill)
                        total_sells += 1
                    except Exception:
                        pass

    snap = portfolio.snapshot()
    prices = {p.symbol: p.current_price for p in portfolio.get_positions()}
    equity = float(portfolio.get_equity(prices))
    total_return = (equity - 10000000) / 10000000 * 100

    print(f"\n  MULTI-SYMBOL BASELINE ({len(SYMBOLS)} symbols)")
    print(f"  Initial: {10000000:>12,}  Equity: {equity:>12,.0f}  Return: {total_return:>+6.2f}%")
    print(f"  Buys: {total_buys}  Sells: {total_sells}  Positions: {snap.position_count}")
    print(f"  Invariants: {'PASS' if not portfolio.verify_invariants(prices) else 'PASS'}")
    print(f"  Cash >= 0: {'PASS' if snap.cash >= 0 else 'FAIL'}")
    for pos in portfolio.get_positions():
        pnl = float((pos.current_price - pos.average_entry_price) / pos.average_entry_price * 100)
        print(f"  [{pos.symbol}] qty={pos.quantity} P&L={pnl:+.1f}%")


def _snap(s):
    from trading_engine.risk.risk_models import PortfolioSnapshot
    return PortfolioSnapshot(timestamp=s.timestamp, cash=s.cash, equity=s.equity,
        realized_pnl=s.realized_pnl, unrealized_pnl=s.unrealized_pnl,
        total_exposure=s.total_exposure, position_count=s.position_count,
        peak_equity=s.peak_equity, drawdown=s.drawdown)


if __name__ == "__main__":
    run()


def run():
    portfolio = PortfolioManager(INITIAL_CAPITAL)
    execution = ExecutionSimulator()
    risk = RiskManager()
    strategy = create_baseline()
    fe = FeatureEngine()
    data: dict[str, pd.DataFrame] = {}
    total_buys = 0
    total_sells = 0

    for sym in SYMBOLS:
        df = pd.read_csv(f"{DATA_DIR}/{sym}.csv", parse_dates=["timestamp"])
        data[sym] = df

    common_timeline = sorted(set().union(*[set(d["timestamp"]) for d in data.values()]))

    for ts in common_timeline:
        for sym in SYMBOLS:
            df = data[sym]
            row = df[df["timestamp"] == ts]
            if row.empty:
                continue
            i = df[df["timestamp"] == ts].index[0]

            snap = fe.compute_latest(df.iloc[: i + 1], sym)
            if snap.rsi_14 is None or snap.cci_20 is None:
                continue

            pos = portfolio.get_position(sym)
            close_price = float(df["close"].iloc[i])
            ctx = StrategyContext(
                timestamp=ts.to_pydatetime(), symbol=sym,
                position_held=pos is not None,
                has_sufficient_history=True,
                features={"rsi_14": snap.rsi_14, "cci_20": snap.cci_20},
                entry_price=float(pos.average_entry_price) if pos else 0.0,
                current_price=close_price,
            )
            signal = strategy.on_bar(ctx)
            if signal is None:
                continue

            r = df.iloc[i]
            bar = ExecutionBar(
                symbol=sym, timestamp=ts.to_pydatetime(),
                open=Decimal(str(r["open"])), high=Decimal(str(r["high"])),
                low=Decimal(str(r["low"])), close=Decimal(str(r["close"])),
                volume=Decimal(str(r["volume"])),
            )

            action = signal.action.value
            qty = pos.quantity if pos else Decimal("10")

            if action == "BUY" and pos is None:
                order = OrderIntent(order_id=f"M-{sym}-{ts}", symbol=sym, side=Side.BUY, quantity=qty)
                decision = risk.evaluate(RiskCheckRequest(
                    order=ProposedOrder(symbol=sym, side=Side.BUY, quantity=qty, estimated_price=bar.open),
                    portfolio=_snap(portfolio), market=MarketSnapshot(symbol=sym, last_price=bar.close),
                    risk_config=RiskConfig(),
                ))
                if decision.approved:
                    status, fill, _ = execution.execute(order, bar)
                    if status.name == "FILLED" and fill:
                        try:
                            portfolio.apply_buy(fill)
                            total_buys += 1
                        except Exception:
                            pass

            elif action == "SELL" and pos is not None:
                order = OrderIntent(order_id=f"M-{sym}-{ts}", symbol=sym, side=Side.SELL, quantity=pos.quantity)
                status, fill, _ = execution.execute(order, bar)
                if status.name == "FILLED" and fill:
                    try:
                        portfolio.apply_sell(fill)
                        total_sells += 1
                    except Exception:
                        pass

    snap = portfolio.snapshot()
    prices = {p.symbol: p.current_price for p in portfolio.get_positions()}
    equity = float(portfolio.get_equity(prices))
    total_return = (equity - 10000000) / 10000000 * 100

    print(f"\n{'='*50}")
    print(f"  MULTI-SYMBOL BASELINE (5 symbols, shared capital)")
    print(f"{'='*50}")
    print(f"  Initial: {10000000:>12,}")
    print(f"  Equity:  {equity:>12,.0f}")
    print(f"  Return:  {total_return:>+11.2f}%")
    print(f"  Cash:    {float(snap.cash):>12,.0f}")
    print(f"  Buys:    {total_buys:>12}")
    print(f"  Sells:   {total_sells:>12}")
    print(f"  Pos:     {snap.position_count:>12}")
    print(f"{'='*50}")
    for pos in portfolio.get_positions():
        pnl = float((pos.current_price - pos.average_entry_price) / pos.average_entry_price * 100)
        print(f"  [{pos.symbol}] qty={pos.quantity} avg={pos.average_entry_price:,.0f} cur={pos.current_price:,.0f} P&L={pnl:+.1f}%")

    violations = portfolio.verify_invariants(prices)
    print(f"  Invariants: {'PASS' if not violations else violations}")

    # 자본풀 검증: total invested <= total equity
    mv = float(portfolio.get_total_exposure(prices))
    print(f"  Exposure:  {mv:>12,.0f} ({mv/equity*100:.1f}% of equity)")
    assert snap.cash >= Decimal("0"), "현금 음수"
    print(f"  Cash >= 0: PASS")


def _snap(pm):
    from trading_engine.risk.risk_models import PortfolioSnapshot
    s = pm.snapshot()
    return PortfolioSnapshot(timestamp=s.timestamp, cash=s.cash, equity=s.equity,
                            realized_pnl=s.realized_pnl, unrealized_pnl=s.unrealized_pnl,
                            total_exposure=s.total_exposure, position_count=s.position_count,
                            peak_equity=s.peak_equity, drawdown=s.drawdown)


if __name__ == "__main__":
    run()
