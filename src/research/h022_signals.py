"""H-022 KRX ETF CCI9 A2 x CoreRegime v2 x MA120 x ATR 인과 신호 모듈."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path

import pandas as pd

from src.collector.investor_flow import normalize_datetime_frame_index
from src.regime.core_regime import evaluate_series
from src.research.flow_tier_signals import IS_END
from src.research.g0_checks import prefix_invariance_ok
from src.research.h017_core import PRICE_COLUMNS, H017Config, prefix_cuts
from src.research.h021_signals import cci9_a2_cross_mask, compute_h021_stock_indicators

_MIN_PREFIX_BARS = 300

H022_SELL_TAX = 0.0
H022_DEFAULT_CONFIG = H017Config(w_max=0.50, entry_mode="single_100")
H022_CCI_CONFIRM_LEVEL = -53.0
H022_MA_TREND = 120
H022_MIN_ADTV = 2_000_000_000.0
H022_ETF_CODES: tuple[str, ...] = ("069500", "229200", "130730")
H022_BENCH_CODE = "102110"


@dataclass(frozen=True, slots=True)
class H022UniverseData:
    """H-022 공식 러너용 ETF 지표·신호·레짐 묶음."""

    bench: pd.DataFrame
    inds: dict[str, pd.DataFrame]
    signals: dict[str, pd.Series]
    regime_by_day: dict[date, str]
    regime_on: pd.Series
    frames: dict[str, pd.DataFrame]


def load_sealed_etf(path: Path, label: str) -> pd.DataFrame:
    """ETF 일봉을 적재하고 OOS(2023-12-31 초과) 탐지 시 fail-closed 중단한다."""
    if not path.is_file():
        raise SystemExit(f"[H-022] ETF 파일 부재({label}): {path}")
    raw = pd.read_pickle(path)
    if not isinstance(raw, pd.DataFrame) or raw.empty:
        raise SystemExit(f"[H-022] 유효하지 않은 DataFrame({label}): {path}")
    missing = [c for c in PRICE_COLUMNS if c not in raw.columns]
    if missing:
        raise SystemExit(f"[H-022] 필수 컬럼 누락({label}): {missing}")
    norm = normalize_datetime_frame_index(raw)
    if norm.empty:
        raise SystemExit(f"[H-022] 유효 날짜 없음({label}): {path}")
    if norm.index.max() > pd.Timestamp(IS_END):
        raise SystemExit(f"[H-022] OOS 행 탐지({label}): {norm.index.max().date()} > {IS_END}")
    out = norm.loc[:, list(PRICE_COLUMNS)].copy()
    for col in PRICE_COLUMNS:
        out[col] = pd.to_numeric(out[col], errors="coerce").astype(float)
    return out


def compute_h022_signal(
    frame: pd.DataFrame,
    regime_on: pd.Series,
    cfg: H017Config = H022_DEFAULT_CONFIG,
) -> pd.Series:
    """단일 ETF의 CCI9 A2 + 확인(-53) + CoreRegime ON + Close>MA120 + ADTV20 하한 신호."""
    ind = compute_h021_stock_indicators(frame, cfg=cfg)
    close = pd.to_numeric(ind["close"], errors="coerce").astype(float)
    ma120 = close.rolling(H022_MA_TREND, min_periods=H022_MA_TREND).mean()
    a2 = cci9_a2_cross_mask(ind["cci9"], confirm=H022_CCI_CONFIRM_LEVEL)
    reg = regime_on.reindex(ind.index, fill_value=False).fillna(False).astype(bool)
    adtv = pd.to_numeric(ind["adtv20"], errors="coerce").astype(float)
    sig = a2 & reg & (close > ma120).fillna(False) & (adtv >= H022_MIN_ADTV).fillna(False)
    return sig.fillna(False).astype(bool)


def load_h022_universe_data(
    etf_paths: dict[str, Path],
    cfg: H017Config = H022_DEFAULT_CONFIG,
) -> H022UniverseData:
    """H-022 ETF 지표·신호·CoreRegime v2 레짐을 인과적으로 적재한다."""
    frames = {code: load_sealed_etf(path, label=code) for code, path in etf_paths.items()}
    bench = frames[H022_BENCH_CODE]
    snaps = evaluate_series(bench)
    regime_on = pd.Series(
        {pd.Timestamp(s.asof): bool(s.allow_new_entry) for s in snaps}, dtype=bool
    )
    regime_by_day = {s.asof: s.state.value for s in snaps}
    inds: dict[str, pd.DataFrame] = {}
    signals: dict[str, pd.Series] = {}
    for code in H022_ETF_CODES:
        frame = frames[code]
        ind = compute_h021_stock_indicators(frame, cfg=cfg)
        inds[code] = ind[
            ["open", "high", "low", "close", "volume", "atr14", "adtv20", "tradable"]
        ].copy()
        signals[code] = compute_h022_signal(frame, regime_on, cfg)
    return H022UniverseData(
        bench=bench,
        inds=inds,
        signals=signals,
        regime_by_day=regime_by_day,
        regime_on=regime_on,
        frames=frames,
    )


def check_h022_prefix_invariance(
    frames: dict[str, pd.DataFrame],
    regime_on: pd.Series,
    cfg: H017Config = H022_DEFAULT_CONFIG,
) -> tuple[bool, str]:
    """ETF별 신호 함수의 시간 prefix 불변성을 검증한다."""
    for code, frame in frames.items():
        if code == H022_BENCH_CODE or frame.empty or len(frame) < _MIN_PREFIX_BARS:
            continue
        cuts = prefix_cuts(len(frame))
        if not cuts:
            continue

        def _sig_fn(sub: pd.DataFrame, _code: str = code) -> pd.Series:
            del _code
            return compute_h022_signal(sub, regime_on.reindex(sub.index, fill_value=False), cfg)

        ok, reason = prefix_invariance_ok(_sig_fn, frame, cuts)
        if not ok:
            return False, f"{code}:{reason}"
    return True, "ok"
