"""EXP-001: Stop Loss -2% → -4%. Baseline과 동일 조건 비교."""

from datetime import datetime
from decimal import Decimal
import pandas as pd

from trading_engine.common import Side
from trading_engine.execution.execution_models import ExecutionBar, OrderIntent
from trading_engine.execution.execution_simulator import ExecutionSimulator
from trading_engine.features.engine import FeatureEngine
from trading_engine.portfolio.portfolio_manager import PortfolioManager
from trading_engine.strategy.baseline import RsiCciCandidate, RsiCciExit, ApproveCandidates
from trading_engine.strategy.engine import StrategyEngine
from trading_engine.strategy.context import StrategyContext

INIT = Decimal("10000000")
CSV = "data/processed/005930.csv"


def run_strategy(stop_pct: float) -> tuple[float, int, int]:
    portfolio = PortfolioManager(INIT)
    execution = ExecutionSimulator()
    strategy = StrategyEngine(
        candidate_detector=RsiCciCandidate(),
        entry_policy=ApproveCandidates(),
        exit_policy=RsiCciExit(stop_loss_pct=stop_pct),
    )
    fe = FeatureEngine()
    df = pd.read_csv(CSV, parse_dates=["timestamp"])
    features = fe.compute(df)
    buys, sells = 0, 0

    for i in range(120, len(df)):
        frow = features.iloc[i]
        if pd.isna(frow["rsi_14"]) or pd.isna(frow["cci_20"]):
            continue
        ts = df["timestamp"].iloc[i].to_pydatetime()
        pos = portfolio.get_position("005930")
        close = float(df["close"].iloc[i])
        ctx = StrategyContext(timestamp=ts, symbol="005930",
            position_held=pos is not None, has_sufficient_history=True,
            features={"rsi_14": float(frow["rsi_14"]), "cci_20": float(frow["cci_20"])},
            entry_price=float(pos.average_entry_price) if pos else 0.0,
            current_price=close)
        signal = strategy.on_bar(ctx)
        if signal is None:
            continue
        r = df.iloc[i]
        bar = ExecutionBar(symbol="005930", timestamp=ts,
            open=Decimal(str(int(r["open"]))), high=Decimal(str(int(r["high"]))),
            low=Decimal(str(int(r["low"]))), close=Decimal(str(int(r["close"]))),
            volume=Decimal(str(int(r["volume"]))))
        action = signal.action.value
        qty = pos.quantity if pos else Decimal("10")
        if action == "BUY" and pos is None:
            order = OrderIntent(order_id=f"E-{i}", symbol="005930", side=Side.BUY, quantity=qty)
            _, fill, _ = execution.execute(order, bar)
            if fill:
                try:
                    portfolio.apply_buy(fill)
                    buys += 1
                except Exception:
                    pass
        elif action == "SELL" and pos is not None:
            order = OrderIntent(order_id=f"E-{i}", symbol="005930", side=Side.SELL, quantity=pos.quantity)
            _, fill, _ = execution.execute(order, bar)
            if fill:
                try:
                    portfolio.apply_sell(fill)
                    sells += 1
                except Exception:
                    pass

    prices = {p.symbol: p.current_price for p in portfolio.get_positions()}
    equity = float(portfolio.get_equity(prices))
    ret = (equity - 10000000) / 10000000 * 100
    return ret, buys, sells


base_ret, base_b, base_s = run_strategy(-0.02)
exp_ret, exp_b, exp_s = run_strategy(-0.04)

print(f"\n  EXP-001: Stop Loss Change")
print(f"  Baseline  (-2%):  Ret={base_ret:+.2f}%  Buys={base_b}  Sells={base_s}")
print(f"  Variant   (-4%):  Ret={exp_ret:+.2f}%  Buys={exp_b}  Sells={exp_s}")
print(f"  Delta:            {exp_ret-base_ret:+.2f}%")
print(f"  PASS: {'OOS 개선 확인 필요' if exp_ret > base_ret else 'Baseline 우수 — 폐기 대상'}")
