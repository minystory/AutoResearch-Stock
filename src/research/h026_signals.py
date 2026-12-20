"""H-026 KRX sector ETF CCI9 A2 breadth + 069500 trend/ADTV causal signal module.

New-hypothesis rule (`ADR-039`): `CCI9` based signal + additional element.
- CCI9 signal: Lambert CCI(9) A2 cross for each of 21 KRX sector ETFs.
- Additional element: simultaneous sector A2 breadth (`>= 1`) + 069500
  `Close > MA120` / `ADTV20 >= 2bn KRW` / tradable / warmup.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from src.collector.investor_flow import normalize_datetime_frame_index
from src.research.flow_tier_signals import IS_END
from src.research.h017_core import PRICE_COLUMNS, H017Config, compute_indicators, prefix_cuts
from src.research.h019_cci_signals import compute_lambert_cci

_PREFIX_BARS = 300
_MIN_SECTOR_COUNT = 20

H026_HYPOTHESIS_ID = "H-026"
H026_ARM_NAME = "h026_krx_sector_cci9_breadth_trend_single100"
H026_SELL_TAX = 0.0
H026_DEFAULT_CONFIG = H017Config(w_max=0.50, entry_mode="single_100")
H026_CCI_PERIOD = 9
H026_CCI_LEVEL = -100.0
H026_CCI_CONFIRM_LEVEL = -50.0
H026_BREADTH_MIN = 1
H026_MA_TREND = 120
H026_MIN_ADTV = 2_000_000_000.0
H026_MIN_HISTORY_BARS = 200
H026_TRADE_CODE = "069500"
H026_BENCH_CODE = "102110"
H026_SECTOR_CODES: tuple[str, ...] = (
    "091160",
    "091170",
    "091180",
    "102960",
    "102970",
    "117460",
    "117680",
    "117700",
    "140700",
    "140710",
    "139220",
    "139230",
    "139240",
    "139250",
    "139260",
    "139270",
    "139280",
    "139290",
    "227540",
    "227550",
    "227560",
)


@dataclass(frozen=True, slots=True)
class H026UniverseData:
    """H-026 official runner data bundle."""

    bench: pd.DataFrame
    trade: pd.DataFrame
    inds: dict[str, pd.DataFrame]
    signals: dict[str, pd.Series]
    sector_frames: dict[str, pd.DataFrame]
    sector_count: int


def load_sealed_etf(path: Path, label: str) -> pd.DataFrame:
    """Load an ETF daily bar frame and fail closed if OOS rows are detected."""
    if not path.is_file():
        raise SystemExit(f"[H-026] ETF file missing({label}): {path}")
    try:
        raw = pd.read_pickle(path)
    except (
        OSError,
        EOFError,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        NotImplementedError,
    ) as exc:
        raise SystemExit(f"[H-026] ETF pickle load failed({label}): {path} ({exc})") from exc
    if not isinstance(raw, pd.DataFrame) or raw.empty:
        raise SystemExit(f"[H-026] invalid DataFrame({label}): {path}")
    missing = [col for col in PRICE_COLUMNS if col not in raw.columns]
    if missing:
        raise SystemExit(f"[H-026] missing columns({label}): {missing}")
    norm = normalize_datetime_frame_index(raw)
    if norm.empty:
        raise SystemExit(f"[H-026] no valid dates({label}): {path}")
    if norm.index.max() > pd.Timestamp(IS_END):
        raise SystemExit(f"[H-026] OOS row detected({label}): {norm.index.max().date()} > {IS_END}")
    out = norm.loc[:, list(PRICE_COLUMNS)].copy()
    for col in PRICE_COLUMNS:
        out[col] = pd.to_numeric(out[col], errors="coerce").astype(float)
    return out[~out.index.duplicated(keep="last")].sort_index()


def _cci9_a2_mask(cci9: pd.Series) -> pd.Series:
    """Lambert CCI9 A2: prior <= -100, current > -100, confirm > -50."""
    prev = pd.to_numeric(cci9, errors="coerce").shift(1)
    cur = pd.to_numeric(cci9, errors="coerce")
    mask = (prev <= H026_CCI_LEVEL) & (cur > H026_CCI_LEVEL) & (cur > H026_CCI_CONFIRM_LEVEL)
    return mask.fillna(False).astype(bool)


def sector_cci9_a2_count(
    sector_frames: Mapping[str, pd.DataFrame],
    index: pd.DatetimeIndex,
) -> pd.Series:
    """Sum per-sector CCI9 A2 signals on the trade calendar."""
    if len(sector_frames) < _MIN_SECTOR_COUNT:
        raise ValueError(
            f"H-026 requires at least {_MIN_SECTOR_COUNT} sector ETFs, got {len(sector_frames)}"
        )
    count = pd.Series(0, index=index, dtype="int64")
    for code in sorted(sector_frames):
        frame = sector_frames[code]
        cci = compute_lambert_cci(frame, period=H026_CCI_PERIOD)
        mask = _cci9_a2_mask(cci).reindex(index, fill_value=False).fillna(False).astype(bool)
        count = count + mask.astype("int64")
    return count.astype("int64")


def compute_h026_signal(
    trade_frame: pd.DataFrame,
    sector_frames: Mapping[str, pd.DataFrame],
    cfg: H017Config = H026_DEFAULT_CONFIG,
) -> pd.Series:
    """Compute the frozen H-026 signal for the tradable 069500 ETF."""
    ind = compute_indicators(trade_frame, cfg=cfg)
    close = pd.to_numeric(ind["close"], errors="coerce").astype(float)
    adtv = pd.to_numeric(ind["adtv20"], errors="coerce").astype(float)
    tradable = ind["tradable"].fillna(False).astype(bool)
    ma120 = close.rolling(H026_MA_TREND, min_periods=H026_MA_TREND).mean()
    warm = pd.Series(
        np.arange(len(trade_frame)) >= H026_MIN_HISTORY_BARS,
        index=trade_frame.index,
        dtype=bool,
    )
    count = sector_cci9_a2_count(sector_frames, pd.DatetimeIndex(trade_frame.index))
    sig = (
        (count >= H026_BREADTH_MIN)
        & (adtv >= H026_MIN_ADTV)
        & tradable
        & warm
        & (close > ma120)
    )
    return sig.fillna(False).astype(bool)


def load_h026_universe_data(
    trade_path: Path,
    bench_path: Path,
    sector_paths: Mapping[str, Path],
    cfg: H017Config = H026_DEFAULT_CONFIG,
) -> H026UniverseData:
    """Load sealed IS frames, indicators, and the frozen H-026 signal."""
    missing = [code for code in H026_SECTOR_CODES if code not in sector_paths]
    if missing:
        raise SystemExit(f"[H-026] sector input missing: {missing}")
    extra = sorted(set(sector_paths) - set(H026_SECTOR_CODES))
    if extra:
        raise SystemExit(f"[H-026] unexpected sector input: {extra}")
    trade = load_sealed_etf(trade_path, label=H026_TRADE_CODE)
    bench = load_sealed_etf(bench_path, label=H026_BENCH_CODE)
    sector_frames = {
        code: load_sealed_etf(sector_paths[code], label=code) for code in H026_SECTOR_CODES
    }
    ind = compute_indicators(trade, cfg=cfg)
    inds = {
        H026_TRADE_CODE: ind[
            ["open", "high", "low", "close", "volume", "atr14", "adtv20", "tradable"]
        ].copy()
    }
    signal = compute_h026_signal(trade, sector_frames, cfg=cfg)
    return H026UniverseData(
        bench=bench,
        trade=trade,
        inds=inds,
        signals={H026_TRADE_CODE: signal},
        sector_frames=sector_frames,
        sector_count=len(sector_frames),
    )


def check_h026_prefix_invariance(
    trade_frame: pd.DataFrame,
    sector_frames: Mapping[str, pd.DataFrame],
    cfg: H017Config = H026_DEFAULT_CONFIG,
) -> tuple[bool, str]:
    """Verify prefix invariance of the combined breadth/trade signal."""
    if len(trade_frame) <= _PREFIX_BARS:
        return True, "ok"
    full = compute_h026_signal(trade_frame, sector_frames, cfg=cfg)
    for cut in prefix_cuts(len(trade_frame)):
        if cut <= _PREFIX_BARS:
            continue
        sub_trade = trade_frame.iloc[:cut]
        cutoff = sub_trade.index[-1]
        sub_sector = {
            code: frame.loc[frame.index <= cutoff] for code, frame in sector_frames.items()
        }
        prefix = compute_h026_signal(sub_trade, sub_sector, cfg=cfg)
        if not full.iloc[:cut].equals(prefix):
            return False, f"cut={cut}_mismatch"
    return True, "ok"
