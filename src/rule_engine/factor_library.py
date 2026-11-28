"""Strategy Discovery v2 — 사전 등록 팩터 패널 라이브러리.

모든 패널 빌더는 D일까지의 봉만 사용한다(룩어헤드 0). 유동성(ADTV20)
5억 원 미만·거래정지(open<=0) 종목은 NaN으로 마스킹한다. 단일 종목
시계열의 롤링 연산은 인과적이므로 미래 봉을 변형해도 과거 행은
바뀌지 않는다.
"""
from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date

import pandas as pd

from src.collector.investor_flow import PitFundamentalRecord

MIN_ADTV_KRW = 5_000_000_000.0
LIQUIDITY_LOOKBACK = 20
MOM_LOOKBACK = 126
MOM_SKIP = 21
LOW_VOL_LOOKBACK = 60
REV_LOOKBACK = 20
HIGH_LOOKBACK = 252
HIGH_MIN_BARS = 120
IDIO_LOOKBACK = 60
FLOW_WINDOW = 20
DEFAULT_MAX_DEBT_RATIO = 300.0
TRADING_DAYS_PER_YEAR = 252.0
ZSCORE_MIN_VALID = 2


@dataclass(frozen=True, slots=True)
class FactorSpec:
    """사전 등록 팩터의 식별자·방향·리밸런스 주기."""

    name: str
    expected_sign: int
    rebalance_days: int
    modality: str
    rationale: str


def _eligible_mask(df: pd.DataFrame) -> pd.Series:
    """ADTV20 ≥ 50억 원이고 최근 20봉에 거래정지가 없는지 판정한다."""
    if len(df) < LIQUIDITY_LOOKBACK:
        return pd.Series(False, index=df.index)
    traded_value = df["close"].astype(float) * df["volume"].astype(float)
    adtv20 = traded_value.rolling(
        LIQUIDITY_LOOKBACK, min_periods=LIQUIDITY_LOOKBACK
    ).mean()
    clean_bars = (
        (df["open"] > 0)
        .rolling(LIQUIDITY_LOOKBACK, min_periods=LIQUIDITY_LOOKBACK)
        .sum()
        >= LIQUIDITY_LOOKBACK
    )
    return (adtv20 >= MIN_ADTV_KRW) & clean_bars


def _assemble(
    prices: Mapping[str, pd.DataFrame],
    days: Sequence[date],
    compute: Callable[[str, pd.DataFrame], pd.Series | None],
) -> pd.DataFrame:
    """종목별 원시 시계열을 목표일 패널로 조립하고 유동성 마스크를 적용한다."""
    target = pd.DatetimeIndex([pd.Timestamp(day) for day in days])
    data: dict[str, pd.Series] = {}
    for code, df in prices.items():
        if df.empty:
            continue
        values = compute(code, df)
        if values is None:
            data[code] = pd.Series(float("nan"), index=target)
            continue
        numeric = pd.to_numeric(values, errors="coerce").reindex(df.index)
        mask = _eligible_mask(df)
        data[code] = numeric.where(mask).reindex(target)
    frame = pd.DataFrame(data, index=target)
    return frame.sort_index()


def panel_mom_6_1(
    prices: Mapping[str, pd.DataFrame], days: Sequence[date]
) -> pd.DataFrame:
    """6개월 모멘텀(최근 21거래일 제외) 패널."""

    def compute(_code: str, df: pd.DataFrame) -> pd.Series:
        close = df["close"].astype(float)
        return close.shift(MOM_SKIP) / close.shift(MOM_LOOKBACK) - 1.0

    return _assemble(prices, days, compute)


def panel_low_vol_60(
    prices: Mapping[str, pd.DataFrame], days: Sequence[date]
) -> pd.DataFrame:
    """60일 일수익률 표준편차의 음수(연율화) 패널."""

    def compute(_code: str, df: pd.DataFrame) -> pd.Series:
        returns = df["close"].astype(float).pct_change(fill_method=None)
        volatility = returns.rolling(
            LOW_VOL_LOOKBACK, min_periods=LOW_VOL_LOOKBACK
        ).std()
        return -(volatility * math.sqrt(TRADING_DAYS_PER_YEAR))

    return _assemble(prices, days, compute)


def panel_rev_20(
    prices: Mapping[str, pd.DataFrame], days: Sequence[date]
) -> pd.DataFrame:
    """20일 단기 수익률의 음수(평균회귀) 패널."""

    def compute(_code: str, df: pd.DataFrame) -> pd.Series:
        close = df["close"].astype(float)
        return -(close / close.shift(REV_LOOKBACK) - 1.0)

    return _assemble(prices, days, compute)


def panel_dist_52w_high(
    prices: Mapping[str, pd.DataFrame], days: Sequence[date]
) -> pd.DataFrame:
    """종가 / 최근 min(보유봉, 252)일 최고가 패널."""

    def compute(_code: str, df: pd.DataFrame) -> pd.Series:
        close = df["close"].astype(float)
        rolling_high = df["high"].astype(float).rolling(
            HIGH_LOOKBACK, min_periods=HIGH_MIN_BARS
        ).max()
        return close / rolling_high.where(rolling_high > 0)

    return _assemble(prices, days, compute)


def _idio_vol_series(df: pd.DataFrame, market: pd.DataFrame) -> pd.Series:
    """시장 베타를 제거한 잔차 변동성(연율) 시계열."""
    ticker_returns = df["close"].astype(float).pct_change(fill_method=None)
    market_returns = market["close"].astype(float).pct_change(fill_method=None)
    joined = pd.concat(
        [ticker_returns.rename("ticker"), market_returns.rename("market")],
        axis=1,
        join="inner",
    ).dropna()
    if len(joined) < IDIO_LOOKBACK:
        return pd.Series(float("nan"), index=df.index)
    covariance = joined["ticker"].rolling(
        IDIO_LOOKBACK, min_periods=IDIO_LOOKBACK
    ).cov(joined["market"])
    variance = joined["market"].rolling(
        IDIO_LOOKBACK, min_periods=IDIO_LOOKBACK
    ).var()
    beta = covariance / variance.where(variance > 0.0)
    residual = joined["ticker"] - beta * joined["market"]
    idio_vol = residual.rolling(
        IDIO_LOOKBACK, min_periods=IDIO_LOOKBACK
    ).std() * math.sqrt(TRADING_DAYS_PER_YEAR)
    return (-idio_vol).reindex(df.index)


def panel_idio_vol_60(
    prices: Mapping[str, pd.DataFrame],
    days: Sequence[date],
    market: pd.DataFrame,
) -> pd.DataFrame:
    """시장(102110) 대비 잔차 변동성의 음수 패널."""
    return _assemble(
        prices, days, lambda _code, df: _idio_vol_series(df, market)
    )


def _flow_net_series(flow: pd.DataFrame) -> pd.Series | None:
    """수급 프레임에서 순매수 대금 시계열을 고른다."""
    if "net_sum" in flow.columns:
        net = flow["net_sum"]
    elif {"foreign_net", "inst_net"} <= set(flow.columns):
        net = flow["foreign_net"].astype(float) + flow["inst_net"].astype(float)
    else:
        return None
    return pd.to_numeric(net, errors="coerce").dropna().sort_index()


def panel_flow_persistence_20(
    prices: Mapping[str, pd.DataFrame],
    days: Sequence[date],
    flows: Mapping[str, pd.DataFrame],
    *,
    window: int = FLOW_WINDOW,
) -> pd.DataFrame:
    """수급 지속성(순매수 합/ADTV20 x 순매수일 비율) 패널."""
    if window < 1:
        raise ValueError("window must be at least 1")

    def compute(code: str, df: pd.DataFrame) -> pd.Series | None:
        flow = flows.get(code)
        if flow is None or flow.empty:
            return None
        net = _flow_net_series(flow)
        if net is None or net.empty:
            return None
        rolling_sum = net.rolling(window, min_periods=1).sum()
        positive_ratio = (
            (net > 0).astype(float).rolling(window, min_periods=1).sum() / window
        )
        adtv20 = (
            df["close"].astype(float) * df["volume"].astype(float)
        ).rolling(LIQUIDITY_LOOKBACK, min_periods=LIQUIDITY_LOOKBACK).mean()
        aligned_adtv = adtv20.reindex(net.index).clip(lower=1.0)
        persistence = (rolling_sum / aligned_adtv) * positive_ratio
        return persistence.reindex(df.index)

    return _assemble(prices, days, compute)


def _pit_quality_value(
    operating_income: float | None,
    debt_ratio: float | None,
    max_debt_ratio: float,
) -> float:
    """PIT 재무 레코드 하나를 방어적 품질 점수로 변환한다."""
    debt = None if debt_ratio is None or pd.isna(debt_ratio) else float(debt_ratio)
    income = (
        None
        if operating_income is None or pd.isna(operating_income)
        else float(operating_income)
    )
    if debt is not None and debt > max_debt_ratio:
        return -1.0
    if income is None:
        return float("nan")
    if income <= 0.0:
        return -1.0
    if debt is None:
        return 0.5
    return 1.0 - min(debt, max_debt_ratio) / max_debt_ratio


def panel_pit_quality(
    prices: Mapping[str, pd.DataFrame],
    days: Sequence[date],
    pit_records: Sequence[PitFundamentalRecord],
    *,
    max_debt_ratio: float = DEFAULT_MAX_DEBT_RATIO,
) -> pd.DataFrame:
    """D일까지 공시된 최신 PIT 재무만 사용하는 품질 패널."""
    if max_debt_ratio <= 0.0:
        raise ValueError("max_debt_ratio must be positive")
    target = pd.DatetimeIndex([pd.Timestamp(day) for day in days]).sort_values()
    records_by_code: dict[str, list[PitFundamentalRecord]] = {}
    for record in pit_records:
        records_by_code.setdefault(record.code, []).append(record)

    def compute(code: str, df: pd.DataFrame) -> pd.Series | None:
        records = records_by_code.get(code)
        if not records:
            return None
        frame = pd.DataFrame(
            {
                "available_date": [
                    pd.Timestamp(record.available_date) for record in records
                ],
                "operating_income": [record.operating_income for record in records],
                "debt_ratio": [record.debt_ratio for record in records],
            }
        ).sort_values("available_date")
        frame = frame.drop_duplicates("available_date", keep="last")
        quality = pd.Series(
            [
                _pit_quality_value(income, debt, max_debt_ratio)
                for income, debt in zip(
                    frame["operating_income"], frame["debt_ratio"], strict=True
                )
            ],
            index=pd.DatetimeIndex(frame["available_date"]),
        )
        right = pd.DataFrame(
            {"day": quality.index, "quality": quality.values}
        ).sort_values("day")
        merged = pd.merge_asof(
            pd.DataFrame({"day": target}),
            right,
            on="day",
            direction="backward",
        )
        values = pd.Series(
            merged["quality"].to_numpy(dtype=float), index=target
        )
        return values.reindex(df.index)

    return _assemble(prices, days, compute)


def cross_sectional_zscore(
    panel: pd.DataFrame, *, clip: float = 3.0
) -> pd.DataFrame:
    """행(일자) 단위 횡단면 z-score. 유효값 2개 미만·표준편차 0은 NaN."""
    if clip <= 0.0:
        raise ValueError("clip must be positive")
    if panel.empty:
        return panel.astype(float).copy()
    numeric = panel.astype(float)
    valid = numeric.notna().sum(axis=1)
    mean = numeric.mean(axis=1)
    std = numeric.std(axis=1)
    safe_std = std.where(std > 0.0)
    zscore = numeric.sub(mean, axis=0).div(safe_std, axis=0).clip(-clip, clip)
    zscore.loc[valid < ZSCORE_MIN_VALID, :] = float("nan")
    return zscore


def build_composite_panel(
    panels: Mapping[str, pd.DataFrame],
    weights: Mapping[str, float],
    *,
    min_factors: int = 2,
) -> pd.DataFrame:
    """구성 패널을 행별 z-score 후 가중 평균한 합성 패널.

    해당 (일자, 종목)에서 유효한 구성 팩터가 `min_factors` 미만이면
    NaN이다. 가중치는 사용 가능한 팩터 기준으로 재정규화한다.
    """
    if min_factors < 1:
        raise ValueError("min_factors must be at least 1")
    if not panels:
        return pd.DataFrame()
    if set(weights) != set(panels):
        raise ValueError("weights must cover exactly the supplied panels")
    index = pd.Index(
        sorted({stamp for panel in panels.values() for stamp in panel.index})
    )
    columns = sorted({str(code) for panel in panels.values() for code in panel.columns})
    weighted_sum = pd.DataFrame(0.0, index=index, columns=columns)
    weight_total = pd.DataFrame(0.0, index=index, columns=columns)
    factor_count = pd.DataFrame(0, index=index, columns=columns)
    for name, panel in panels.items():
        zscore = cross_sectional_zscore(panel).reindex(index=index, columns=columns)
        weight = float(weights[name])
        weighted_sum = weighted_sum.add(zscore.fillna(0.0) * weight, fill_value=0.0)
        weight_total = weight_total.add(
            zscore.notna().astype(float) * weight, fill_value=0.0
        )
        factor_count = factor_count.add(
            zscore.notna().astype(int), fill_value=0
        )
    composite = weighted_sum.div(weight_total.where(weight_total > 0.0))
    return composite.where(factor_count >= min_factors)


DEFAULT_OHLCV_FACTORS: tuple[FactorSpec, ...] = (
    FactorSpec(
        "mom_6_1",
        1,
        20,
        "ohlcv",
        "6개월 추세 지속성에서 최근 1개월 반전을 제거한다.",
    ),
    FactorSpec(
        "low_vol_60",
        1,
        20,
        "ohlcv",
        "저변동성 프리미엄을 방어적 팩터로 사전 등록한다.",
    ),
    FactorSpec(
        "rev_20",
        1,
        20,
        "ohlcv",
        "단기 과매도 반전을 20거래일 창으로 측정한다.",
    ),
    FactorSpec(
        "dist_52w_high",
        1,
        20,
        "ohlcv",
        "52주 고점 근접도는 추세 강도를 나타낸다.",
    ),
    FactorSpec(
        "idio_vol_60",
        1,
        20,
        "ohlcv",
        "시장 베타를 제거한 잔차 변동성이 낮을수록 방어적이다.",
    ),
)

PRE_REGISTERED_COMPOSITES: dict[str, tuple[FactorSpec, dict[str, float]]] = {
    "comp_defensive_mom": (
        FactorSpec(
            "comp_defensive_mom",
            1,
            20,
            "composite",
            "저변동성·모멘텀·고점 근접도를 동일가중해 방어적 추세를 만든다.",
        ),
        {"low_vol_60": 1.0 / 3.0, "mom_6_1": 1.0 / 3.0, "dist_52w_high": 1.0 / 3.0},
    ),
    "comp_lowvol_rev": (
        FactorSpec(
            "comp_lowvol_rev",
            1,
            20,
            "composite",
            "저변동성과 단기 반전을 결합해 하락 과매도 회수를 노린다.",
        ),
        {"low_vol_60": 0.5, "rev_20": 0.5},
    ),
    "comp_quality_defensive": (
        FactorSpec(
            "comp_quality_defensive",
            1,
            20,
            "composite",
            "저변동성·잔차변동성·모멘텀을 결합한 방어적 품질 합성이다.",
        ),
        {
            "low_vol_60": 1.0 / 3.0,
            "idio_vol_60": 1.0 / 3.0,
            "mom_6_1": 1.0 / 3.0,
        },
    ),
}
