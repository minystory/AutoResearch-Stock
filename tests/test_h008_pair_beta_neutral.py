"""H-008 KRX 보통주-우선주 괴리 베타중립 엔진 단위 테스트."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from src.backtest.kr_guard import get_sell_tax_rate
from src.portfolio.h008_pair_beta_neutral import (
    DEFAULT_BETA_MAX,
    DEFAULT_BETA_MIN,
    DEFAULT_CASH_ETF,
    DEFAULT_INVERSE_ETF,
    H008EngineConfig,
    compute_pair_dislocation_zscores,
    compute_rolling_market_beta,
    run_h008_backtest,
    select_h008_target_weights,
)

FLAT_PRICE_KRW = 50_000
EXPECTED_STOCK_TRADES = 2
MIN_ETF_TRADES = 4


def _make_ohlcv(
    dates: pd.DatetimeIndex,
    closes: np.ndarray,
    opens: np.ndarray | None = None,
) -> pd.DataFrame:
    """합성 OHLCV 일봉 DataFrame을 생성한다."""
    open_arr = closes if opens is None else opens
    return pd.DataFrame(
        {
            "open": open_arr.astype(float),
            "high": np.maximum(open_arr, closes).astype(float),
            "low": np.minimum(open_arr, closes).astype(float),
            "close": closes.astype(float),
            "volume": np.full(len(dates), 100_000, dtype=float),
        },
        index=dates,
    )


def test_config_validation_rejects_invalid_parameters() -> None:
    """H008EngineConfig가 잘못된 유니버스·신호·비용 파라미터를 거부하는지 검증한다."""
    with pytest.raises(ValueError, match="pairs"):
        H008EngineConfig(pairs=())
    with pytest.raises(ValueError, match="duplicate preferred"):
        H008EngineConfig(pairs=(("005930", "005935"), ("005380", "005935")))
    with pytest.raises(ValueError, match="entry_z"):
        H008EngineConfig(entry_z=0.0, exit_z=0.0)
    with pytest.raises(ValueError, match="z_lookback"):
        H008EngineConfig(z_lookback=1)
    with pytest.raises(ValueError, match="slot_weight"):
        H008EngineConfig(slot_weight=0.0)
    with pytest.raises(ValueError, match="beta bounds"):
        H008EngineConfig(beta_min=1.5, beta_max=1.0)
    with pytest.raises(ValueError, match="cost_multiplier"):
        H008EngineConfig(cost_multiplier=0.0)
    with pytest.raises(ValueError, match="distinct"):
        H008EngineConfig(inverse_etf="114800", cash_etf="114800")


def test_dislocation_zscores_causal_and_filters_insufficient_history() -> None:
    """괴리 Z-score가 엄격 인과적이며 부족한 표본·무분산 페어를 제외하는지 검증한다."""
    dates = pd.bdate_range("2023-01-02", periods=15, freq="B")
    common_c = np.full(15, 100_000.0)
    pref_c = np.array(
        [80_000.0 + 500.0 * i for i in range(9)] + [70_000.0] + [150_000.0] * 5,
        dtype=float,
    )
    const_pref = np.full(15, 80_000.0)
    short_dates = dates[:5]

    stock_prices = {
        "C1": _make_ohlcv(dates, common_c),
        "P1": _make_ohlcv(dates, pref_c),
        "C2": _make_ohlcv(dates, common_c),
        "P2": _make_ohlcv(dates, const_pref),
        "C3": _make_ohlcv(short_dates, common_c[:5]),
        "P3": _make_ohlcv(short_dates, pref_c[:5]),
    }
    as_of = dates[9].date()
    pairs = (("C1", "P1"), ("C2", "P2"), ("C3", "P3"))

    z_before = compute_pair_dislocation_zscores(stock_prices, as_of, pairs, z_lookback=10)
    assert "P1" in z_before
    assert "P2" not in z_before  # 무분산 제외
    assert "P3" not in z_before  # 관측치 부족 제외

    expected_window = np.log(pref_c[:10] / common_c[:10])
    expected_z = float(
        (expected_window[-1] - np.mean(expected_window)) / np.std(expected_window, ddof=1)
    )
    assert math.isclose(z_before["P1"], expected_z, rel_tol=1e-12, abs_tol=1e-12)

    # 기준일 이후 미래 데이터 급등 조작이 as_of 시점 Z-score에 전혀 영향을 주지 않아야 한다.
    mutated_pref = pref_c.copy()
    mutated_pref[10:] = 999_999.0
    stock_prices_mutated = dict(stock_prices)
    stock_prices_mutated["P1"] = _make_ohlcv(dates, mutated_pref)
    z_after = compute_pair_dislocation_zscores(stock_prices_mutated, as_of, pairs, z_lookback=10)
    assert z_after["P1"] == z_before["P1"]


def test_rolling_market_beta_estimation_clamping_and_causality() -> None:
    """롤링 베타 추정·[0.30, 1.80] 클리핑·인과성·부족 표본 폴백을 검증한다."""
    dates = pd.bdate_range("2023-01-02", periods=40, freq="B")
    rng = np.random.default_rng(42)
    bench_rets = rng.normal(0.0005, 0.015, size=39)
    bench_c = np.concatenate([[30_000.0], 30_000.0 * np.cumprod(1.0 + bench_rets)])

    def _from_beta(beta: float) -> pd.DataFrame:
        asset_c = np.concatenate([[50_000.0], 50_000.0 * np.cumprod(1.0 + beta * bench_rets)])
        return _make_ohlcv(dates, asset_c)

    bench_df = _make_ohlcv(dates, bench_c)
    as_of = dates[29].date()

    # 정확한 선형 베타 1.2 추정
    beta_exact = compute_rolling_market_beta(
        _from_beta(1.2),
        bench_df,
        as_of,
        beta_lookback=20,
        beta_min=DEFAULT_BETA_MIN,
        beta_max=DEFAULT_BETA_MAX,
    )
    assert math.isclose(beta_exact, 1.2, rel_tol=1e-9, abs_tol=1e-9)

    # 하한(0.30) 및 상한(1.80) 클리핑
    beta_low = compute_rolling_market_beta(
        _from_beta(0.05),
        bench_df,
        as_of,
        beta_lookback=20,
        beta_min=DEFAULT_BETA_MIN,
        beta_max=DEFAULT_BETA_MAX,
    )
    beta_high = compute_rolling_market_beta(
        _from_beta(2.80),
        bench_df,
        as_of,
        beta_lookback=20,
        beta_min=DEFAULT_BETA_MIN,
        beta_max=DEFAULT_BETA_MAX,
    )
    assert beta_low == DEFAULT_BETA_MIN
    assert beta_high == DEFAULT_BETA_MAX

    # 기준일 이후 미래 데이터 변조 시 인과 불변
    mutated_df = _from_beta(1.2).copy()
    mutated_df.iloc[30:, mutated_df.columns.get_loc("close")] = 500_000.0
    beta_mutated = compute_rolling_market_beta(
        mutated_df,
        bench_df,
        as_of,
        beta_lookback=20,
        beta_min=DEFAULT_BETA_MIN,
        beta_max=DEFAULT_BETA_MAX,
    )
    assert beta_mutated == beta_exact

    # 관측치 부족 시 1.0 폴백
    short_df = _from_beta(1.2).iloc[:4]
    beta_fallback = compute_rolling_market_beta(
        short_df,
        bench_df.iloc[:4],
        dates[3].date(),
        beta_lookback=20,
        beta_min=DEFAULT_BETA_MIN,
        beta_max=DEFAULT_BETA_MAX,
    )
    assert beta_fallback == 1.0


def test_select_target_weights_hysteresis_scaling_empty_and_unhedged() -> None:
    """히스테리시스·최대 슬롯·무레버리지 베타중립 정규화·빈 활성 집합·비헤지 대조군을 검증한다."""
    dates = pd.bdate_range("2023-01-02", periods=30, freq="B")
    rng = np.random.default_rng(7)
    bench_rets = rng.normal(0.0, 0.015, size=29)
    bench_c = np.concatenate([[30_000.0], 30_000.0 * np.cumprod(1.0 + bench_rets)])
    bench_df = _make_ohlcv(dates, bench_c)
    as_of = dates[-1].date()

    pairs = tuple((f"C{i}", f"P{i}") for i in range(1, 8))
    betas = {"P1": 1.6, "P2": 1.5, "P3": 1.4, "P4": 1.3, "P5": 1.2, "P6": 1.1, "P7": 1.0}
    stock_prices: dict[str, pd.DataFrame] = {}
    for _, pref in pairs:
        b = betas[pref]
        c = np.concatenate([[50_000.0], 50_000.0 * np.cumprod(1.0 + b * bench_rets)])
        stock_prices[pref] = _make_ohlcv(dates, c)

    cfg = H008EngineConfig(
        pairs=pairs,
        entry_z=-1.0,
        exit_z=0.0,
        max_positions=5,
        slot_weight=0.10,
        beta_lookback=20,
    )

    # 1. 히스테리시스 + 최대 5종목 제한 + 무레버리지 베타중립 스케일링 (gross=1.2 > 1.0)
    zscores = {
        "P1": -2.0,  # 신규 진입
        "P2": -1.8,  # 신규 진입
        "P3": -1.5,  # 신규 진입
        "P4": -1.2,  # 신규 진입
        "P5": -0.5,  # 보유 중이므로 유지 (exit_z=0.0 미만)
        "P6": -0.4,  # 미보유이므로 미진입 (entry_z=-1.0 초과)
        "P7": 0.2,  # 보유 중이나 exit_z=0.0 이상이므로 청산
    }
    held_prefs = {"P5", "P7"}
    w = select_h008_target_weights(zscores, held_prefs, stock_prices, bench_df, as_of, cfg)

    active = [p for p in ("P1", "P2", "P3", "P4", "P5") if w.get(p, 0.0) > 0.0]
    assert active == ["P1", "P2", "P3", "P4", "P5"]
    assert "P6" not in w
    assert w["P7"] == 0.0
    assert math.isclose(sum(w.values()), 1.0, rel_tol=1e-12, abs_tol=1e-12)
    assert w[DEFAULT_CASH_ETF] == 0.0

    # 스케일링 후에도 순 시장 베타 == 0.0 유지
    net_beta = sum(w[p] * betas[p] for p in active) - w[DEFAULT_INVERSE_ETF]
    assert math.isclose(net_beta, 0.0, abs_tol=1e-9)

    # 2. 빈 활성 집합 -> 114800=0.0, 130730=1.0
    w_empty = select_h008_target_weights(
        {"P1": 0.5, "P5": 0.1}, {"P5"}, stock_prices, bench_df, as_of, cfg
    )
    assert w_empty["P5"] == 0.0
    assert w_empty[DEFAULT_INVERSE_ETF] == 0.0
    assert w_empty[DEFAULT_CASH_ETF] == 1.0

    # 3. enable_inverse_hedge=False (unhedged_long_only 대조군)
    cfg_unhedged = H008EngineConfig(
        pairs=pairs,
        entry_z=-1.0,
        exit_z=0.0,
        max_positions=5,
        slot_weight=0.10,
        beta_lookback=20,
        enable_inverse_hedge=False,
    )
    w_unhedged = select_h008_target_weights(
        {"P1": -1.5, "P2": -1.2}, set(), stock_prices, bench_df, as_of, cfg_unhedged
    )
    assert w_unhedged[DEFAULT_INVERSE_ETF] == 0.0
    assert math.isclose(w_unhedged["P1"], 0.10)
    assert math.isclose(w_unhedged["P2"], 0.10)
    assert math.isclose(w_unhedged[DEFAULT_CASH_ETF], 0.80)


def test_krx_tax_distinction_stock_vs_etf_in_backtest() -> None:
    """개별주 매도 시 연도별 법정 매도세가 부과되고 ETF(114800/130730)는 0% 면제됨을 검증한다."""
    dates = pd.bdate_range("2023-03-02", periods=6, freq="B")
    days = [d.date() for d in dates]

    # 가격을 50,000원 고정으로 두어 수수료·슬리피지=0일 때 순수 매도세만 관측
    flat = np.full(len(dates), float(FLAT_PRICE_KRW))
    stock_prices = {
        "C1": _make_ohlcv(dates, flat),
        "P1": _make_ohlcv(dates, flat),
    }
    inv_df = _make_ohlcv(dates, flat)
    cash_df = _make_ohlcv(dates, flat)
    bench_df = _make_ohlcv(dates, flat)

    cfg = H008EngineConfig(
        pairs=(("C1", "P1"),),
        rebalance_days=2,
        etf_no_trade_band=0.0,
        commission_rate=0.0,
        slippage_rate=0.0,
        capital=10_000_000,
    )
    # Day 0: P1 진입 -> Day 1 시가 매수(P1, 114800, 130730)
    # Day 2: P1 청산 -> Day 3 시가 매도(P1 과세, 114800 비과세)
    zscores_by_day = {
        days[0]: {"P1": -1.5},
        days[2]: {"P1": 0.5},
        days[4]: {"P1": 0.5},
    }

    out = run_h008_backtest(
        stock_prices,
        inv_df,
        cash_df,
        bench_df,
        days,
        config=cfg,
        zscores_by_day=zscores_by_day,
    )

    p1_trades = [t for t in out.trades if t.code == "P1"]
    inv_trades = [t for t in out.trades if t.code == DEFAULT_INVERSE_ETF]
    cash_trades = [t for t in out.trades if t.code == DEFAULT_CASH_ETF]
    assert len(p1_trades) == 1
    assert len(inv_trades) >= 1
    assert len(cash_trades) >= 1

    expected_tax = get_sell_tax_rate(2023, is_etf=False)
    assert expected_tax > 0.0
    expected_p1_exit = int(FLAT_PRICE_KRW * (1.0 - expected_tax))
    assert p1_trades[0].exit_price == expected_p1_exit
    assert p1_trades[0].profit_krw < 0

    # ETF(114800, 130730)는 매도세 0.0%이므로 수수료·슬리피지=0 환경에서 매도가 == 50,000원
    assert all(t.exit_price == FLAT_PRICE_KRW for t in inv_trades)
    assert all(t.exit_price == FLAT_PRICE_KRW for t in cash_trades)
    assert out.diagnostics["stock_trades"] == EXPECTED_STOCK_TRADES
    assert out.diagnostics["etf_trades"] >= MIN_ETF_TRADES


def test_limit_up_buy_skip_and_halted_deferred_sell() -> None:
    """D+1 시가 상한가 매수 스킵과 거래정지일 매도 이연 체결을 검증한다."""
    dates = pd.bdate_range("2023-05-02", periods=7, freq="B")
    days = [d.date() for d in dates]
    flat = np.full(len(dates), 10_000.0)

    # P_LIMIT: Day 1 시가가 전일 종가 대비 +30% 상한가 -> 매수 스킵
    limit_opens = flat.copy()
    limit_opens[1] = 13_000.0

    # P_HALT: Day 0 진입 -> Day 1 매수 -> Day 2 청산 -> Day 3 정지 -> Day 4 이연 매도
    halt_opens = flat.copy()
    halt_opens[3] = 0.0
    halt_closes = flat.copy()
    halt_closes[3] = 0.0

    stock_prices = {
        "C_LIM": _make_ohlcv(dates, flat),
        "P_LIM": _make_ohlcv(dates, flat, opens=limit_opens),
        "C_HLT": _make_ohlcv(dates, flat),
        "P_HLT": _make_ohlcv(dates, halt_closes, opens=halt_opens),
    }
    etf_df = _make_ohlcv(dates, flat)

    cfg = H008EngineConfig(
        pairs=(("C_LIM", "P_LIM"), ("C_HLT", "P_HLT")),
        rebalance_days=2,
        etf_no_trade_band=0.03,
        capital=10_000_000,
    )
    zscores_by_day = {
        days[0]: {"P_LIM": -2.0, "P_HLT": -1.5},
        days[2]: {"P_LIM": 0.5, "P_HLT": 0.5},
        days[4]: {"P_LIM": 0.5, "P_HLT": 0.5},
    }

    out = run_h008_backtest(
        stock_prices,
        etf_df,
        etf_df,
        etf_df,
        days,
        config=cfg,
        zscores_by_day=zscores_by_day,
    )

    assert out.diagnostics["skipped_limit_up"] == 1
    assert out.diagnostics["skipped_halted"] >= 1
    # P_LIM은 상한가로 매수 스킵되어 거래 기록이 없어야 한다.
    assert not any(t.code == "P_LIM" for t in out.trades)
    # P_HLT는 Day 3 정지 후 Day 4 시가에 이연 청산되어야 한다.
    hlt_trades = [t for t in out.trades if t.code == "P_HLT"]
    assert len(hlt_trades) == 1
    assert hlt_trades[0].entry_date == days[1]
    assert hlt_trades[0].exit_date == days[4]


def test_zscores_by_day_determinism_and_empty_days() -> None:
    """zscores_by_day 오버라이드 결정론성과 빈 거래일 입력 처리를 검증한다."""
    dates = pd.bdate_range("2023-06-01", periods=10, freq="B")
    days = [d.date() for d in dates]
    up = np.linspace(10_000.0, 11_000.0, len(dates))
    down = np.linspace(10_000.0, 9_000.0, len(dates))
    flat = np.full(len(dates), 10_000.0)

    stock_prices = {
        "C1": _make_ohlcv(dates, flat),
        "P1": _make_ohlcv(dates, up),
        "C2": _make_ohlcv(dates, flat),
        "P2": _make_ohlcv(dates, down),
    }
    etf_df = _make_ohlcv(dates, flat)
    cfg = H008EngineConfig(pairs=(("C1", "P1"), ("C2", "P2")), rebalance_days=5, capital=10_000_000)

    z_a = {days[0]: {"P1": -1.5, "P2": 0.2}, days[5]: {"P1": 0.3, "P2": -1.5}}
    z_b = {days[0]: {"P1": 0.2, "P2": -1.5}, days[5]: {"P1": -1.5, "P2": 0.3}}

    out_1 = run_h008_backtest(stock_prices, etf_df, etf_df, etf_df, days, cfg, zscores_by_day=z_a)
    out_2 = run_h008_backtest(stock_prices, etf_df, etf_df, etf_df, days, cfg, zscores_by_day=z_a)
    out_perm = run_h008_backtest(
        stock_prices, etf_df, etf_df, etf_df, days, cfg, zscores_by_day=z_b
    )

    assert out_1.summary == out_2.summary
    assert out_1.trades == out_2.trades
    assert out_1.summary.net_return_pct != out_perm.summary.net_return_pct

    empty = run_h008_backtest(stock_prices, etf_df, etf_df, etf_df, [], cfg)
    assert empty.summary.total_trades == 0
    assert empty.equity_curve.empty
