"""H-009 분기 CAPM 잔차 모멘텀 + 레짐 조건부 114800 베타헤지 엔진 단위 테스트."""
# ruff: noqa: PLR2004

from __future__ import annotations

import math
from collections.abc import Callable

import numpy as np
import pandas as pd
import pytest

from src.backtest.engine import CostModel
from src.backtest.kr_guard import get_sell_tax_rate
from src.portfolio.h009_residual_mom import (
    DEFAULT_BENCHMARK_ETF,
    DEFAULT_BETA_LOOKBACK,
    DEFAULT_BETA_MAX,
    DEFAULT_BETA_MIN,
    DEFAULT_BUFFER_RANK,
    DEFAULT_CAPITAL,
    DEFAULT_CASH_ETF,
    DEFAULT_COMMISSION_RATE,
    DEFAULT_EQUITY_BUDGET,
    DEFAULT_ETF_NO_TRADE_BAND,
    DEFAULT_HEDGE_REBALANCE_DAYS,
    DEFAULT_INVERSE_ETF,
    DEFAULT_MAX_STOCK_WEIGHT,
    DEFAULT_MIN_ADTV20_KRW,
    DEFAULT_MIN_REG_DAYS,
    DEFAULT_REG_LOOKBACK,
    DEFAULT_REGIME_MA_DAYS,
    DEFAULT_SKIP_DAYS,
    DEFAULT_SLIPPAGE_RATE,
    DEFAULT_STOCK_REBALANCE_DAYS,
    DEFAULT_TOP_K,
    DEFAULT_TOP_N_MCAP,
    DEFAULT_VOL_FLOOR,
    DEFAULT_VOL_LOOKBACK,
    H009EngineConfig,
    build_normalized_price_cache,
    compute_h009_etf_targets,
    compute_residual_momentum_scores,
    is_bear_regime,
    run_h009_backtest,
    select_h009_stock_targets,
)


def _make_ohlcv_df(
    dates: pd.DatetimeIndex,
    closes: np.ndarray,
    *,
    opens: np.ndarray | None = None,
    volume: float = 500_000.0,
) -> pd.DataFrame:
    """테스트용 OHLCV DataFrame을 생성한다."""
    open_arr = closes.copy() if opens is None else opens
    return pd.DataFrame(
        {
            "open": open_arr,
            "high": np.maximum(open_arr, closes),
            "low": np.minimum(open_arr, closes),
            "close": closes,
            "volume": np.full(len(dates), volume, dtype=float),
        },
        index=dates,
    )


def _price_path_from_returns(start_price: float, returns: np.ndarray) -> np.ndarray:
    """일간 수익률 배열로부터 종가 경로를 생성한다."""
    prices = np.empty(len(returns) + 1, dtype=float)
    prices[0] = start_price
    for i, r in enumerate(returns):
        prices[i + 1] = prices[i] * (1.0 + r)
    return prices


class TestH009Config:
    """H009EngineConfig 기본값 및 유효성 검증 테스트."""

    def test_defaults_match_prereg(self) -> None:
        """동결 사전등록 명세(Prereg §9)와 기본 상수가 일치한다."""
        cfg = H009EngineConfig()
        assert cfg.inverse_etf == DEFAULT_INVERSE_ETF == "114800"
        assert cfg.cash_etf == DEFAULT_CASH_ETF == "130730"
        assert cfg.benchmark_etf == DEFAULT_BENCHMARK_ETF == "102110"
        assert cfg.top_n_mcap == DEFAULT_TOP_N_MCAP == 150
        assert cfg.min_adtv20_krw == DEFAULT_MIN_ADTV20_KRW == 2_000_000_000.0
        assert cfg.reg_lookback == DEFAULT_REG_LOOKBACK == 252
        assert cfg.skip_days == DEFAULT_SKIP_DAYS == 21
        assert cfg.min_reg_days == DEFAULT_MIN_REG_DAYS == 200
        assert cfg.top_k == DEFAULT_TOP_K == 15
        assert cfg.buffer_rank == DEFAULT_BUFFER_RANK == 25
        assert cfg.equity_budget == DEFAULT_EQUITY_BUDGET == 0.60
        assert cfg.max_stock_weight == DEFAULT_MAX_STOCK_WEIGHT == 0.08
        assert cfg.vol_lookback == DEFAULT_VOL_LOOKBACK == 60
        assert cfg.vol_floor == DEFAULT_VOL_FLOOR == 0.05
        assert cfg.stock_rebalance_days == DEFAULT_STOCK_REBALANCE_DAYS == 60
        assert cfg.hedge_rebalance_days == DEFAULT_HEDGE_REBALANCE_DAYS == 20
        assert cfg.regime_ma_days == DEFAULT_REGIME_MA_DAYS == 120
        assert cfg.beta_lookback == DEFAULT_BETA_LOOKBACK == 60
        assert cfg.beta_min == DEFAULT_BETA_MIN == 0.30
        assert cfg.beta_max == DEFAULT_BETA_MAX == 1.80
        assert cfg.etf_no_trade_band == DEFAULT_ETF_NO_TRADE_BAND == 0.05
        assert cfg.capital == DEFAULT_CAPITAL == 50_000_000
        assert cfg.commission_rate == DEFAULT_COMMISSION_RATE == 0.00015
        assert cfg.slippage_rate == DEFAULT_SLIPPAGE_RATE == 0.002
        assert cfg.cost_multiplier == 1.0
        assert cfg.enable_bear_hedge is True

    @pytest.mark.parametrize(
        "factory",
        [
            lambda: H009EngineConfig(inverse_etf="130730", cash_etf="130730"),
            lambda: H009EngineConfig(min_reg_days=260, reg_lookback=252),
            lambda: H009EngineConfig(min_reg_days=21, skip_days=21),
            lambda: H009EngineConfig(buffer_rank=10, top_k=15),
            lambda: H009EngineConfig(equity_budget=0.0),
            lambda: H009EngineConfig(max_stock_weight=1.5),
            lambda: H009EngineConfig(beta_min=2.0, beta_max=1.0),
            lambda: H009EngineConfig(cost_multiplier=0.0),
            lambda: H009EngineConfig(capital=-1),
        ],
    )
    def test_invalid_config_raises(self, factory: Callable[[], H009EngineConfig]) -> None:
        """잘못된 설정 조합은 ValueError를 발생시킨다."""
        with pytest.raises(ValueError):
            factory()


class TestResidualMomentumScores:
    """CAPM 잔차 모멘텀 수식·스킵·ADTV20·인과성 테스트."""

    def test_exact_ols_math_and_skip_days(self) -> None:
        """OLS 잔차 모멘텀 수식 및 최근 21거래일 스킵이 해석적 계산과 일치한다."""
        rng = np.random.default_rng(42)
        n_ret = 252
        dates = pd.bdate_range("2021-01-04", periods=n_ret + 1)
        bench_r = rng.normal(0.0003, 0.01, size=n_ret)
        idio_noise = rng.normal(0.0, 0.005, size=n_ret)
        # 앞 231일에는 양의 잔차 드리프트, 최근 21일에는 급락을 넣어 skip_days 효과 검증
        idio = idio_noise.copy()
        idio[:-21] += 0.002
        idio[-21:] -= 0.020
        stock_r = 1.2 * bench_r + idio

        bench_df = _make_ohlcv_df(dates, _price_path_from_returns(30_000.0, bench_r))
        stock_df = _make_ohlcv_df(
            dates,
            _price_path_from_returns(50_000.0, stock_r),
            volume=100_000.0,  # 50억 원/일 >= 20억
        )

        cfg = H009EngineConfig()
        as_of = dates[-1].date()
        scores = compute_residual_momentum_scores(
            {"005930": stock_df},
            bench_df,
            ["005930"],
            as_of,
            cfg,
        )

        # 직접 OLS 검증
        x = bench_r
        y = stock_r
        beta = float(np.cov(x, y, ddof=1)[0, 1] / np.var(x, ddof=1))
        alpha = float(np.mean(y) - beta * np.mean(x))
        eps = y - (alpha + beta * x)
        eps_win = eps[:-21]
        expected = float(eps_win.sum() / (math.sqrt(len(eps_win)) * np.std(eps_win, ddof=1)))

        assert "005930" in scores
        assert scores["005930"] == pytest.approx(expected, rel=1e-9, abs=1e-9)
        assert scores["005930"] > 0.0

    def test_adtv20_filter_and_strict_causality(self) -> None:
        """ADTV20 미달 종목은 제외되며, 기준일 이후 미래 충격은 점수에 0의 영향을 준다."""
        rng = np.random.default_rng(7)
        n_ret = 260
        dates = pd.bdate_range("2021-01-04", periods=n_ret + 1)
        bench_r = rng.normal(0.0002, 0.01, size=n_ret)
        stock_r = 0.9 * bench_r + rng.normal(0.001, 0.006, size=n_ret)

        bench_df = _make_ohlcv_df(dates, _price_path_from_returns(30_000.0, bench_r))
        liquid_df = _make_ohlcv_df(
            dates,
            _price_path_from_returns(50_000.0, stock_r),
            volume=100_000.0,  # ~50억 >= 20억
        )
        illiquid_df = _make_ohlcv_df(
            dates,
            _price_path_from_returns(50_000.0, stock_r),
            volume=10_000.0,  # ~5억 < 20억
        )

        as_of = dates[252].date()
        cfg = H009EngineConfig()
        base_scores = compute_residual_momentum_scores(
            {"LIQ": liquid_df, "ILLIQ": illiquid_df},
            bench_df,
            ["LIQ", "ILLIQ"],
            as_of,
            cfg,
        )
        assert "LIQ" in base_scores
        assert "ILLIQ" not in base_scores

        # 기준일 이후 미래 데이터에 극단적 충격 주입
        shocked_liq = liquid_df.copy()
        shocked_liq.iloc[253:, shocked_liq.columns.get_loc("close")] *= 10.0
        shocked_bench = bench_df.copy()
        shocked_bench.iloc[253:, shocked_bench.columns.get_loc("close")] *= 0.1

        shocked_scores = compute_residual_momentum_scores(
            {"LIQ": shocked_liq},
            shocked_bench,
            ["LIQ"],
            as_of,
            cfg,
        )
        assert shocked_scores["LIQ"] == base_scores["LIQ"]

    def test_delisted_or_halted_on_as_of_is_excluded(self) -> None:
        """기준일 당일 바가 누락(상폐·합병)되거나 시가·종가 0 이하인 종목은 스코어에서 배제된다."""
        rng = np.random.default_rng(11)
        n_ret = 260
        dates = pd.bdate_range("2021-01-04", periods=n_ret + 1)
        bench_r = rng.normal(0.0002, 0.01, size=n_ret)
        stock_r = 0.9 * bench_r + rng.normal(0.001, 0.006, size=n_ret)

        bench_df = _make_ohlcv_df(dates, _price_path_from_returns(30_000.0, bench_r))
        closes = _price_path_from_returns(50_000.0, stock_r)
        active_df = _make_ohlcv_df(dates, closes, volume=100_000.0)
        delisted_df = active_df.iloc[:-10].copy()
        halted_df = active_df.copy()
        as_of_idx = dates[255]
        halted_df.loc[as_of_idx, "open"] = 0.0

        as_of = as_of_idx.date()
        scores = compute_residual_momentum_scores(
            {"ACTIVE": active_df, "DELISTED": delisted_df, "HALTED": halted_df},
            bench_df,
            ["ACTIVE", "DELISTED", "HALTED"],
            as_of,
            H009EngineConfig(),
        )
        assert "ACTIVE" in scores
        assert "DELISTED" not in scores
        assert "HALTED" not in scores


class TestBearRegime:
    """SMA120 하락장 레짐 인과 판정 테스트."""

    def test_sma120_boundary_and_causality(self) -> None:
        """종가 < SMA120이면 하락장, 이상이면 상승장이며 미래 데이터에 무관하다."""
        dates = pd.bdate_range("2021-01-04", periods=130)
        closes = np.full(130, 30_000.0)
        # 120번째 날(index=119)까지 평탄, index=120에서 29,000으로 하락
        closes[120] = 29_000.0
        # index=121에서 35,000으로 급등 (미래 데이터)
        closes[121:] = 35_000.0
        bench_df = _make_ohlcv_df(dates, closes)

        # 119일만 있을 때(< 120) -> False
        assert is_bear_regime(bench_df, dates[118].date(), 120) is False
        # 120일 모두 30,000 -> close == mean -> False
        assert is_bear_regime(bench_df, dates[119].date(), 120) is False
        # index=120: close=29,000 < mean(~29,991.67) -> True (index=121 급등은 미반영)
        assert is_bear_regime(bench_df, dates[120].date(), 120) is True
        # index=121: close=35,000 > mean -> False
        assert is_bear_regime(bench_df, dates[121].date(), 120) is False


class TestStockTargets:
    """분기 주식 선정(양수 필터·순위 버퍼·상한 워터필링) 테스트."""

    def test_positive_filter_buffer_rank_and_waterfill_cap(self) -> None:
        """양수 필터, buffer_rank=25 유지, top_k=15, 단일 상한 8%, 총합 60%를 검증한다."""
        dates = pd.bdate_range("2021-01-04", periods=70)
        rng = np.random.default_rng(123)
        stock_prices: dict[str, pd.DataFrame] = {}
        scores: dict[str, float] = {}

        # 30개 양수 종목 (S01=30.0 ... S30=1.0) + 음수 종목 2개
        for i in range(1, 31):
            code = f"S{i:02d}"
            scores[code] = float(31 - i)
            # S01은 매우 낮은 변동성으로 상한(8%)에 걸리도록 유도
            vol = 0.001 if i == 1 else 0.02
            rets = rng.normal(0.0, vol, size=69)
            stock_prices[code] = _make_ohlcv_df(dates, _price_path_from_returns(10_000.0, rets))
        scores["NEG1"] = -1.5
        scores["ZERO1"] = 0.0

        # 기존 보유주: S20(순위 20 <= 25 유지 대상), S26(순위 26 > 25 탈락 대상)
        held = {"S20", "S26"}
        cfg = H009EngineConfig()
        targets = select_h009_stock_targets(scores, held, stock_prices, dates[-1].date(), cfg)

        assert len(targets) == 15
        assert "S20" in targets
        assert "S26" not in targets
        assert "NEG1" not in targets
        assert "ZERO1" not in targets
        # S01..S14 + S20 = 15종목 (S15는 S20 유지로 밀림)
        assert "S15" not in targets
        assert max(targets.values()) <= cfg.max_stock_weight + 1e-12
        assert targets["S01"] == pytest.approx(cfg.max_stock_weight, abs=1e-9)
        assert sum(targets.values()) == pytest.approx(cfg.equity_budget, abs=1e-9)

    def test_few_positive_stocks_respects_single_cap_and_empty_scores(self) -> None:
        """양수 종목이 적으면 종목당 8% 상한으로 총합이 60% 미만이며, 0개면 빈 딕셔너리다."""
        dates = pd.bdate_range("2021-01-04", periods=70)
        cfg = H009EngineConfig()
        assert (
            select_h009_stock_targets({"A": -0.5, "B": 0.0}, set(), {}, dates[-1].date(), cfg) == {}
        )

        few_targets = select_h009_stock_targets(
            {"A": 2.0, "B": 1.5, "C": 1.0},
            set(),
            {},
            dates[-1].date(),
            cfg,
        )
        assert len(few_targets) == 3
        for w in few_targets.values():
            assert w == pytest.approx(0.08, abs=1e-9)
        assert sum(few_targets.values()) == pytest.approx(0.24, abs=1e-9)


class TestEtfTargets:
    """레짐 조건부 114800 헤지 및 130730 스윕 목표 비중 테스트."""

    def test_bull_bear_and_unhedged_modes(self) -> None:
        """상승장·하락장(비캡/캡)·비헤지 모드별 (w_inv, w_cash) 산출을 검증한다."""
        rng = np.random.default_rng(99)
        dates = pd.bdate_range("2021-01-04", periods=130)
        bench_r = rng.normal(0.0, 0.01, size=129)
        # 전반부 상승, 마지막 날 급락으로 Bear 생성
        bench_prices = _price_path_from_returns(30_000.0, bench_r)
        bull_prices = bench_prices.copy()
        bull_prices[-1] = float(np.mean(bull_prices[-120:])) * 1.05
        bear_prices = bench_prices.copy()
        bear_prices[-1] = float(np.mean(bear_prices[-120:])) * 0.90

        bull_df = _make_ohlcv_df(dates, bull_prices)
        bear_df = _make_ohlcv_df(dates, bear_prices)

        # beta ~= 0.5 저베타 종목과 beta ~= 1.5 고베타 종목
        bear_r = pd.Series(bear_prices).pct_change().dropna().to_numpy(dtype=float)
        low_beta_df = _make_ohlcv_df(dates, _price_path_from_returns(10_000.0, 0.5 * bear_r))
        high_beta_df = _make_ohlcv_df(dates, _price_path_from_returns(10_000.0, 1.5 * bear_r))
        prices = {"LOW": low_beta_df, "HIGH": high_beta_df}

        as_of = dates[-1].date()
        cfg = H009EngineConfig()

        # 1. Bull: w_inv == 0.0, w_cash == 0.40
        w_inv_bull, w_cash_bull = compute_h009_etf_targets(
            {"LOW": 0.60},
            prices,
            bull_df,
            as_of,
            cfg,
        )
        assert w_inv_bull == 0.0
        assert w_cash_bull == pytest.approx(0.40, abs=1e-9)

        # 2. Bear (port_beta = 0.60 * 0.5 = 0.30 < avail 0.40) -> w_inv == 0.30, w_cash == 0.10
        w_inv_low, w_cash_low = compute_h009_etf_targets({"LOW": 0.60}, prices, bear_df, as_of, cfg)
        assert w_inv_low == pytest.approx(0.30, abs=1e-3)
        assert w_cash_low == pytest.approx(0.10, abs=1e-3)

        # 3. Bear (port_beta = 0.90 > avail 0.40) -> w_inv capped at 0.40, w_cash == 0.0
        w_inv_hi, w_cash_hi = compute_h009_etf_targets({"HIGH": 0.60}, prices, bear_df, as_of, cfg)
        assert w_inv_hi == pytest.approx(0.40, abs=1e-9)
        assert w_cash_hi == pytest.approx(0.0, abs=1e-9)

        # 4. enable_bear_hedge=False -> Bear에서도 w_inv == 0.0
        cfg_no_hedge = H009EngineConfig(enable_bear_hedge=False)
        w_inv_off, w_cash_off = compute_h009_etf_targets(
            {"HIGH": 0.60},
            prices,
            bear_df,
            as_of,
            cfg_no_hedge,
        )
        assert w_inv_off == 0.0
        assert w_cash_off == pytest.approx(0.40, abs=1e-9)


class TestRunH009Backtest:
    """H-009 백테스트 체결·세금·가드·2단계 리밸런싱 통합 테스트."""

    def test_intra_quarter_bear_switch_zero_stock_sells(self) -> None:
        """분기 내 20일 헤지 전환 시 개별주 매도 0건, 114800/130730 ETF만 0% 세율로 교체된다."""
        # 120일 예열 + 45일 백테스트 구간 (stock_rebal=60, hedge_rebal=20)
        total_days = 165
        dates = pd.bdate_range("2022-01-03", periods=total_days)
        eval_days = [d.date() for d in dates[120:]]

        # 벤치마크: day_idx=0(index=120)에는 상승장, day_idx=20(index=140)에는 하락장 전환
        bench_closes = np.full(total_days, 30_000.0)
        bench_closes[120:140] = 31_000.0  # Bull
        bench_closes[140:] = 27_000.0  # Bear (< SMA120)
        bench_df = _make_ohlcv_df(dates, bench_closes)

        stock_df = _make_ohlcv_df(dates, np.full(total_days, 10_000.0))
        inv_df = _make_ohlcv_df(dates, np.full(total_days, 5_000.0))
        cash_df = _make_ohlcv_df(dates, np.full(total_days, 100_000.0))

        scores_by_day = {eval_days[0]: {"005930": 2.0}}
        cfg = H009EngineConfig(
            top_k=1,
            buffer_rank=2,
            equity_budget=0.60,
            max_stock_weight=0.60,
            stock_rebalance_days=60,
            hedge_rebalance_days=20,
            regime_ma_days=120,
        )

        out = run_h009_backtest(
            {"005930": stock_df},
            {},
            inv_df,
            cash_df,
            bench_df,
            eval_days,
            cfg,
            scores_by_day=scores_by_day,
        )

        assert out.diagnostics["stock_rebalance_count"] == 1
        assert out.diagnostics["hedge_rebalance_count"] == 2  # day_idx=20, 40
        assert out.diagnostics["bear_regime_checks"] == 3

        # 최종일(eval_days[-1]) 청산 전까지 개별주 매도 거래가 단 1건도 없어야 한다.
        mid_stock_sells = [
            t for t in out.trades if t.code == "005930" and t.exit_date < eval_days[-1]
        ]
        assert mid_stock_sells == []

        # day_idx=20 신호 -> day_idx=21 시가에 130730 매도(조달) + 114800 매수 발생
        hedge_exec_day = eval_days[21]
        cash_sell_on_hedge = [
            t for t in out.trades if t.code == "130730" and t.exit_date == hedge_exec_day
        ]
        assert len(cash_sell_on_hedge) == 1
        # ETF 매도세 0% 검증
        etf_cost = CostModel(
            commission_rate=cfg.commission_rate,
            tax_rate_sell=0.0,
            slippage_rate=cfg.slippage_rate,
        )
        assert cash_sell_on_hedge[0].exit_price == etf_cost.sell_cost(100_000)

        # 114800 보유 후 최종일 청산 기록 존재
        inv_trades = [t for t in out.trades if t.code == "114800"]
        assert len(inv_trades) >= 1
        assert inv_trades[0].entry_date == hedge_exec_day

    def test_statutory_stock_sell_tax_and_cost_multiplier(self) -> None:
        """개별주 매도는 연도별 법정 거래세를 납부하며 cost_multiplier는 세율을 배수하지 않는다."""
        dates = pd.bdate_range("2022-06-01", periods=10)
        eval_days = [d.date() for d in dates]
        flat = np.full(len(dates), 100_000.0)
        stock_df = _make_ohlcv_df(dates, flat)
        etf_df = _make_ohlcv_df(dates, flat)

        scores_by_day = {eval_days[0]: {"005930": 3.0}}
        cfg_2x = H009EngineConfig(
            top_k=1,
            buffer_rank=1,
            equity_budget=0.60,
            max_stock_weight=0.60,
            stock_rebalance_days=60,
            hedge_rebalance_days=60,
            cost_multiplier=2.0,
            enable_bear_hedge=False,
        )

        out = run_h009_backtest(
            {"005930": stock_df},
            {},
            etf_df,
            etf_df,
            etf_df,
            eval_days,
            cfg_2x,
            scores_by_day=scores_by_day,
        )

        stock_trades = [t for t in out.trades if t.code == "005930"]
        assert len(stock_trades) == 1
        expected_cost = CostModel(
            commission_rate=cfg_2x.commission_rate * 2.0,
            tax_rate_sell=get_sell_tax_rate(2022, is_etf=False),
            slippage_rate=cfg_2x.slippage_rate * 2.0,
        )
        assert stock_trades[0].exit_price == expected_cost.sell_cost(100_000)

    def test_limit_up_skip_and_halted_deferred_sell(self) -> None:
        """시가 상한가 매수는 스킵되고, 거래정지 매도는 다음 거래일로 이연 체결된다."""
        dates = pd.bdate_range("2022-07-01", periods=8)
        eval_days = [d.date() for d in dates]
        flat = np.full(len(dates), 10_000.0)

        # LIMITUP: day 1 시가가 전일 종가 대비 +30% (상한가)
        lim_opens = flat.copy()
        lim_opens[1] = 13_000.0
        lim_df = _make_ohlcv_df(dates, flat, opens=lim_opens)

        # HALTED: day 0 진입 -> day 3 리밸런싱 탈락 -> day 4 거래정지(open=NaN) -> day 5 이연 매도
        halt_opens = flat.copy()
        halt_opens[4] = np.nan
        halt_closes = flat.copy()
        halt_closes[4] = np.nan
        halt_df = _make_ohlcv_df(dates, halt_closes, opens=halt_opens)

        etf_df = _make_ohlcv_df(dates, flat)
        scores_by_day = {
            eval_days[0]: {"LIMITUP": 5.0, "HALTED": 4.0},
            eval_days[3]: {},  # 전량 탈락 신호 -> day 4 매도 시도, 정지로 day 5 이연
        }
        cfg = H009EngineConfig(
            top_k=2,
            buffer_rank=2,
            equity_budget=0.60,
            max_stock_weight=0.30,
            stock_rebalance_days=3,
            hedge_rebalance_days=3,
            enable_bear_hedge=False,
        )

        out = run_h009_backtest(
            {"LIMITUP": lim_df, "HALTED": halt_df},
            {},
            etf_df,
            etf_df,
            etf_df,
            eval_days,
            cfg,
            scores_by_day=scores_by_day,
        )

        assert out.diagnostics["skipped_limit_up"] >= 1
        assert out.diagnostics["skipped_halted"] >= 1
        assert not any(t.code == "LIMITUP" for t in out.trades)
        halted_trades = [t for t in out.trades if t.code == "HALTED"]
        assert len(halted_trades) == 1
        assert halted_trades[0].exit_date == eval_days[5]

    def test_scores_by_day_determinism_and_cache_helper(self) -> None:
        """동일 scores_by_day 재실행은 완벽히 결정론적이며 가격 캐시 헬퍼가 정규화를 보장한다."""
        dates = pd.bdate_range("2022-08-01", periods=15)
        eval_days = [d.date() for d in dates]
        # 비정렬 문자열 인덱스 프레임도 build_normalized_price_cache가 정규화한다
        raw_df = pd.DataFrame(
            {
                "open": [10_000.0] * len(dates),
                "close": [10_000.0 + i * 100.0 for i in range(len(dates))],
                "volume": [500_000.0] * len(dates),
            },
            index=[d.strftime("%Y-%m-%d") for d in reversed(dates)],
        )
        cache = build_normalized_price_cache({"A": raw_df})
        assert isinstance(cache["A"].index, pd.DatetimeIndex)
        assert cache["A"].index.is_monotonic_increasing

        etf_df = _make_ohlcv_df(dates, np.full(len(dates), 10_000.0))
        scores = {eval_days[0]: {"A": 2.5}}
        cfg = H009EngineConfig(
            top_k=1,
            buffer_rank=1,
            stock_rebalance_days=10,
            hedge_rebalance_days=5,
            enable_bear_hedge=False,
        )

        out1 = run_h009_backtest(
            {"A": raw_df},
            {},
            etf_df,
            etf_df,
            etf_df,
            eval_days,
            cfg,
            scores_by_day=scores,
        )
        out2 = run_h009_backtest(
            {"A": raw_df},
            {},
            etf_df,
            etf_df,
            etf_df,
            eval_days,
            cfg,
            scores_by_day=scores,
        )
        assert out1.equity_curve.equals(out2.equity_curve)
        assert out1.trades == out2.trades
        assert out1.summary == out2.summary
