"""H-015 ZLR(Zero Line Reject) ETF 전략 핵심 설정·비용·지표·신호 모듈.

사전 등록 명세(H-015)의 동결 상수, 설정·비용 데이터클래스, 인과적 지표 계산
및 진입 신호 필터링 순수 함수를 제공한다.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import numpy as np
import pandas as pd

from src.research.zlr_signals import classic_cci, zlr_entry_bars

# 포트폴리오 초기 자본 및 슬롯/거래비용 상수(동결).
CAPITAL = 50_000_000
COMMISSION = 0.00015
SLIPPAGE = 0.002

# 유동성·예열·재진입 락아웃 상수(동결).
ADTV_WINDOW = 20
ADTV_FLOOR = 2_000_000_000.0
WARMUP_BARS = 30
REENTRY_LOCKOUT = 5

# 플라시보·OOS·Stage 1/2 게이트 및 WFO 상수(동결).
PLACEBO_SEEDS = (7, 17, 29, 43, 59)
OOS_CUTOFF = date(2024, 1, 1)
MIN_SHARPE = 0.5
MAX_ABS_MDD_PCT = 20.0
MIN_TRADES = 30
MIN_ALPHA_T_STAT = 2.0
MIN_WFO_STAGE1 = 0.5
STAGE2_MIN_DSR = 0.95
STAGE2_MIN_WFO_RATIO = 5.0 / 8.0
STAGE2_MIN_WFO_BLOCKS = 8
BLOCK_DAYS = 126
PURGE_DAYS = 5
FIXED_HORIZONS = (1, 3, 5, 10, 20)

PRICE_COLUMNS = ("open", "high", "low", "close", "volume")


@dataclass(frozen=True, slots=True)
class H015Config:
    """H-015 ZLR 전략 하이퍼파라미터 설정(동결 기본값)."""

    cci_period: int = 9
    trend_level: float = 100.0
    hook_max: float = 150.0
    trend_window: int = 20
    sustain_window: int = 6
    min_position: int = 25
    max_hold_days: int = 20
    reentry_lockout: int = 5


DEFAULT_CONFIG = H015Config()

# 사전 등록된 지터 4종 설정.
JITTER_CONFIGS: tuple[H015Config, ...] = (
    H015Config(cci_period=10),
    H015Config(trend_level=110.0),
    H015Config(sustain_window=5),
    H015Config(max_hold_days=15),
)


@dataclass(frozen=True, slots=True)
class H015Cost:
    """ETF 왕복 거래비용 모델(매도세 0, 수수료+슬리피지 반영 정수 체결가)."""

    commission: float = COMMISSION
    slippage: float = SLIPPAGE

    def buy_price(self, price: int) -> int:
        """매수 호가 기준 수수료·슬리피지를 가산한 체결가를 반환한다."""
        return int(price * (1.0 + self.commission + self.slippage))

    def sell_price(self, price: int) -> int:
        """매도 호가 기준 수수료·슬리피지를 차감한 체결가를 반환한다(ETF 매도세 0)."""
        return int(price * (1.0 - self.commission - self.slippage))


def compute_indicators(frame: pd.DataFrame, cfg: H015Config = DEFAULT_CONFIG) -> pd.DataFrame:
    """OHLCV 일봉에 인과적 지표(CCI, ADTV20, 거래가능, 원시 ZLR 신호)를 계산해 붙인다.

    모든 지표와 신호는 현재 봉까지의 과거 데이터만 참조한다(미래참조 0).

    Args:
        frame: ``open``, ``high``, ``low``, ``close``, ``volume`` 컬럼을 포함한 일봉 DataFrame.
        cfg: ZLR 및 CCI 파라미터 설정. 기본값은 동결 설정(:data:`DEFAULT_CONFIG`).

    Returns:
        입력 인덱스와 기존 컬럼(OHLCV는 float 강제)을 보존하고 ``cci9``, ``adtv20``,
        ``tradable``(bool), ``signal_raw``(bool) 컬럼을 추가한 DataFrame 복사본.
    """
    out = frame.copy()
    for column in PRICE_COLUMNS:
        out[column] = pd.to_numeric(out[column], errors="coerce").astype(float)

    typical = (out["high"] + out["low"] + out["close"]) / 3.0
    cci9 = classic_cci(typical, cfg.cci_period)
    adtv20 = (out["close"] * out["volume"]).rolling(ADTV_WINDOW).mean()

    ohlc = out[["open", "high", "low", "close"]].to_numpy(dtype=float)
    finite_ohlc = pd.Series(np.isfinite(ohlc).all(axis=1), index=out.index, dtype=bool)
    tradable = (
        ((out["open"] > 0.0) & finite_ohlc & (out["volume"] > 0.0)).fillna(False).astype(bool)
    )

    zlr = zlr_entry_bars(
        cci9,
        trend_level=cfg.trend_level,
        hook_max=cfg.hook_max,
        trend_window=cfg.trend_window,
        sustain_window=cfg.sustain_window,
        min_position=cfg.min_position,
    )
    signal_raw = (zlr & (adtv20 >= ADTV_FLOOR) & tradable).fillna(False).astype(bool)

    out["cci9"] = cci9
    out["adtv20"] = adtv20
    out["tradable"] = tradable
    out["signal_raw"] = signal_raw
    return out


def compute_signal_series(
    frame: pd.DataFrame,
    cfg: H015Config,
    *,
    start: pd.Timestamp,
    end: pd.Timestamp,
) -> pd.Series:
    """주어진 기간 ``[start, end]`` 내 유효한 원시 ZLR 진입 신호 bool Series를 반환한다.

    Args:
        frame: OHLCV 일봉 DataFrame.
        cfg: 지터 평가 등을 포함한 H-015 전략 설정.
        start: 포함할 시작 타임스탬프(inclusive).
        end: 포함할 종료 타임스탬프(inclusive).

    Returns:
        ``frame.index``를 보존하는 bool Series. ``start <= index <= end`` 및
        ``signal_raw``가 모두 참인 봉만 True다.
    """
    ind = compute_indicators(frame, cfg)
    in_window = pd.Series((ind.index >= start) & (ind.index <= end), index=ind.index, dtype=bool)
    return (ind["signal_raw"] & in_window).fillna(False).astype(bool)
