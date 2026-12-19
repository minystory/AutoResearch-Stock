"""H-023 단기자금 코어 + 미국 ETF CCI9 A2·CoreRegime v2·ATR 인과 신호 모듈."""

from __future__ import annotations

import math
import pickle
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from src.collector.investor_flow import normalize_datetime_frame_index
from src.regime.core_regime import evaluate_series
from src.research.flow_tier_signals import IS_END
from src.research.g0_checks import prefix_invariance_ok
from src.research.h017_core import (
    PRICE_COLUMNS,
    H017Config,
    H017Cost,
    prefix_cuts,
)
from src.research.h021_signals import cci9_a2_cross_mask, compute_h021_stock_indicators

H023_HYPOTHESIS_ID = "H-023"
H023_ARM_NAME = "h023_krw_cash_core_us_etf_cci9_a2_single100"
H023_SATELLITE_CODES: tuple[str, ...] = ("SPY", "QQQ", "TLT", "GLD")
H023_CORE_CODE = "130730"
H023_BENCH_CODE = "102110"
H023_SPY_CODE = "SPY"
H023_FX_CODE = "KRW_FX"

H023_TOTAL_CAPITAL = 50_000_000
H023_CORE_WEIGHT = 0.70
H023_SATELLITE_WEIGHT = 0.30
H023_CORE_CAPITAL = 35_000_000
H023_SATELLITE_CAPITAL = 15_000_000
H023_W_MAX = 0.34
H023_CCI_LEVEL = -100.0
H023_CCI_CONFIRM_LEVEL = -50.0
H023_MA_TREND = 200
H023_MIN_ADTV = 2_000_000_000.0
H023_SELL_TAX = 0.0

# H-012 동결 규약: 미국 ETF 수수료 0.01%/편도, 슬리피지 0.02%/편도,
# FX 0.10%/편도(H017Cost.commission에 합산), 배당 원천징수 15%.
H023_US_COMMISSION = 0.0001
H023_US_SLIPPAGE = 0.0002
H023_FX_HALF = 0.001
H023_WITHHOLD = 0.15
H023_CORE_COMMISSION = 0.0001
H023_CORE_SLIPPAGE = 0.0002

H023_DEFAULT_CONFIG = H017Config(w_max=H023_W_MAX, entry_mode="single_100")
H023_US_COST = H017Cost(
    commission=H023_US_COMMISSION + H023_FX_HALF,
    slippage=H023_US_SLIPPAGE,
    sell_tax=H023_SELL_TAX,
)
H023_CORE_COST = H017Cost(
    commission=H023_CORE_COMMISSION,
    slippage=H023_CORE_SLIPPAGE,
    sell_tax=H023_SELL_TAX,
)

DEFAULT_US_DIR = Path("data/shared_cache/krx_us_h012")
DEFAULT_FX_PATH = Path("data/exports/krw_fx_h023_is.pkl")
DEFAULT_CORE_PATH = Path("data/shared_cache/krx_etf/130730.pkl")
DEFAULT_BENCH_PATH = Path("data/shared_cache/krx_etf/102110.pkl")

_US_COLUMNS = ("open", "high", "low", "close", "adj", "volume", "div")
_MIN_PREFIX_BARS = 300
_LOAD_EXCEPTIONS = (
    OSError,
    EOFError,
    ValueError,
    TypeError,
    KeyError,
    AttributeError,
    NotImplementedError,
    pickle.UnpicklingError,
)


@dataclass(frozen=True, slots=True)
class H023UniverseData:
    """H-023 공식 러너용 미국 ETF·코어·벤치·레짐 묶음."""

    bench: pd.DataFrame
    core_frame: pd.DataFrame
    inds: dict[str, pd.DataFrame]
    signals: dict[str, pd.Series]
    regime_by_day: dict[date, str]
    regime_on: pd.Series
    frames: dict[str, pd.DataFrame]


@dataclass(frozen=True, slots=True)
class H023CoreSleeve:
    """130730 단기자금 코어 매수후보유 슬리브."""

    equity: pd.Series
    qty: int
    cash: float
    fees: int


def _load_sealed(
    path: Path,
    *,
    label: str,
    required_columns: tuple[str, ...],
    end: date = IS_END,
) -> pd.DataFrame:
    """피클을 정규화하고 IS_END 이후 행이 하나라도 있으면 fail-closed 중단한다."""
    if not path.is_file():
        raise SystemExit(f"[H-023] 입력 파일 부재({label}): {path}")
    try:
        raw = pd.read_pickle(path)
    except _LOAD_EXCEPTIONS as exc:
        raise SystemExit(f"[H-023] 피클 적재 실패({label}): {path} ({exc})") from exc
    if not isinstance(raw, pd.DataFrame) or raw.empty:
        raise SystemExit(f"[H-023] 유효하지 않은 DataFrame({label}): {path}")
    missing = [col for col in required_columns if col not in raw.columns]
    if missing:
        raise SystemExit(f"[H-023] 필수 컬럼 누락({label}): {missing}")
    norm = normalize_datetime_frame_index(raw)
    if norm.empty:
        raise SystemExit(f"[H-023] 유효 날짜 없음({label}): {path}")
    if norm.index.max() > pd.Timestamp(end):
        raise SystemExit(
            f"[H-023] OOS 행 탐지({label}): {norm.index.max().date()} > {end.isoformat()}"
        )
    out = norm.loc[:, list(required_columns)].copy()
    for col in required_columns:
        out[col] = pd.to_numeric(out[col], errors="coerce").astype(float)
    return out[~out.index.duplicated(keep="last")].sort_index()


def load_sealed_us(path: Path, label: str) -> pd.DataFrame:
    """미국 ETF 일봉(adj·div 포함)을 IS 봉인하여 적재한다."""
    return _load_sealed(path, label=label, required_columns=_US_COLUMNS)


def load_sealed_krx_etf(path: Path, label: str) -> pd.DataFrame:
    """KRX ETF 일봉(OHLCV)을 IS 봉인하여 적재한다."""
    return _load_sealed(path, label=label, required_columns=PRICE_COLUMNS)


def load_sealed_fx(path: Path) -> pd.DataFrame:
    """KRW=X 환율 일봉을 IS 봉인하여 적재한다."""
    return _load_sealed(path, label=H023_FX_CODE, required_columns=("close",))


def _fx_before_series(fx_close: pd.Series, index: pd.DatetimeIndex) -> pd.Series:
    """각 거래일 D에 대해 D-1 이전 최종 FX 종가를 엄격 인과로 조회한다."""
    fx = pd.to_numeric(fx_close, errors="coerce").astype(float).sort_index().ffill()
    vals: list[float] = []
    for ts in index:
        sub = fx.loc[: ts - pd.Timedelta(days=1)]
        if sub.empty:
            raise SystemExit(f"[H-023] D-1 FX 부재: {ts.date()}")
        value = float(sub.iloc[-1])
        if not math.isfinite(value) or value <= 0.0:
            raise SystemExit(f"[H-023] D-1 FX 비유한/비양수: {ts.date()}={value}")
        vals.append(value)
    return pd.Series(vals, index=index, dtype=float)


def _after_withholding_ohlc(raw: pd.DataFrame) -> pd.DataFrame:
    """`adj` 총수익 OHLC에서 ex-date 분배금 15% 원천징수를 차감한 가격 시리즈를 만든다."""
    close = raw["close"].astype(float)
    adj = raw["adj"].astype(float)
    div = raw["div"].astype(float).fillna(0.0)
    if (close <= 0.0).any() or (adj <= 0.0).any():
        raise SystemExit("[H-023] 미국 ETF close/adj 비양수 행 존재")
    gross_ret = adj.pct_change().fillna(0.0)
    div_yield = (div / close.shift(1).replace(0.0, np.nan)).fillna(0.0)
    net_ret = (gross_ret - H023_WITHHOLD * div_yield).clip(lower=-0.99)
    wealth_ratio = (1.0 + net_ret).cumprod() / (1.0 + gross_ret).cumprod()
    scale = (adj * wealth_ratio) / close
    out = pd.DataFrame(index=raw.index)
    for col in ("open", "high", "low", "close"):
        out[col] = raw[col].astype(float) * scale
    out["volume"] = raw["volume"].astype(float)
    return out


def convert_us_frame_to_krw(
    raw_us: pd.DataFrame, fx_close: pd.Series, *, common_index: pd.DatetimeIndex
) -> pd.DataFrame:
    """미국 ETF를 원천징수 반영 OHLC와 D-1 FX로 KRW 환산하고 공통 거래일로 정렬한다."""
    adjusted = _after_withholding_ohlc(raw_us)
    fx_prev = _fx_before_series(fx_close, raw_us.index)
    krw = adjusted.copy()
    for col in ("open", "high", "low", "close"):
        krw[col] = krw[col] * fx_prev.reindex(krw.index).astype(float)
    return krw.reindex(common_index).ffill()


def compute_h023_signal(
    frame: pd.DataFrame,
    regime_on: pd.Series,
    cfg: H017Config = H023_DEFAULT_CONFIG,
) -> pd.Series:
    """미국 ETF CCI9 A2 + 확인(-50) + CoreRegime ON + Close>MA200 + ADTV20 하한 신호."""
    ind = compute_h021_stock_indicators(frame, cfg=cfg)
    close = pd.to_numeric(ind["close"], errors="coerce").astype(float)
    ma200 = close.rolling(H023_MA_TREND, min_periods=H023_MA_TREND).mean()
    a2 = cci9_a2_cross_mask(
        ind["cci9"], level=H023_CCI_LEVEL, confirm=H023_CCI_CONFIRM_LEVEL
    )
    reg = regime_on.reindex(ind.index, fill_value=False).fillna(False).astype(bool)
    adtv = pd.to_numeric(ind["adtv20"], errors="coerce").astype(float)
    sig = (
        a2
        & reg
        & (close > ma200).fillna(False)
        & (adtv >= H023_MIN_ADTV).fillna(False)
        & ind["tradable"].fillna(False).astype(bool)
    )
    return sig.fillna(False).astype(bool)


def load_h023_universe_data(
    *,
    us_paths: Mapping[str, Path],
    fx_path: Path,
    core_path: Path,
    bench_path: Path,
    cfg: H017Config = H023_DEFAULT_CONFIG,
) -> H023UniverseData:
    """H-023 미국 ETF 위성·KRX 코어·벤치·CoreRegime v2를 인과적으로 적재한다."""
    missing_codes = [code for code in H023_SATELLITE_CODES if code not in us_paths]
    if missing_codes:
        raise SystemExit(f"[H-023] 미국 ETF 경로 누락: {missing_codes}")
    raw_us = {
        code: load_sealed_us(us_paths[code], label=code) for code in H023_SATELLITE_CODES
    }
    fx = load_sealed_fx(fx_path)
    core = load_sealed_krx_etf(core_path, label=H023_CORE_CODE)
    bench_full = load_sealed_krx_etf(bench_path, label=H023_BENCH_CODE)

    common = pd.DatetimeIndex(bench_full.index)
    for frame in raw_us.values():
        common = common.intersection(frame.index)
    if common.empty:
        raise SystemExit("[H-023] 공통 거래일이 없습니다")
    common = common[(common >= pd.Timestamp("2016-01-01")) & (common <= pd.Timestamp(IS_END))]
    if common.empty:
        raise SystemExit("[H-023] IS 공통 거래일이 없습니다")

    fx_close = fx["close"].astype(float)
    frames = {
        code: convert_us_frame_to_krw(raw, fx_close, common_index=common)
        for code, raw in raw_us.items()
    }
    bench = bench_full.reindex(common).copy()
    if bench.isna().any().any():
        raise SystemExit("[H-023] 벤치 102110 결측 행 존재")

    spy_raw = raw_us[H023_SPY_CODE][["open", "high", "low", "close", "volume"]]
    snaps = evaluate_series(spy_raw)
    regime_on_full = pd.Series(
        {pd.Timestamp(s.asof): bool(s.allow_new_entry) for s in snaps}, dtype=bool
    )
    regime_by_day = {s.asof: s.state.value for s in snaps}
    regime_on = (
        regime_on_full.reindex(common).ffill().fillna(False).astype(bool)
    )

    inds: dict[str, pd.DataFrame] = {}
    signals: dict[str, pd.Series] = {}
    for code in H023_SATELLITE_CODES:
        frame = frames[code]
        sig = compute_h023_signal(frame, regime_on, cfg)
        ind = compute_h021_stock_indicators(frame, cfg=cfg)
        inds[code] = ind[
            ["open", "high", "low", "close", "volume", "atr14", "adtv20", "tradable"]
        ].copy()
        signals[code] = sig

    return H023UniverseData(
        bench=bench,
        core_frame=core.reindex(common).copy(),
        inds=inds,
        signals=signals,
        regime_by_day=regime_by_day,
        regime_on=regime_on,
        frames=frames,
    )


def check_h023_prefix_invariance(
    frames: Mapping[str, pd.DataFrame],
    regime_on: pd.Series,
    cfg: H017Config = H023_DEFAULT_CONFIG,
) -> tuple[bool, str]:
    """미국 ETF별 신호 함수의 시간 prefix 불변성을 검증한다."""
    for code, frame in frames.items():
        if frame.empty or len(frame) < _MIN_PREFIX_BARS:
            continue
        cuts = prefix_cuts(len(frame))
        if not cuts:
            continue

        def _sig_fn(sub: pd.DataFrame) -> pd.Series:
            return compute_h023_signal(
                sub, regime_on.reindex(sub.index, fill_value=False), cfg
            )

        ok, reason = prefix_invariance_ok(_sig_fn, frame, cuts)
        if not ok:
            return False, f"{code}:{reason}"
    return True, "ok"


def build_core_curve(
    core_frame: pd.DataFrame,
    days: pd.DatetimeIndex,
    *,
    capital: int = H023_CORE_CAPITAL,
    cost: H017Cost = H023_CORE_COST,
) -> H023CoreSleeve:
    """첫 공통 IS 거래일 시가에 130730을 매수하고 만기까지 보유하는 코어 슬리브."""
    if len(days) == 0:
        raise SystemExit("[H-023] 코어 슬리브 평가일이 없습니다")
    aligned = core_frame.reindex(days)
    opens = pd.to_numeric(aligned["open"], errors="coerce").astype(float)
    closes = pd.to_numeric(aligned["close"], errors="coerce").astype(float)
    if not (np.isfinite(opens.iloc[0]) and opens.iloc[0] > 0.0):
        raise SystemExit("[H-023] 코어 첫 거래일 시가 비유효")
    if closes.isna().any() or (closes <= 0.0).any():
        raise SystemExit("[H-023] 코어 평가일 종가 결측/비양수")
    raw_px = round(float(opens.iloc[0]))
    unit_cost = int(cost.buy_price(raw_px))
    if raw_px <= 0 or unit_cost <= 0:
        raise SystemExit("[H-023] 코어 매수 단가 오류")
    qty = int(capital // unit_cost)
    if qty <= 0:
        raise SystemExit("[H-023] 코어 매수 수량 0")
    spent = qty * unit_cost
    cash = float(capital - spent)
    fees = int(qty * (unit_cost - raw_px))
    equity = cash + qty * closes.astype(float)
    return H023CoreSleeve(equity=equity, qty=qty, cash=cash, fees=fees)
