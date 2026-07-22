from decimal import Decimal
from trading_engine.common import Side
from trading_engine.execution.execution_models import ExecutionBar, OrderIntent
from trading_engine.execution.execution_simulator import ExecutionSimulator
from trading_engine.portfolio.portfolio_manager import PortfolioManager
from trading_engine.risk.risk_models import MarketSnapshot, ProposedOrder, RiskCheckRequest, RiskConfig, PortfolioSnapshot as RPS
from trading_engine.risk.risk_manager import RiskManager

pm = PortfolioManager(Decimal("500000"))
ex = ExecutionSimulator()
risk = RiskManager()
bar = ExecutionBar("X", None, Decimal("50000"), Decimal("0"), Decimal("0"), Decimal("50000"), Decimal("0"))

def _snap():
    s = pm.snapshot()
    return RPS(s.timestamp, s.cash, s.equity, s.realized_pnl, s.unrealized_pnl, s.total_exposure, s.position_count, s.peak_equity, s.drawdown)

o1 = OrderIntent("o1", "005930", Side.BUY, Decimal("5"))
d1 = risk.evaluate(RiskCheckRequest(ProposedOrder("005930", Side.BUY, Decimal("5"), bar.open), _snap(), MarketSnapshot("005930", bar.close), RiskConfig()))
_, f1, _ = ex.execute(o1, bar)
if d1.approved and f1:
    pm.apply_buy(f1)

o2 = OrderIntent("o2", "000660", Side.BUY, Decimal("10"))
d2 = risk.evaluate(RiskCheckRequest(ProposedOrder("000660", Side.BUY, Decimal("10"), bar.open), _snap(), MarketSnapshot("000660", bar.close), RiskConfig()))

print(f"Buy1: {d1.decision.value} cash={pm.get_cash()}")
print(f"Buy2: {d2.decision.value} cash={pm.get_cash()}")
assert d1.decision.value == "APPROVE"
assert d2.decision.value in ("REDUCE", "REJECT"), f"Shared capital check FAILED: {d2.decision.value}"
print("Multi-symbol shared capital: PASS")
