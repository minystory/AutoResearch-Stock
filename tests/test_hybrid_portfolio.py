"""통합 자본 풀 하이브리드 포트폴리오 실행 엔진 테스트."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.backtest.engine import CostModel
from src.backtest.hybrid_portfolio import HybridBacktestConfig, run_hybrid_backtest
from src.backtest.kr_guard import get_sell_tax_rate
from src.portfolio.hybrid_core import CORE_RISK_ETFS, SAFE_HAVEN_ETFS, HybridCoreConfig

_WARMUP_DAYS = 220
_REBALANCE_BAR_IDX = 20
_YEAR_2016 = 2016
_EXPECTED_2016_TAX_DIFF_KRW = 300
_MIN_HALT_NAV = 45_000_000.0
_EXPECTED_MIN_CASH_SHORTFALLS = 2
_EXPECTED_MIN_HALTED_SKIPS = 2
_ALT_REBALANCE_STEP = 5
_CALENDAR_REBAL_SECOND_IDX = 15
_CALENDAR_BT_DAYS = 25
_EXPECTED_CALENDAR_REBALANCES = 2


def _make_ohlcv(
    closes: list[float] | np.ndarray,
    *,
    start: str = "2023-01-02",
    opens: list[float] | np.ndarray | None = None,
) -> pd.DataFrame:
    """영업일 인덱스 기반 OHLCV DataFrame을 생성한다."""
    idx = pd.bdate_range(start, periods=len(closes))
    close_arr = np.asarray(closes, dtype=float)
    open_arr = close_arr.copy() if opens is None else np.asarray(opens, dtype=float)
    return pd.DataFrame(
        {
            "open": open_arr,
            "high": np.maximum(open_arr, close_arr) * 1.005,
            "low": np.minimum(open_arr, close_arr) * 0.995,
            "close": close_arr,
            "volume": np.full(len(close_arr), 1_000_000.0),
        },
        index=idx,
    )


def _make_uptrend_etfs(
    total_bars: int,
    *,
    start: str = "2023-01-02",
    base: float = 10_000.0,
    step_noise: float = 0.002,
) -> tuple[dict[str, pd.DataFrame], pd.DatetimeIndex]:
    """추세 유지 조건(120일 수익률>0, 종가>=MA200)을 만족하는 6개 코어 ETF 세트를 만든다."""
    t = np.arange(total_bars, dtype=float)
    osc = np.where(t % 2 == 0, step_noise, -step_noise)
    closes = np.round(base * np.exp(0.0010 * t) * (1.0 + osc))
    etf_prices = {
        code: _make_ohlcv(closes, start=start) for code in (*CORE_RISK_ETFS, *SAFE_HAVEN_ETFS)
    }
    return etf_prices, etf_prices["069500"].index


def test_hybrid_applies_zero_sell_tax_to_etf_and_yearly_tax_to_stocks() -> None:
    """ETF 매도는 거래세 0%, 2016년 주식 매도는 거래세 0.30%를 적용해야 한다."""
    total_bars = _WARMUP_DAYS + 30
    start = "2015-03-02"
    etf_prices, idx = _make_uptrend_etfs(total_bars, start=start, base=100_000.0, step_noise=0.001)
    # 2016년 거래일만 백테스트 구간으로 선택한다.
    bt_idx = idx[_WARMUP_DAYS:]
    days = [ts.date() for ts in bt_idx]
    assert days[0].year == _YEAR_2016

    # 20일차에 069500만 추세 붕괴시켜 21일차 시가(100,000원)에 전량 매도되게 만든다.
    flat_etf = etf_prices["069500"].copy()
    flat_etf.loc[bt_idx[1] :, ["open", "high", "low", "close"]] = 100_000.0
    # 20일차 종가만 급락시켜 추세 이탈(target=0.0), 21일차 시가는 100,000원으로 회복.
    flat_etf.loc[bt_idx[20], "close"] = 50_000.0
    flat_etf.loc[bt_idx[21], "open"] = 100_000.0
    etf_prices["069500"] = flat_etf

    stock_closes = np.full(total_bars, 100_000.0)
    stock_prices = {"STK2016": _make_ohlcv(stock_closes, start=start)}
    panel = pd.DataFrame(index=bt_idx, data={"STK2016": 1.0})
    universe = {d: ["STK2016"] for d in days}

    # 0일차 진입 후 20일차에 레짐 노출 0.0으로 주식도 21일차 시가(100,000원)에 매도한다.
    regime_exposure = {days[0]: 1.0, days[20]: 0.0}
    cfg = HybridBacktestConfig(
        capital=50_000_000,
        rebalance_days=20,
        satellite_top_k=1,
        satellite_buffer_rank=1,
        satellite_weight_scheme="equal",
        cost=CostModel(),
    )
    out = run_hybrid_backtest(
        etf_prices,
        stock_prices,
        universe,
        panel,
        days,
        config=cfg,
        regime_exposure=regime_exposure,
        mode="hybrid",
    )

    etf_sell = [t for t in out.trades if t.code == "069500" and t.exit_date == days[21]]
    stk_sell = [t for t in out.trades if t.code == "STK2016" and t.exit_date == days[21]]
    assert len(etf_sell) == 1
    assert len(stk_sell) == 1

    expected_etf_exit = CostModel(tax_rate_sell=0.0).sell_cost(100_000)
    expected_stk_exit = CostModel(tax_rate_sell=0.0030).sell_cost(100_000)
    assert etf_sell[0].exit_price == expected_etf_exit
    assert stk_sell[0].exit_price == expected_stk_exit
    assert etf_sell[0].exit_price - stk_sell[0].exit_price == _EXPECTED_2016_TAX_DIFF_KRW


def test_safe_haven_liquidates_within_no_trade_band_to_fund_satellite_buy() -> None:
    """±5%p 무매매 밴드 내 안전자산(130730/138230)도 위성 매수 현금 부족 시 비례 매도된다."""
    total_bars = _WARMUP_DAYS + 30
    etf_prices, idx = _make_uptrend_etfs(total_bars, base=10_000.0, step_noise=0.002)
    bt_idx = idx[_WARMUP_DAYS:]
    days = [ts.date() for ts in bt_idx]

    stock_prices = {
        "S1": _make_ohlcv(np.full(total_bars, 10_000.0)),
        "S2": _make_ohlcv(np.full(total_bars, 10_000.0)),
    }
    # 0일차에는 위성 후보가 없어 안전자산이 30%(각 15%)를 채우고,
    # 20일차에는 2종목 편입(6%)으로 안전자산 목표가 각 12%(-3%p)로 감소한다.
    panel = pd.DataFrame(
        index=bt_idx,
        data={"S1": np.nan, "S2": np.nan},
    )
    panel.loc[bt_idx[20] :, "S1"] = 2.0
    panel.loc[bt_idx[20] :, "S2"] = 1.0
    universe = {d: (["S1", "S2"] if i >= _REBALANCE_BAR_IDX else []) for i, d in enumerate(days)}

    cfg = HybridBacktestConfig(
        capital=20_000_000,
        rebalance_days=20,
        no_trade_band=0.05,
        satellite_max_weight=0.30,
        satellite_top_k=10,
        satellite_buffer_rank=25,
        satellite_weight_scheme="equal",
    )
    out = run_hybrid_backtest(
        etf_prices,
        stock_prices,
        universe,
        panel,
        days,
        config=cfg,
        mode="hybrid",
    )

    day_exec = days[21]
    sold_on_exec = {t.code for t in out.trades if t.exit_date == day_exec}
    bought_on_exec = {t.code for t in out.trades if t.entry_date == day_exec}

    assert "130730" in sold_on_exec
    assert "138230" in sold_on_exec
    assert "069500" not in sold_on_exec
    assert {"S1", "S2"}.issubset(bought_on_exec)


def test_halted_or_delisted_stock_holds_last_close_and_exits_on_resume() -> None:
    """거래정지·상폐 종목은 직전 유효 종가를 NAV에 유지하고 재개 첫 유효 봉에 청산된다."""
    total_bars = _WARMUP_DAYS + 30
    etf_prices, idx = _make_uptrend_etfs(total_bars, base=10_000.0, step_noise=0.002)
    bt_idx = idx[_WARMUP_DAYS:]
    days = [ts.date() for ts in bt_idx]

    halt_df = _make_ohlcv(np.full(total_bars, 10_000.0))
    # 21일차(체결일)는 0원봉, 22일차는 누락, 23일차에 10,500원으로 거래 재개.
    halt_df.loc[bt_idx[21], ["open", "high", "low", "close"]] = 0.0
    halt_df = halt_df.drop(index=bt_idx[22])
    halt_df.loc[bt_idx[23] :, ["open", "high", "low", "close"]] = 10_500.0

    delist_df = _make_ohlcv(np.full(total_bars, 10_000.0))
    delist_df.loc[bt_idx[19], "close"] = 10_200.0
    # 20일차부터 종료일까지 거래정지(0원봉) 지속 -> 최종 유효 종가(10,200)로 만기 청산.
    delist_df.loc[bt_idx[20] :, ["open", "high", "low", "close"]] = 0.0

    stock_prices = {"HALT": halt_df, "DELIST": delist_df}
    panel = pd.DataFrame(index=bt_idx, data={"HALT": 2.0, "DELIST": 1.0})
    panel.loc[bt_idx[20] :, ["HALT", "DELIST"]] = np.nan
    universe = {
        d: (["HALT", "DELIST"] if i < _REBALANCE_BAR_IDX else []) for i, d in enumerate(days)
    }

    cfg = HybridBacktestConfig(
        capital=50_000_000,
        rebalance_days=20,
        satellite_top_k=2,
        satellite_buffer_rank=2,
        satellite_weight_scheme="equal",
    )
    out = run_hybrid_backtest(
        etf_prices,
        stock_prices,
        universe,
        panel,
        days,
        config=cfg,
        mode="hybrid",
    )

    # 거래정지 기간에도 NAV가 급락·NaN 되지 않아야 한다.
    eq = out.equity_curve["equity"]
    assert eq.notna().all()
    assert float(eq.loc[days[21]]) > _MIN_HALT_NAV
    assert float(eq.loc[days[22]]) > _MIN_HALT_NAV
    assert out.diagnostics["skipped_halted"] >= 1

    halt_trades = [t for t in out.trades if t.code == "HALT"]
    delist_trades = [t for t in out.trades if t.code == "DELIST"]
    assert len(halt_trades) == 1
    assert halt_trades[0].exit_date == days[23]
    assert len(delist_trades) == 1
    assert delist_trades[0].exit_date == days[-1]
    expected_tax = get_sell_tax_rate(days[-1].year, is_etf=False)
    assert delist_trades[0].exit_price == CostModel(tax_rate_sell=expected_tax).sell_cost(10_200)
    assert out.invested[-1] == 0.0


def test_small_capital_truncates_to_zero_and_records_skip_diagnostic() -> None:
    """소액 자본에서 주가가 슬롯을 초과하면 0주 거래 없이 스킵 진단을 기록한다."""
    total_bars = _WARMUP_DAYS + 15
    # 모든 ETF와 주식을 5,000,000원으로 설정하고 자본금은 10,000,000원으로 제한한다.
    etf_prices, idx = _make_uptrend_etfs(total_bars, base=5_000_000.0, step_noise=0.001)
    bt_idx = idx[_WARMUP_DAYS:]
    days = [ts.date() for ts in bt_idx]

    stock_prices = {"EXPENSIVE": _make_ohlcv(np.full(total_bars, 5_000_000.0))}
    panel = pd.DataFrame(index=bt_idx, data={"EXPENSIVE": 1.0})
    universe = {d: ["EXPENSIVE"] for d in days}

    cfg = HybridBacktestConfig(
        capital=10_000_000,
        rebalance_days=20,
        satellite_max_weight=0.30,
        satellite_top_k=1,
        satellite_buffer_rank=1,
        satellite_weight_scheme="equal",
        core_config=HybridCoreConfig(),
    )
    out = run_hybrid_backtest(
        etf_prices,
        stock_prices,
        universe,
        panel,
        days,
        config=cfg,
        mode="hybrid",
    )

    assert out.diagnostics["price_exceeds_slot_skips"] >= 1
    assert out.diagnostics["cash_shortfall_skips"] == 0
    assert out.trades == []
    assert out.summary.total_trades == 0
    assert out.equity_curve["equity"].iloc[-1] == pytest.approx(10_000_000.0)


def test_no_trade_band_suppresses_small_core_churn_except_zero_target() -> None:
    """코어 목표 변화가 ±5%p 미만이면 생략하고 target==0.0 추세 이탈은 전량 매도한다."""
    total_bars = _WARMUP_DAYS + 50
    etf_prices, idx = _make_uptrend_etfs(total_bars, base=10_000.0, step_noise=0.002)
    bt_idx = idx[_WARMUP_DAYS:]
    days = [ts.date() for ts in bt_idx]

    # 20일차 리밸런싱까지 069500이 완만히 +4% 상승(비중 차이 < 5%p)하고 추세는 유지.
    k200 = etf_prices["069500"].copy()
    ramp = np.linspace(1.0, 1.04, 20)
    for col in ("open", "high", "low", "close"):
        k200.loc[bt_idx[1] : bt_idx[20], col] = k200.loc[bt_idx[1] : bt_idx[20], col] * ramp
        k200.loc[bt_idx[21] : bt_idx[37], col] = k200.loc[bt_idx[21] : bt_idx[37], col] * 1.04
    # 40일차에 069500이 MA200 및 120일 모멘텀 아래로 붕괴 -> target == 0.0.
    k200.loc[bt_idx[38] :, ["open", "high", "low", "close"]] = 5_000.0
    etf_prices["069500"] = k200

    cfg = HybridBacktestConfig(
        capital=50_000_000,
        rebalance_days=20,
        no_trade_band=0.05,
    )
    out = run_hybrid_backtest(
        etf_prices,
        {},
        {d: [] for d in days},
        None,
        days,
        config=cfg,
        mode="defended",
    )

    k200_trades = [t for t in out.trades if t.code == "069500"]
    # 1일차 진입 후 21일차에는 밴드 내라 매도 없이 유지, 41일차에 추세 붕괴로 전량 매도.
    assert len(k200_trades) == 1
    assert k200_trades[0].entry_date == days[1]
    assert k200_trades[0].exit_date == days[41]


def test_cash_shortfall_skips_counted_separately_from_slot_skips() -> None:
    """슬롯 충족(desired_qty>0) 상태에서 거래정지로 현금 부족 시 cash_shortfall_skips로 집계한다."""
    total_bars = _WARMUP_DAYS + 30
    etf_prices, idx = _make_uptrend_etfs(total_bars, base=10_000.0, step_noise=0.002)
    bt_idx = idx[_WARMUP_DAYS:]
    days = [ts.date() for ts in bt_idx]

    # 0일차 4개 위험 ETF 모두 하락 추세(120일 모멘텀 <= 0) -> 1일차 안전자산 100% 근처 매수
    for code in CORE_RISK_ETFS:
        df = etf_prices[code].copy()
        df.loc[:, ["open", "high", "low", "close"]] = 10_000.0
        etf_prices[code] = df

    # 20일차에 069500이 상승 추세로 전환되어 매수 목표(desired_qty > 0)가 발생한다.
    k200 = etf_prices["069500"].copy()
    k200.loc[bt_idx[20] :, ["open", "high", "low", "close"]] = 20_000.0
    etf_prices["069500"] = k200

    # 21일차 체결일에 안전자산(130730/138230)이 거래정지(open=0)되어 현금 스윕·매도가 막힌다.
    for safe_code in SAFE_HAVEN_ETFS:
        safe_df = etf_prices[safe_code].copy()
        safe_df.loc[:, ["open", "high", "low", "close"]] = 10_000.0
        safe_df.loc[bt_idx[21], ["open", "high", "low"]] = 0.0
        etf_prices[safe_code] = safe_df

    stock_prices = {"SAT1": _make_ohlcv(np.full(total_bars, 100_000.0))}
    panel = pd.DataFrame(index=bt_idx, data={"SAT1": np.nan})
    panel.loc[bt_idx[20] :, "SAT1"] = 1.0
    universe = {d: (["SAT1"] if i >= _REBALANCE_BAR_IDX else []) for i, d in enumerate(days)}

    cfg = HybridBacktestConfig(
        capital=10_000_000,
        rebalance_days=20,
        no_trade_band=0.05,
        satellite_max_weight=0.30,
        satellite_top_k=1,
        satellite_buffer_rank=1,
        satellite_weight_scheme="equal",
    )
    out = run_hybrid_backtest(
        etf_prices,
        stock_prices,
        universe,
        panel,
        days,
        config=cfg,
        mode="hybrid",
    )

    # 안전자산 스윕 실패로 잔여 현금이 1주 미만(SAT1=100k, 069500=20k) -> cash_shortfall_skips
    assert out.diagnostics["cash_shortfall_skips"] >= _EXPECTED_MIN_CASH_SHORTFALLS
    assert out.diagnostics["price_exceeds_slot_skips"] == 0
    assert out.diagnostics["skipped_halted"] >= _EXPECTED_MIN_HALTED_SKIPS
    assert [t for t in out.trades if t.code == "SAT1"] == []


def test_open_limit_up_skips_top_satellite_and_succeeds_next_ranked_newcomer() -> None:
    """최상위 위성 후보가 D+1 시가 상한가이면 매수를 스킵하고 차순위 적격 후보가 슬롯을 승계한다."""
    total_bars = _WARMUP_DAYS + 15
    etf_prices, idx = _make_uptrend_etfs(total_bars, base=10_000.0, step_noise=0.002)
    bt_idx = idx[_WARMUP_DAYS:]
    days = [ts.date() for ts in bt_idx]

    limit_up_df = _make_ohlcv(np.full(total_bars, 10_000.0))
    # D(=days[0]) 종가 10,000 대비 D+1(=days[1]) 시가 13,000 (+30.0% >= 29.9% 상한가)
    limit_up_df.loc[bt_idx[1], ["open", "high", "close"]] = 13_000.0

    runner_up_df = _make_ohlcv(np.full(total_bars, 10_000.0))

    stock_prices = {"LIMIT_UP": limit_up_df, "NEXT_RANK": runner_up_df}
    panel = pd.DataFrame(index=bt_idx, data={"LIMIT_UP": 2.0, "NEXT_RANK": 1.0})
    universe = {d: ["LIMIT_UP", "NEXT_RANK"] for d in days}

    cfg = HybridBacktestConfig(
        capital=50_000_000,
        rebalance_days=20,
        satellite_max_weight=0.30,
        satellite_top_k=1,
        satellite_buffer_rank=1,
        satellite_weight_scheme="equal",
    )
    out = run_hybrid_backtest(
        etf_prices,
        stock_prices,
        universe,
        panel,
        days,
        config=cfg,
        mode="hybrid",
    )

    assert out.diagnostics["skipped_limit_up"] >= 1
    assert [t for t in out.trades if t.code == "LIMIT_UP"] == []
    runner_up_trades = [t for t in out.trades if t.code == "NEXT_RANK"]
    assert len(runner_up_trades) == 1
    assert runner_up_trades[0].entry_date == days[1]


def test_hybrid_sell_tax_multiplier_doubles_stock_tax_only_and_keeps_etf_zero() -> None:
    """sell_tax_multiplier=2.0은 주식 매도세만 2배로 적용하고 ETF 매도세는 0%로 유지해야 한다."""
    start = "2015-03-02"
    etf_prices, idx = _make_uptrend_etfs(
        _WARMUP_DAYS + 25, start=start, base=10_000.0, step_noise=0.0
    )
    bt_idx = idx[_WARMUP_DAYS:]
    days = [ts.date() for ts in bt_idx]
    stock_prices = {"STK01": _make_ohlcv(np.full(len(idx), 50_000.0), start=start)}
    universe = {d: ["STK01"] for d in days}
    panel = pd.DataFrame({"STK01": np.full(len(bt_idx), 1.0)}, index=bt_idx)
    panel.loc[bt_idx[_REBALANCE_BAR_IDX], "STK01"] = float("nan")

    core_cfg = HybridCoreConfig(
        max_satellite_weight=1.0,
        risk_etfs=("130730",),
        safe_haven_etfs=("130730",),
    )
    base_cfg = HybridBacktestConfig(
        capital=50_000_000,
        rebalance_days=_REBALANCE_BAR_IDX,
        satellite_max_weight=1.0,
        satellite_top_k=1,
        satellite_buffer_rank=1,
        satellite_weight_scheme="equal",
        core_config=core_cfg,
    )
    tax2x_cfg = HybridBacktestConfig(
        capital=50_000_000,
        rebalance_days=_REBALANCE_BAR_IDX,
        satellite_max_weight=1.0,
        satellite_top_k=1,
        satellite_buffer_rank=1,
        satellite_weight_scheme="equal",
        sell_tax_multiplier=2.0,
        core_config=core_cfg,
    )
    out_1x = run_hybrid_backtest(
        etf_prices, stock_prices, universe, panel, days, config=base_cfg, mode="hybrid"
    )
    out_2x = run_hybrid_backtest(
        etf_prices, stock_prices, universe, panel, days, config=tax2x_cfg, mode="hybrid"
    )
    sells_1x = [t for t in out_1x.trades if t.code == "STK01"]
    sells_2x = [t for t in out_2x.trades if t.code == "STK01"]
    assert len(sells_1x) == 1
    assert len(sells_2x) == 1
    expected_2x_tax = get_sell_tax_rate(_YEAR_2016, is_etf=False) * 2.0
    assert sells_2x[0].exit_price == CostModel(tax_rate_sell=expected_2x_tax).sell_cost(50_000)
    assert sells_2x[0].exit_price < sells_1x[0].exit_price
    etf_sells_1x = [t for t in out_1x.trades if t.code == "130730"]
    etf_sells_2x = [t for t in out_2x.trades if t.code == "130730"]
    assert len(etf_sells_2x) >= 1
    assert [t.exit_price for t in etf_sells_2x] == [t.exit_price for t in etf_sells_1x]
    assert all(
        t.exit_price
        == CostModel(tax_rate_sell=0.0).sell_cost(
            int(etf_prices["130730"].loc[pd.Timestamp(t.exit_date), "close"])
        )
        for t in etf_sells_2x
    )


def test_hybrid_full_equity_slot_sweeps_unfilled_and_bearish_cash_to_130730() -> None:
    """적격 3종목 시 잔여 40%와 BEARISH 100%가 130730으로 스윕되는지 검증한다."""
    total_bars = _WARMUP_DAYS + 45
    start = "2015-03-02"
    etf_prices, idx = _make_uptrend_etfs(total_bars, start=start, base=10_000.0, step_noise=0.0)
    bt_idx = idx[_WARMUP_DAYS:]
    days = [ts.date() for ts in bt_idx]
    stock_prices = {
        f"STK0{i}": _make_ohlcv(np.full(total_bars, 20_000.0), start=start) for i in range(1, 6)
    }
    universe = {d: list(stock_prices) for d in days}
    panel = pd.DataFrame(
        {
            "STK01": np.full(len(bt_idx), 3.0),
            "STK02": np.full(len(bt_idx), 2.0),
            "STK03": np.full(len(bt_idx), 1.0),
            "STK04": np.full(len(bt_idx), float("nan")),
            "STK05": np.full(len(bt_idx), float("nan")),
        },
        index=bt_idx,
    )
    regime_exposure = {d: (0.0 if pos >= _REBALANCE_BAR_IDX else 1.0) for pos, d in enumerate(days)}
    cfg = HybridBacktestConfig(
        capital=50_000_000,
        rebalance_days=_REBALANCE_BAR_IDX,
        no_trade_band=0.05,
        satellite_max_weight=1.0,
        satellite_top_k=5,
        satellite_buffer_rank=12,
        satellite_weight_scheme="equal",
        core_config=HybridCoreConfig(
            max_satellite_weight=1.0,
            risk_etfs=("130730",),
            safe_haven_etfs=("130730",),
        ),
    )
    out = run_hybrid_backtest(
        etf_prices,
        stock_prices,
        universe,
        panel,
        days,
        config=cfg,
        regime_exposure=regime_exposure,
        mode="hybrid",
    )
    assert out.diagnostics["price_exceeds_slot_skips"] == 0
    assert any(t.code == "STK01" for t in out.trades)
    etf_trades = [t for t in out.trades if t.code == "130730"]
    assert len(etf_trades) >= 1
    # 강제 청산 직전(마지막 전날)까지 130730 스윕 포지션이 90% 이상 유지됨을 검증한다.
    assert out.invested[-2] > _MIN_HALT_NAV


def test_hybrid_backtest_supports_explicit_rebalance_dates() -> None:
    """``rebalance_dates`` 지정 시 ``rebalance_days`` 대신 지정 일자에서만 리밸런싱한다."""
    total_bars = _WARMUP_DAYS + _CALENDAR_BT_DAYS
    start = "2015-03-02"
    etf_prices, idx = _make_uptrend_etfs(total_bars, start=start, base=10_000.0, step_noise=0.0)
    bt_idx = idx[_WARMUP_DAYS:]
    days = [ts.date() for ts in bt_idx]
    stock_prices = {
        code: _make_ohlcv(np.full(total_bars, 20_000.0), start=start)
        for code in ("STK01", "STK02")
    }
    universe = {d: ["STK01", "STK02"] for d in days}
    # days[5] 시점부터 STK02 점수가 앞서지만 days[15]에만 리밸런싱되면 days[16] 시가에 교체된다.
    s1_scores = np.where(np.arange(len(bt_idx)) < _ALT_REBALANCE_STEP, 2.0, 1.0)
    s2_scores = np.where(np.arange(len(bt_idx)) < _ALT_REBALANCE_STEP, 1.0, 2.0)
    panel = pd.DataFrame({"STK01": s1_scores, "STK02": s2_scores}, index=bt_idx)
    cfg = HybridBacktestConfig(
        capital=50_000_000,
        rebalance_days=_ALT_REBALANCE_STEP,
        rebalance_dates=frozenset({days[0], days[_CALENDAR_REBAL_SECOND_IDX]}),
        satellite_max_weight=1.0,
        satellite_top_k=1,
        satellite_buffer_rank=1,
        satellite_weight_scheme="equal",
        core_config=HybridCoreConfig(
            max_satellite_weight=1.0,
            risk_etfs=("130730",),
            safe_haven_etfs=("130730",),
        ),
    )
    out = run_hybrid_backtest(
        etf_prices,
        stock_prices,
        universe,
        panel,
        days,
        config=cfg,
        regime_exposure=dict.fromkeys(days, 1.0),
        mode="hybrid",
    )
    assert out.diagnostics["rebalance_count"] == _EXPECTED_CALENDAR_REBALANCES
    assert any(
        t.code == "STK01" and t.exit_date == days[_CALENDAR_REBAL_SECOND_IDX + 1]
        for t in out.trades
    )

