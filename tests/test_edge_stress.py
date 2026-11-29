"""4중 엣지 스트레스 게이트 테스트."""
from __future__ import annotations

import numpy as np
import pandas as pd

from src.backtest.engine import CostModel
from src.backtest.summary import (
    BacktestOutput,
    TradeRecord,
    build_equity_curve,
    compute_summary,
)
from src.research.attribution import decompose_returns
from src.research.edge_stress import (
    ALPHA_T_STAT_MIN,
    EdgeStressReport,
    _run_placebo_multi,
    evaluate_edge_stress,
    run_placebo_baseline,
)
from src.rule_engine.exit import ExitReason

N_DAYS = 120
ENTRY_PROB = 0.2
HOLD_DAYS = 3
SEED_A = 7
REGIME_TRANSITION_TRADE_COUNT = 2
REGIME_SELL_EXIT_PRICE_FLOOR = 150
REGIME_TRANSITION_MIN_NET = 0.5
HALT_DAY_INDEX = 4
HALT_MIN_NET = -10.0


def _prices(n: int = N_DAYS, start: str = "2024-01-01") -> dict[str, pd.DataFrame]:
    idx = pd.bdate_range(start, periods=n)
    close = [100.0 + 0.1 * i for i in range(n)]
    return {
        "A": pd.DataFrame(
            {
                "open": close,
                "high": [c * 1.005 for c in close],
                "low": [c * 0.995 for c in close],
                "close": close,
                "volume": [1_000_000] * n,
            },
            index=idx,
        )
    }


def _universe(prices: dict[str, pd.DataFrame]) -> dict:
    days = sorted({ts.date() for df in prices.values() for ts in df.index})
    return {day: sorted(prices) for day in days}


def test_placebo_baseline_is_deterministic_and_matches_hold_window() -> None:
    prices = _prices()
    universe = _universe(prices)
    first = run_placebo_baseline(
        prices, universe, entry_prob=ENTRY_PROB, hold_days=HOLD_DAYS
    )
    second = run_placebo_baseline(
        prices, universe, entry_prob=ENTRY_PROB, hold_days=HOLD_DAYS
    )
    assert first == second
    assert set(first) == {"median_sharpe", "median_net_return_pct"}

    falling_idx = pd.bdate_range("2024-01-01", periods=N_DAYS)
    falling = [100.0 * (0.99**i) for i in range(N_DAYS)]
    down_prices = {
        "A": pd.DataFrame(
            {
                "open": falling,
                "high": falling,
                "low": falling,
                "close": falling,
                "volume": [1_000_000] * N_DAYS,
            },
            index=falling_idx,
        )
    }
    down = run_placebo_baseline(
        down_prices,
        _universe(down_prices),
        entry_prob=1.0,
        hold_days=HOLD_DAYS,
    )
    assert down["median_net_return_pct"] < 0.0


def test_placebo_max_positions_one_preserves_legacy_result() -> None:
    prices = _prices()
    universe = _universe(prices)
    legacy = run_placebo_baseline(
        prices, universe, entry_prob=ENTRY_PROB, hold_days=HOLD_DAYS
    )
    explicit = run_placebo_baseline(
        prices,
        universe,
        entry_prob=ENTRY_PROB,
        hold_days=HOLD_DAYS,
        max_positions=1,
        capital=10_000_000,
    )
    assert explicit == legacy


def test_placebo_multi_positions_is_deterministic_and_uses_capital() -> None:
    idx = pd.bdate_range("2024-01-01", periods=N_DAYS)
    closes = [100.0 * (1.01**i) for i in range(N_DAYS)]
    prices = {
        code: pd.DataFrame(
            {
                "open": closes,
                "high": [c * 1.005 for c in closes],
                "low": [c * 0.995 for c in closes],
                "close": closes,
                "volume": [1_000_000] * N_DAYS,
            },
            index=idx,
        )
        for code in ("A", "B", "C")
    }
    universe = _universe(prices)
    first = run_placebo_baseline(
        prices,
        universe,
        entry_prob=1.0,
        hold_days=HOLD_DAYS,
        max_positions=3,
        capital=5_000_000,
    )
    second = run_placebo_baseline(
        prices,
        universe,
        entry_prob=1.0,
        hold_days=HOLD_DAYS,
        max_positions=3,
        capital=5_000_000,
    )
    assert first == second
    assert first["median_net_return_pct"] > 0.0


def _four_day_frame(opens: list[float], closes: list[float]) -> pd.DataFrame:
    idx = pd.bdate_range("2024-01-01", periods=4)
    return pd.DataFrame(
        {
            "open": opens,
            "high": [max(o, c) for o, c in zip(opens, closes, strict=True)],
            "low": [min(o, c) for o, c in zip(opens, closes, strict=True)],
            "close": closes,
            "volume": [1_000_000] * 4,
        },
        index=idx,
    )


def test_placebo_regime_exposure_zero_blocks_entries_single_and_multi() -> None:
    prices = _prices()
    universe = _universe(prices)
    exposure = dict.fromkeys(universe, 0.0)
    single = run_placebo_baseline(
        prices,
        universe,
        entry_prob=1.0,
        hold_days=HOLD_DAYS,
        seeds=(SEED_A,),
        regime_exposure=exposure,
    )
    multi = run_placebo_baseline(
        prices,
        universe,
        entry_prob=1.0,
        hold_days=HOLD_DAYS,
        seeds=(SEED_A,),
        max_positions=3,
        regime_exposure=exposure,
    )
    assert single["median_net_return_pct"] == 0.0
    assert multi["median_net_return_pct"] == 0.0


def test_placebo_regime_transition_buys_next_open_and_sells_following_open() -> None:
    """D일 종가 레짐 0은 D+1 시가 청산: D일 시가 매수는 D일 종가 레짐에 취소되지 않는다."""
    idx = pd.bdate_range("2024-01-01", periods=6)
    days = [ts.date() for ts in idx]
    opens = [100.0, 100.0, 200.0, 100.0, 100.0, 100.0]
    closes = [100.0] * 6
    frames = {
        code: pd.DataFrame(
            {
                "open": opens,
                "high": [max(o, c) for o, c in zip(opens, closes, strict=True)],
                "low": [min(o, c) for o, c in zip(opens, closes, strict=True)],
                "close": closes,
                "volume": [1_000_000] * 6,
            },
            index=idx,
        )
        for code in ("A", "B")
    }
    universe = _universe(frames)
    # Day0 노출 1.0 → Day1 시가 매수 실행, Day1 종가 0.0 → Day2 시가 청산.
    exposure = {
        days[0]: 1.0,
        days[1]: 0.0,
        days[2]: 0.0,
        days[3]: 1.0,
        days[4]: 1.0,
        days[5]: 1.0,
    }
    cost = CostModel()
    multi_trades, _, _ = _run_placebo_multi(
        frames,
        universe,
        entry_prob=1.0,
        hold_days=5,
        max_positions=2,
        cost=cost,
        year_tax_table=True,
        seed=SEED_A,
        capital=10_000_000,
        regime_exposure=exposure,
    )
    assert len(multi_trades) == REGIME_TRANSITION_TRADE_COUNT
    assert all(trade.entry_date == days[1] for trade in multi_trades)
    assert all(trade.exit_date == days[2] for trade in multi_trades)
    assert all(trade.exit_price > REGIME_SELL_EXIT_PRICE_FLOOR for trade in multi_trades)

    single = run_placebo_baseline(
        {"A": frames["A"]},
        _universe({"A": frames["A"]}),
        entry_prob=1.0,
        hold_days=5,
        seeds=(SEED_A,),
        max_positions=1,
        regime_exposure=exposure,
    )
    # Day2 시가(200) 청산 수익이 없으면 이 임계를 넘길 수 없다(구 코드는 매수 취소 → 0 근처).
    assert single["median_net_return_pct"] > REGIME_TRANSITION_MIN_NET


def test_placebo_single_expiry_halt_keeps_holding_until_bar_resumes() -> None:
    """만기일 봉이 정지(close=0)면 보유를 유지해 재개 봉에 청산한다(자본 -100% 증발 금지)."""
    idx = pd.bdate_range("2024-01-01", periods=8)
    closes = [100.0] * 8
    closes[HALT_DAY_INDEX] = 0.0
    prices = {
        "A": pd.DataFrame(
            {
                "open": [100.0] * 8,
                "high": [100.0] * 8,
                "low": [0.0 if i == HALT_DAY_INDEX else 99.0 for i in range(8)],
                "close": closes,
                "volume": [1_000_000] * 8,
            },
            index=idx,
        )
    }
    universe = _universe(prices)
    summary = run_placebo_baseline(
        prices,
        universe,
        entry_prob=1.0,
        hold_days=HOLD_DAYS,
        seeds=(SEED_A,),
        max_positions=1,
    )
    # 정지 만기일에 청산 실패해도 보유를 유지해 -100% 증발 없이 재개 봉에 청산된다.
    # (정상 왕복 비용 약 -1.0%, 구 버그는 자본 대부분 소실로 약 -100%)
    assert HALT_MIN_NET < summary["median_net_return_pct"] < 0.0


def test_placebo_limit_up_mode_open_allows_close_limit_but_blocks_open_limit() -> None:
    close_limit = _four_day_frame([100.0, 100.0, 110.0, 110.0], [100.0, 130.0, 110.0, 110.0])
    open_limit = _four_day_frame([100.0, 130.0, 110.0, 110.0], [100.0, 120.0, 110.0, 110.0])
    cost = CostModel()
    universe = {
        stamp.date(): ["A"] for stamp in close_limit.index
    }
    close_mode = _run_placebo_multi(
        {"A": close_limit},
        universe,
        entry_prob=1.0,
        hold_days=1,
        max_positions=1,
        cost=cost,
        year_tax_table=True,
        seed=SEED_A,
        capital=10_000_000,
        limit_up_mode="close",
    )
    open_mode = _run_placebo_multi(
        {"A": close_limit},
        universe,
        entry_prob=1.0,
        hold_days=1,
        max_positions=1,
        cost=cost,
        year_tax_table=True,
        seed=SEED_A,
        capital=10_000_000,
        limit_up_mode="open",
    )
    assert all(
        trade.entry_date != close_limit.index[1].date()
        for trade in close_mode[0]
    )
    assert any(
        trade.entry_date == close_limit.index[1].date()
        for trade in open_mode[0]
    )

    open_limit_universe = {
        stamp.date(): ["A"] for stamp in open_limit.index
    }
    open_limit_close = _run_placebo_multi(
        {"A": open_limit},
        open_limit_universe,
        entry_prob=1.0,
        hold_days=1,
        max_positions=1,
        cost=cost,
        year_tax_table=True,
        seed=SEED_A,
        capital=10_000_000,
        limit_up_mode="close",
    )
    open_limit_open = _run_placebo_multi(
        {"A": open_limit},
        open_limit_universe,
        entry_prob=1.0,
        hold_days=1,
        max_positions=1,
        cost=cost,
        year_tax_table=True,
        seed=SEED_A,
        capital=10_000_000,
        limit_up_mode="open",
    )
    assert open_limit_close[0]
    assert open_limit_close[0][0].entry_date == open_limit.index[1].date()
    assert all(
        trade.entry_date != open_limit.index[1].date()
        for trade in open_limit_open[0]
    )


def _made_output(
    equity: list[float], idx: pd.DatetimeIndex, profit: float, n_trades: int
) -> BacktestOutput:
    trades = [
        TradeRecord(
            code="A",
            entry_date=idx[0].date(),
            exit_date=idx[-1].date(),
            entry_price=100,
            exit_price=100 + int(profit / max(n_trades, 1)),
            exit_reason=ExitReason.TIME_STOP,
            return_pct=1.0 if profit > 0 else -1.0,
            profit_krw=int(profit / max(n_trades, 1)),
        )
        for _ in range(n_trades)
    ]
    summary = compute_summary(equity, trades, [d.date() for d in idx], 10_000_000, total_fees=0)
    return BacktestOutput(
        summary=summary,
        equity_curve=build_equity_curve([d.date() for d in idx], equity),
        trades=trades,
        invested=tuple([0.0] * len(idx)),
    )


def _correlated_pair(n: int = N_DAYS) -> tuple[pd.DataFrame, pd.DataFrame]:
    rng = np.random.default_rng(SEED_A)
    idx = pd.bdate_range("2024-01-01", periods=n)
    market_rets = rng.normal(0.0005, 0.01, n)
    market_close = 100.0 * np.cumprod(1.0 + market_rets)
    strat_rets = 0.5 * market_rets + 0.001 + rng.normal(0.0, 0.0015, n)
    strat_equity = 10_000_000.0 * np.cumprod(1.0 + strat_rets)
    market_df = pd.DataFrame({"close": market_close}, index=idx)
    equity_df = pd.DataFrame({"equity": strat_equity}, index=idx)
    return equity_df, market_df


def test_evaluate_edge_stress_requires_all_four_gates() -> None:
    equity_df, market_df = _correlated_pair()
    idx = equity_df.index
    base = _made_output(list(equity_df["equity"]), idx, profit=500_000.0, n_trades=5)
    jitter_ok = [
        _made_output(list(equity_df["equity"]), idx, profit=100_000.0, n_trades=3),
        _made_output(list(equity_df["equity"]), idx, profit=200_000.0, n_trades=4),
    ]
    jitter_bad = [
        _made_output(list(equity_df["equity"]), idx, profit=100_000.0, n_trades=3),
        _made_output(list(equity_df["equity"]), idx, profit=-50_000.0, n_trades=2),
    ]
    def _rich(_cost: CostModel) -> BacktestOutput:
        return _made_output(list(equity_df["equity"]), idx, profit=300_000.0, n_trades=5)

    def _poor(_cost: CostModel) -> BacktestOutput:
        return _made_output(
            [10_000_000.0 - 10_000.0 * i for i in range(len(idx))],
            idx,
            profit=-10_000.0,
            n_trades=5,
        )
    attribution = decompose_returns(
        equity_df["equity"].pct_change().dropna().tolist(),
        {"market": market_df["close"].pct_change().dropna().tolist()},
    )
    assert attribution.alpha_t_stat is not None and attribution.alpha_t_stat >= ALPHA_T_STAT_MIN

    passed = evaluate_edge_stress(
        "candidate",
        base,
        market_df,
        runner_with_cost=_rich,
        jitter_outputs=jitter_ok,
        placebo_summary={"median_sharpe": -1.0, "median_net_return_pct": -2.0},
    )
    assert isinstance(passed, EdgeStressReport)
    assert passed.passed is True
    assert passed.beats_placebo and passed.cost_2x_positive
    assert passed.jitter_stable and passed.residual_alpha_ok

    broken_cost = evaluate_edge_stress(
        "candidate",
        base,
        market_df,
        runner_with_cost=_poor,
        jitter_outputs=jitter_ok,
        placebo_summary={"median_sharpe": -1.0, "median_net_return_pct": -2.0},
    )
    assert broken_cost.passed is False
    assert broken_cost.cost_2x_positive is False

    broken_jitter = evaluate_edge_stress(
        "candidate",
        base,
        market_df,
        runner_with_cost=_rich,
        jitter_outputs=jitter_bad,
        placebo_summary={"median_sharpe": -1.0, "median_net_return_pct": -2.0},
    )
    assert broken_jitter.passed is False
    assert broken_jitter.jitter_stable is False
