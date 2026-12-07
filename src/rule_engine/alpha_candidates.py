"""이질적 알파 후보군: 일반화 단기 평균회귀(short_reversion).

상승 추세·유동성 필터를 통과한 종목의 단기 급락 과매도를 3~5일 보유로
회수한다. S-003의 단기 반전 원리를 다종목 단기 회전으로 일반화한 것으로,
추세추종 leg와 낮은 상관관계를 목표로 한다.
"""
from __future__ import annotations

import math
from bisect import bisect_right
from collections.abc import Mapping, Sequence
from datetime import date

import pandas as pd

from src.collector.investor_flow import PitFundamentalRecord
from src.indicators.technical import ma, rsi

MA_TREND_PERIOD = 120
MA_EXIT_PERIOD = 5
RSI_SHORT_PERIOD = 2
R5_LOOKBACK = 6
LIQUIDITY_LOOKBACK = 20
MIN_HISTORY_BARS = 120
MIN_ADTV_KRW = 5_000_000_000.0
TREND_MA_PERIOD = 20
MOMENTUM_RSI_PERIOD = 14
MOMENTUM_RSI_MAX = 70.0
FLOW_WINDOW = 5
MIN_ADTV_FLOOR = 1.0
RET_LOOKBACK = 60
VOL_LOOKBACK = 20
MIN_VOL_ANNUALIZED = 1e-6
SHORT_REVERSION_STOP_PCT = 0.05
SHORT_REVERSION_MAX_HOLD = 5


def _passes_filters(df: pd.DataFrame, min_adtv_krw: float) -> bool:
    """추세·유동성·거래정지 필터를 모두 통과하면 True."""
    if len(df) < MIN_HISTORY_BARS:
        return False
    recent = df.iloc[-LIQUIDITY_LOOKBACK:]
    if bool((recent["open"] <= 0).any()):
        return False
    if float(df["close"].iloc[-1]) <= float(ma(df, MA_TREND_PERIOD).iloc[-1]):
        return False
    adtv = float((df["close"] * df["volume"]).tail(LIQUIDITY_LOOKBACK).mean())
    return adtv >= min_adtv_krw


def score_short_reversion(
    df: pd.DataFrame, *, min_adtv_krw: float = MIN_ADTV_KRW
) -> float | None:
    """과매도 깊이(5일 낙폭 magnitude)를 돌려준다. 필터 탈락 시 None."""
    if not _passes_filters(df, min_adtv_krw):
        return None
    closes = df["close"]
    r5 = float(closes.iloc[-1] / closes.iloc[-R5_LOOKBACK] - 1.0)
    return -r5


def signal_short_reversion(
    df: pd.DataFrame, *, rsi2_max: float = 15.0, r5_max: float = -0.05
) -> str:
    """D일 종가 기준 진입 판정. 조건 충족 시 "BUY", 아니면 "HOLD"."""
    if not _passes_filters(df, MIN_ADTV_KRW):
        return "HOLD"
    closes = df["close"]
    if float(rsi(df, RSI_SHORT_PERIOD).iloc[-1]) >= rsi2_max:
        return "HOLD"
    r5 = float(closes.iloc[-1] / closes.iloc[-R5_LOOKBACK] - 1.0)
    if r5 > r5_max:
        return "HOLD"
    return "BUY"


def exit_short_reversion(
    entry_price: float,
    df: pd.DataFrame,
    bars_held: int,
    *,
    stop_loss_pct: float = SHORT_REVERSION_STOP_PCT,
    max_hold_bars: int = SHORT_REVERSION_MAX_HOLD,
) -> str:
    """청산 판정(우선순위: 손절 → MA5 회복 → 시간 청산)."""
    close = float(df["close"].iloc[-1])
    if close <= entry_price * (1.0 - stop_loss_pct):
        return "EXIT"
    if close > float(ma(df, MA_EXIT_PERIOD).iloc[-1]):
        return "EXIT"
    if bars_held >= max_hold_bars:
        return "EXIT"
    return "HOLD"


def score_risk_adj_momentum(
    df: pd.DataFrame, *, ret_lookback: int = RET_LOOKBACK, vol_lookback: int = VOL_LOOKBACK
) -> float | None:
    """위험조정 단면 모멘텀 스코어(60일 수익률 / 20일 변동성 연율).

    고베타 급락주를 페널티한다. 관측치 부족 시 None.
    """
    if len(df) < max(ret_lookback + 1, vol_lookback + 1):
        return None
    closes = df["close"]
    total_ret = float(closes.iloc[-1] / closes.iloc[-ret_lookback - 1] - 1.0)
    vol = float(closes.pct_change().tail(vol_lookback).std())
    return total_ret / max(vol * math.sqrt(252), MIN_VOL_ANNUALIZED)


def score_flow_drift(
    ohlcv: pd.DataFrame, flow: pd.DataFrame, *, window: int = FLOW_WINDOW
) -> float | None:
    """수급 강도 스코어(최근 순매수 합 / 20일 평균 거래대금).

    상승 추세(`close > MA(20)`)·과열 아님(`RSI(14) < 70`) 필터 탈락 시 None.
    """
    if len(ohlcv) < TREND_MA_PERIOD or len(flow) < window:
        return None
    if float(ohlcv["close"].iloc[-1]) <= float(ma(ohlcv, TREND_MA_PERIOD).iloc[-1]):
        return None
    if float(rsi(ohlcv, MOMENTUM_RSI_PERIOD).iloc[-1]) >= MOMENTUM_RSI_MAX:
        return None
    adtv20 = float((ohlcv["close"] * ohlcv["volume"]).tail(TREND_MA_PERIOD).mean())
    if "net_sum" in flow.columns:
        recent = flow["net_sum"]
    elif {"foreign_net", "inst_net"} <= set(flow.columns):
        recent = flow["foreign_net"] + flow["inst_net"]
    else:
        return None
    return float(recent.tail(window).sum()) / max(adtv20, MIN_ADTV_FLOOR)


PitRecordIndex = dict[str, tuple[list[date], list[PitFundamentalRecord]]]


def _record_passes_pit(
    known: PitFundamentalRecord | None,
    *,
    max_debt_ratio: float,
    require_known: bool,
) -> bool:
    """단일 최신 DART 공시 레코드가 PIT 재무 스크리닝 조건을 통과하는지 판정한다."""
    if known is None:
        return not require_known
    if require_known and (
        known.operating_income is None
        or not math.isfinite(known.operating_income)
        or known.debt_ratio is None
    ):
        return False
    if known.operating_income is not None and known.operating_income <= 0:
        return False
    if known.debt_ratio is None:
        return True
    return math.isfinite(known.debt_ratio) and 0.0 <= known.debt_ratio <= max_debt_ratio


def index_pit_records(records: Sequence[PitFundamentalRecord]) -> PitRecordIndex:
    """종목별 PIT 레코드를 공시일 오름차순으로 사전 인덱싱한다(이진 탐색용)."""
    grouped: dict[str, list[tuple[date, int, PitFundamentalRecord]]] = {}
    for seq_idx, record in enumerate(records):
        grouped.setdefault(record.code, []).append((record.available_date, seq_idx, record))
    indexed: PitRecordIndex = {}
    for code, entries in grouped.items():
        entries.sort(key=lambda item: (item[0], item[1]))
        dates = [item[0] for item in entries]
        ordered = [item[2] for item in entries]
        indexed[code] = (dates, ordered)
    return indexed


def filter_pit_fundamentals_indexed(
    codes: Sequence[str],
    indexed: Mapping[str, tuple[list[date], list[PitFundamentalRecord]]],
    asof: date,
    *,
    max_debt_ratio: float = 300.0,
    require_known: bool = False,
) -> set[str]:
    """사전 인덱싱된 DART PIT 레코드로 기준일(`<= asof`) 통과 종목 집합을 O(M log F)로 조회한다."""
    qualified: set[str] = set()
    for code in codes:
        bucket = indexed.get(code)
        known: PitFundamentalRecord | None = None
        if bucket is not None:
            dates, ordered = bucket
            pos = bisect_right(dates, asof) - 1
            if pos >= 0:
                known = ordered[pos]
        if _record_passes_pit(known, max_debt_ratio=max_debt_ratio, require_known=require_known):
            qualified.add(code)
    return qualified


def filter_pit_fundamentals(
    codes: Sequence[str],
    records: Sequence[PitFundamentalRecord],
    asof: date,
    *,
    max_debt_ratio: float = 300.0,
    require_known: bool = False,
) -> set[str]:
    """DART PIT 재무 스크리닝 통과 종목 집합을 돌려준다.

    종목별로 ``available_date <= asof``인 최신 공시 1건만 참조한다(룩어헤드 0).
    ``require_known=False``(기본값)에서는 미공시 종목을 통과시키고 영업적자·부채과다
    종목만 배제하며, ``require_known=True``에서는 최신 공시·영업이익(> 0)·부채비율
    (``0 <= debt_ratio <= max_debt_ratio``)이 모두 명시적으로 확인된 종목만 통과시킨다.
    """
    latest: dict[str, PitFundamentalRecord] = {}
    for record in records:
        if record.available_date <= asof:
            current: PitFundamentalRecord | None = latest.get(record.code)
            if current is None or record.available_date >= current.available_date:
                latest[record.code] = record
    return {
        code
        for code in codes
        if _record_passes_pit(
            latest.get(code), max_debt_ratio=max_debt_ratio, require_known=require_known
        )
    }
