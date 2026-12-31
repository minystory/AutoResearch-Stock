"""Stage 7 2-Zone 청산(Zone 1 손실 방어 vs Zone 2 이익 회수) 단위 테스트 (CCI 미사용)."""

# ruff: noqa: DTZ001

from __future__ import annotations

from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from trading_engine.features.engine import FeatureEngine
from trading_engine.strategy.cci_tuned import create_strategy_for_definition
from trading_engine.strategy.context import StrategyContext
from trading_engine.strategy.trend_exit import TrendExitParameters, TrendTrailingExitPolicy
from trading_engine.strategy_def.loader import strategy_definition_from_dict


def _ohlcv(n: int = 80) -> pd.DataFrame:
    dates = pd.bdate_range("2023-01-02", periods=n)
    return pd.DataFrame(
        {
            "timestamp": dates,
            "symbol": ["005930"] * n,
            "open": np.full(n, 50_000.0),
            "high": np.full(n, 51_000.0),
            "low": np.full(n, 49_000.0),
            "close": np.full(n, 50_000.0),
            "volume": np.full(n, 100_000.0),
        }
    )


def test_feature_engine_prev_low_10_15_20_are_causal() -> None:
    """prev_low_10/15/20은 당일 저점을 제외한 직전 N봉 최저가여야 한다."""
    df = _ohlcv(80)
    df.loc[79, "low"] = 10_000.0  # 당일 급락 저점이 prev_low에 섞이면 안 됨
    df.loc[75, "low"] = 47_000.0  # 10일 창 내
    df.loc[66, "low"] = 45_000.0  # 15일 창 내, 10일 창 외
    df.loc[61, "low"] = 43_000.0  # 20일 창 내, 15일 창 외

    fe = FeatureEngine()
    full = fe.compute(df)
    assert full["prev_low_10"].iloc[79] == pytest.approx(47_000.0)
    assert full["prev_low_15"].iloc[79] == pytest.approx(45_000.0)
    assert full["prev_low_20"].iloc[79] == pytest.approx(43_000.0)

    partial = fe.compute(df.iloc[:75])
    pd.testing.assert_series_equal(full["prev_low_15"].iloc[:75], partial["prev_low_15"])

    latest = fe.compute_latest(df, "005930")
    assert latest.prev_low_10 == pytest.approx(47_000.0)
    assert latest.prev_low_15 == pytest.approx(45_000.0)
    assert latest.prev_low_20 == pytest.approx(43_000.0)


def test_zone1_loss_defense_atr_cap_dist_day_and_stale_without_cci() -> None:
    """Zone 1은 CCI/MA20 없이 ATR·꼬리캡·Distribution-Day·정체시간손절만 작동한다."""
    t0 = datetime(2023, 5, 2)
    policy = TrendTrailingExitPolicy(
        TrendExitParameters(
            atr_stop_mult=2.5,
            min_stop_pct=0.02,
            max_stop_loss_pct=0.15,
            use_dist_day_stop=True,
            dist_day_body_max=-0.025,
            dist_day_rvol_min=2.0,
            dist_day_clv_max=0.25,
            stale_time_stop_bars=15,
            profit_activate_pct=0.04,
            profit_lock_pct=0.008,
            exit_channel_bars=15,
            trail_atr_mult=None,
        )
    )

    # 1) 진입 당일(bars=0): 대량음봉이어도 dist_day_stop 미발동, 손절폭(2.5*0.03=7.5%) 이내 홀드
    d0 = policy.evaluate(
        StrategyContext(
            timestamp=t0,
            symbol="005930",
            position_held=True,
            bars_since_entry=0,
            entry_price=10_000.0,
            current_price=9_700.0,
            entry_timestamp=t0,
            features={
                "entry_atr_pct": 0.03,
                "body_pct": -0.04,
                "rvol_med_20": 3.0,
                "close_position": 0.1,
            },
        )
    )
    assert d0.should_exit is False
    st0 = policy.get_trail_state("005930")
    assert st0 is not None and st0[3] is None  # Zone 1: trail_level is None

    # 2) 저거래량 음봉(rvol=0.9)은 dist_day_stop 미발동 -> 정상 흔들림 보호
    d1 = policy.evaluate(
        StrategyContext(
            timestamp=t0 + timedelta(days=1),
            symbol="005930",
            position_held=True,
            bars_since_entry=1,
            entry_price=10_000.0,
            current_price=9_600.0,
            entry_timestamp=t0,
            features={
                "entry_atr_pct": 0.03,
                "body_pct": -0.04,
                "rvol_med_20": 0.9,
                "close_position": 0.1,
            },
        )
    )
    assert d1.should_exit is False

    # 3) bars>=1 + 손실상태 + 장대음봉 + 대량거래 + 저가마감 -> dist_day_stop 즉시 발동
    d2 = policy.evaluate(
        StrategyContext(
            timestamp=t0 + timedelta(days=2),
            symbol="005930",
            position_held=True,
            bars_since_entry=2,
            entry_price=10_000.0,
            current_price=9_650.0,
            entry_timestamp=t0,
            features={
                "entry_atr_pct": 0.03,
                "body_pct": -0.03,
                "rvol_med_20": 2.4,
                "close_position": 0.15,
            },
        )
    )
    assert d2.should_exit is True
    assert d2.reason.startswith("dist_day_stop:")

    # 4) P0-11: 정체 시간손절은 손실·무수익(<=+0.8%)만 15일차 정리, 수익권(>0.8%)은 25일까지 유예
    d_stale_loss = policy.evaluate(
        StrategyContext(
            timestamp=t0 + timedelta(days=15),
            symbol="005930",
            position_held=True,
            bars_since_entry=15,
            entry_price=10_000.0,
            current_price=10_050.0,  # +0.5% <= +0.8% -> 손실/무수익 정체 청산
            entry_timestamp=t0,
            features={"entry_atr_pct": 0.03, "body_pct": 0.0, "rvol_med_20": 1.0},
        )
    )
    assert d_stale_loss.should_exit is True
    assert d_stale_loss.reason.startswith("stale_loss_time_stop:")

    # 별도 종목: +2.0% 수익권(0.8% < +2.0% < +5% 활성)은 15일차에도 유지,
    # +0.3% 바닥 이탈 또는 25일차 정리
    d_stale_prof_hold = policy.evaluate(
        StrategyContext(
            timestamp=t0 + timedelta(days=15),
            symbol="035420",
            position_held=True,
            bars_since_entry=15,
            entry_price=10_000.0,
            current_price=10_200.0,
            entry_timestamp=t0,
            features={"entry_atr_pct": 0.03, "body_pct": 0.0, "rvol_med_20": 1.0},
        )
    )
    assert d_stale_prof_hold.should_exit is False

    d_stale_prof_end = policy.evaluate(
        StrategyContext(
            timestamp=t0 + timedelta(days=25),
            symbol="035420",
            position_held=True,
            bars_since_entry=25,
            entry_price=10_000.0,
            current_price=10_200.0,
            entry_timestamp=t0,
            features={"entry_atr_pct": 0.03, "body_pct": 0.0, "rvol_med_20": 1.0},
        )
    )
    assert d_stale_prof_end.should_exit is True
    assert d_stale_prof_end.reason.startswith("stale_profit_time_stop:")

    # 5) StepHalf: MFE >= 1.2*ATR(3.6%) 달성 시 손절선이 -2.5*ATR(-7.5%) -> -1.0*ATR(-3.0%) 상향
    d_step_arm = policy.evaluate(
        StrategyContext(
            timestamp=t0 + timedelta(days=1),
            symbol="051910",
            position_held=True,
            bars_since_entry=1,
            entry_price=10_000.0,
            current_price=10_400.0,  # +4.0% >= 1.2*3%=3.6% (act 5% 미만)
            entry_timestamp=t0,
            features={"entry_atr_pct": 0.03, "body_pct": 0.01, "rvol_med_20": 1.0},
        )
    )
    assert d_step_arm.should_exit is False
    d_step_hit = policy.evaluate(
        StrategyContext(
            timestamp=t0 + timedelta(days=2),
            symbol="051910",
            position_held=True,
            bars_since_entry=2,
            entry_price=10_000.0,
            current_price=9_680.0,  # -3.2% <= -1.0*ATR(-3.0%) (기존 -7.5% 전 방어)
            entry_timestamp=t0,
            features={"entry_atr_pct": 0.03, "body_pct": -0.01, "rvol_med_20": 1.0},
        )
    )
    assert d_step_hit.should_exit is True
    assert d_step_hit.reason.startswith("step_atr_stop:")

    d_hard = policy.evaluate(
        StrategyContext(
            timestamp=t0,
            symbol="000660",
            position_held=True,
            bars_since_entry=0,
            entry_price=10_000.0,
            current_price=8_450.0,  # -15.5% <= -15% 캡 (2.5*0.08=20%보다 15%가 우선)
            entry_timestamp=t0,
            features={"entry_atr_pct": 0.08},
        )
    )
    assert d_hard.should_exit is True
    assert d_hard.reason.startswith("hard_stop:")


def test_zone2_profit_capture_dual_donchian_and_supertrend() -> None:
    """Zone 2는 Donchian 10 AND SuperTrend 2.5xATR 동시 이탈 시 추세 청산하고 +2% 플로어 보장."""
    t0 = datetime(2023, 5, 2)
    policy = TrendTrailingExitPolicy()

    # +6% 상승(10,600) -> Zone 2 활성화 (+2% 플로어 = 10,200)
    # hl2=10,600, atr=0.03 -> supertrend=10,600 - 2.5*0.03*10,600 = 9,805
    d_up = policy.evaluate(
        StrategyContext(
            timestamp=t0 + timedelta(days=20),
            symbol="005930",
            position_held=True,
            bars_since_entry=20,
            entry_price=10_000.0,
            current_price=10_600.0,
            entry_timestamp=t0,
            features={
                "entry_atr_pct": 0.03,
                "atr_pct": 0.03,
                "hl2": 10_600.0,
                "prev_low_10": 10_500.0,
            },
        )
    )
    assert d_up.should_exit is False
    st = policy.get_trail_state("005930")
    assert st is not None and st[3] == pytest.approx(10_200.0)

    # Donchian(10,500)만 소폭 하회(10,400)했으나 SuperTrend(9,805) 미이탈
    # & 플로어(10,200) 상회 -> HOLD
    d_single_dip = policy.evaluate(
        StrategyContext(
            timestamp=t0 + timedelta(days=21),
            symbol="005930",
            position_held=True,
            bars_since_entry=21,
            entry_price=10_000.0,
            current_price=10_400.0,
            entry_timestamp=t0,
            features={
                "entry_atr_pct": 0.03,
                "atr_pct": 0.03,
                "hl2": 10_400.0,
                "prev_low_10": 10_500.0,
            },
        )
    )
    assert d_single_dip.should_exit is False

    # 플로어(+2%=10,200) 이상이더라도 Donchian(10,900)과 SuperTrend(10,550) 동시 이탈 -> 청산
    d_up2 = policy.evaluate(
        StrategyContext(
            timestamp=t0 + timedelta(days=22),
            symbol="005930",
            position_held=True,
            bars_since_entry=22,
            entry_price=10_000.0,
            current_price=11_500.0,  # st_band = 11,500 - 2.5*0.03*11,500 = 10,637.5
            entry_timestamp=t0,
            features={
                "entry_atr_pct": 0.03,
                "atr_pct": 0.03,
                "hl2": 11_500.0,
                "prev_low_10": 10_900.0,
            },
        )
    )
    assert d_up2.should_exit is False

    d_dual = policy.evaluate(
        StrategyContext(
            timestamp=t0 + timedelta(days=23),
            symbol="005930",
            position_held=True,
            bars_since_entry=23,
            entry_price=10_000.0,
            current_price=10_500.0,  # < prev_low_10(10,900) AND <= st_band(10,637.5)
            entry_timestamp=t0,
            features={
                "entry_atr_pct": 0.03,
                "atr_pct": 0.03,
                "hl2": 10_500.0,
                "prev_low_10": 10_900.0,
            },
        )
    )
    assert d_dual.should_exit is True
    assert d_dual.reason.startswith("dual_trend_exit_10:")


def test_orthogonal_exit_decouples_from_any_entry_kind() -> None:
    """진입 전략 종류와 무관하게 exit 섹션이 있으면 공통 TrendTrailingExitPolicy를 직교 연결."""
    for kind in ("breakout", "quality_uptrend_rebalance", "cci_tuned"):
        defn = strategy_definition_from_dict(
            {
                "strategy_id": f"stage7_{kind}",
                "strategy_kind": kind,
                "exit": {
                    "atr_stop_mult": 2.5,
                    "max_stop_loss_pct": 0.15,
                    "use_dist_day_stop": True,
                    "stale_time_stop_bars": 15,
                    "stale_profit_hold_bars": 25,
                    "step_stop_trigger_atr": 1.2,
                    "step_stop_target_atr": 1.0,
                    "profit_activate_pct": 0.05,
                    "profit_lock_pct": 0.02,
                    "supertrend_atr_mult": 2.5,
                    "exit_channel_bars": 10,
                },
            }
        )
        eng = create_strategy_for_definition(defn)
        assert isinstance(eng.exit_policy, TrendTrailingExitPolicy)

    # hl2 피처도 FeatureEngine에 인과적으로 존재해야 한다
    df = _ohlcv(80)
    full = FeatureEngine().compute(df)
    assert full["hl2"].iloc[79] == pytest.approx(50_000.0)


def test_effective_atr_stop_mult_uses_exit_section_for_mechanical_strategies() -> None:
    """기계적 청산 활성화 시 사이징 ATR 손절 배수도 exit.atr_stop_mult를 따라야 한다."""
    from trading_engine.strategy_def.loader import (  # noqa: PLC0415
        resolve_effective_atr_stop_mult,
    )

    mech_defn = strategy_definition_from_dict(
        {
            "strategy_id": "mech_sizing_atr",
            "strategy_kind": "cci_tuned",
            "cci_tuning": {"atr_stop_mult": 1.5},
            "exit": {"atr_stop_mult": 3.0},
        }
    )
    legacy_defn = strategy_definition_from_dict(
        {
            "strategy_id": "legacy_sizing_atr",
            "strategy_kind": "cci_tuned",
            "cci_tuning": {"atr_stop_mult": 1.5},
        }
    )
    assert resolve_effective_atr_stop_mult(mech_defn) == pytest.approx(3.0)
    assert resolve_effective_atr_stop_mult(legacy_defn) == pytest.approx(1.5)


def test_trend_exit_ignores_nonpositive_current_price() -> None:
    """거래정지·결측 0원 종가 유입 시 오발동 청산 없이 보류(fail-safe)한다."""
    t0 = datetime(2023, 5, 2)
    policy = TrendTrailingExitPolicy()
    # 먼저 정상 +6% 상승으로 Zone 2 트레일 래치를 활성화
    policy.evaluate(
        StrategyContext(
            timestamp=t0 + timedelta(days=5),
            symbol="005930",
            position_held=True,
            bars_since_entry=5,
            entry_price=10_000.0,
            current_price=10_600.0,
            entry_timestamp=t0,
            features={"entry_atr_pct": 0.03, "atr_pct": 0.03},
        )
    )
    dec_zero = policy.evaluate(
        StrategyContext(
            timestamp=t0 + timedelta(days=6),
            symbol="005930",
            position_held=True,
            bars_since_entry=6,
            entry_price=10_000.0,
            current_price=0.0,
            entry_timestamp=t0,
            features={"entry_atr_pct": 0.03, "atr_pct": 0.03},
        )
    )
    assert dec_zero.should_exit is False
    assert dec_zero.reason == "invalid_nonpositive_price"


def test_trend_exit_ignores_nan_and_inf_current_price() -> None:
    """NaN/Inf 비정상 가격 유입 시에도 오발동 청산 없이 보류(fail-safe)한다."""
    t0 = datetime(2023, 5, 2)
    policy = TrendTrailingExitPolicy()
    for bad_px in (float("nan"), float("inf"), float("-inf")):
        dec = policy.evaluate(
            StrategyContext(
                timestamp=t0 + timedelta(days=1),
                symbol="005930",
                position_held=True,
                bars_since_entry=1,
                entry_price=10_000.0,
                current_price=bad_px,
                entry_timestamp=t0,
                features={"entry_atr_pct": 0.03, "atr_pct": 0.03},
            )
        )
        assert dec.should_exit is False
        assert dec.reason == "invalid_nonpositive_price"


@pytest.mark.parametrize(
    ("pnl_pct", "bars", "expected_exit", "expected_prefix"),
    [
        # Zone 1 (pnl_pct <= stale_profit_min_pnl=0.008): 15일차 즉시 정체 손절
        (0.0029, 15, True, "stale_loss_time_stop"),
        (0.0030, 15, True, "stale_loss_time_stop"),
        (0.0050, 15, True, "stale_loss_time_stop"),
        (0.0079, 15, True, "stale_loss_time_stop"),
        (0.0080, 15, True, "stale_loss_time_stop"),
        # Zone 2 초기 수익권 (0.008 < pnl_pct < 0.05): 15일차 유예, 25일차 정체 회수
        (0.0081, 15, False, "holding_initial_profit"),
        (0.0081, 25, True, "stale_profit_time_stop"),
        (0.0200, 15, False, "holding_initial_profit"),
        (0.0200, 25, True, "stale_profit_time_stop"),
    ],
)
def test_zone1_zone2_boundary_mutually_exclusive_at_15_and_25_bars(
    pnl_pct: float,
    bars: int,
    expected_exit: bool,
    expected_prefix: str,
) -> None:
    """Zone 1(<= +0.8%)과 Zone 2(> +0.8%)가 15/25일 경계에서 완전 비중첩으로 분기한다."""
    t0 = datetime(2023, 5, 2)
    policy = TrendTrailingExitPolicy(
        TrendExitParameters(
            stale_time_stop_bars=15,
            stale_profit_hold_bars=25,
            stale_profit_min_pnl=0.008,
            stale_profit_floor=0.003,
            profit_activate_pct=0.05,
            profit_lock_pct=0.02,
            use_dist_day_stop=False,
        )
    )
    entry_px = 10_000.0
    cur_px = round(entry_px * (1.0 + pnl_pct), 4)
    dec = policy.evaluate(
        StrategyContext(
            timestamp=t0 + timedelta(days=bars),
            symbol="005930",
            position_held=True,
            bars_since_entry=bars,
            entry_price=entry_px,
            current_price=cur_px,
            entry_timestamp=t0,
            features={"entry_atr_pct": 0.03, "atr_pct": 0.03},
        )
    )
    assert dec.should_exit is expected_exit
    assert dec.reason.startswith(expected_prefix)
