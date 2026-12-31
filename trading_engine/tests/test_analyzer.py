"""Performance Analyzer 테스트."""

import pytest

from trading_engine.evaluation.analyzer import PerformanceAnalyzer


def test_empty() -> None:
    r = PerformanceAnalyzer().analyze([], [])
    assert r.total_trades == 0


def test_all_wins() -> None:
    r = PerformanceAnalyzer().analyze(
        equity_curve=[100, 110, 120],
        trade_returns=[10, 10],
    )
    assert r.win_rate_pct == 100.0
    assert r.profit_factor > 1


def test_all_losses() -> None:
    r = PerformanceAnalyzer().analyze(
        equity_curve=[100, 90, 80],
        trade_returns=[-10, -10],
    )
    assert r.win_rate_pct == 0.0


def test_sharpe_positive() -> None:
    equity = [100.0 + i * 0.1 for i in range(252)]  # Steady uptrend
    r = PerformanceAnalyzer().analyze(equity, [0.1] * 251)
    assert r.sharpe_ratio > 0


def test_max_drawdown() -> None:
    equity = [100, 120, 90, 110]
    r = PerformanceAnalyzer().analyze(equity, [20, -30, 20])
    assert r.max_drawdown_pct == pytest.approx(25.0, abs=0.1)  # (90/120 - 1) * 100 = -25%


def test_sharpe_uses_sample_std_ddof1_and_guards_short_series() -> None:
    """Sharpe는 표본 표준편차(ddof=1)를 사용하고 수익률 1개 이하(len(equity)<=2)는 0.0을 반환한다."""
    import math

    # equity=[100, 102, 101] -> returns=[+0.02, -0.00980392...]
    eq = [100.0, 102.0, 101.0]
    r1 = eq[1] / eq[0] - 1.0
    r2 = eq[2] / eq[1] - 1.0
    mean = (r1 + r2) / 2.0
    sample_std = math.sqrt(((r1 - mean) ** 2 + (r2 - mean) ** 2) / 1.0)
    expected = mean / sample_std * math.sqrt(252)

    rep = PerformanceAnalyzer().analyze(eq, [0.02, -0.01])
    assert rep.sharpe_ratio == pytest.approx(expected, rel=1e-9)

    assert PerformanceAnalyzer().analyze([100.0], [0.0]).sharpe_ratio == 0.0
    assert PerformanceAnalyzer().analyze([100.0, 105.0], [0.05]).sharpe_ratio == 0.0


def test_summarize_trades_health_roundtrip_and_concentration_warn() -> None:
    """TP1 분할 레그가 있어도 roundtrip_net_pnl 기준으로 krw_profit_factor·집중도 경고를 산출한다."""
    from datetime import datetime
    from decimal import Decimal

    from trading_engine.backtest.engine import Trade
    from trading_engine.evaluation.analyzer import summarize_trades_health

    t0 = datetime(2024, 1, 2)
    trades = [
        # A 종목 TP1 분할 2레그 -> 라운드트립 합 +60,000
        Trade("a1", "AAA", t0, Decimal("1000"), Decimal("10"), t0, Decimal("1200"), "tp1", Decimal("20000"), None),
        Trade("a2", "AAA", t0, Decimal("1000"), Decimal("10"), t0, Decimal("1400"), "dual", Decimal("40000"), Decimal("60000")),
        # B 종목 전량 청산 -> 라운드트립 +40,000
        Trade("b1", "BBB", t0, Decimal("1000"), Decimal("10"), t0, Decimal("1400"), "dual", Decimal("40000"), Decimal("40000")),
        # C 종목 전량 손절 -> 라운드트립 -50,000
        Trade("c1", "CCC", t0, Decimal("1000"), Decimal("10"), t0, Decimal("500"), "atr_stop", Decimal("-50000"), Decimal("-50000")),
    ]
    h = summarize_trades_health(trades)
    assert h["roundtrip_count"] == 3
    assert h["roundtrip_win_rate_pct"] == pytest.approx(66.7, abs=0.01)
    assert h["krw_profit_factor"] == pytest.approx(2.0, rel=1e-9)  # (60000+40000)/50000
    assert h["top_symbol"] == "AAA"
    # 플러스 종목 손익 합 = 60,000 + 40,000 = 100,000 -> AAA 비중 60.0% > 25.0% 경고
    assert h["top_symbol_pnl_share_pct"] == pytest.approx(60.0, rel=1e-9)
    assert h["top_symbol_concentration_warn"] is True
