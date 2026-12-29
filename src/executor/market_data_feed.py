"""로컬 OHLCV 캐시 기반 인과적 `MarketDataFeed` 구현체 (Phase L3)."""

from __future__ import annotations

import logging
import pickle
from collections.abc import Sequence
from collections.abc import Set as AbstractSet
from datetime import date
from pathlib import Path

import pandas as pd

logger = logging.getLogger("autoresearchstock.executor.market_data_feed")

_REQUIRED_PRICE_COLS = ("open", "high", "low", "close", "volume")
_KR_COL_MAP = {
    "시가": "open",
    "고가": "high",
    "저가": "low",
    "종가": "close",
    "거래량": "volume",
    "날짜": "timestamp",
    "date": "timestamp",
}


def _read_frame(path: Path) -> pd.DataFrame:
    suffix = path.suffix.lower()
    if suffix == ".pkl":
        raw = pd.read_pickle(path)
        if not isinstance(raw, pd.DataFrame):
            raise TypeError(f"Expected DataFrame in {path.name}")
        return raw
    if suffix == ".parquet":
        return pd.read_parquet(path)
    if suffix == ".csv":
        return pd.read_csv(path)
    raise ValueError(f"Unsupported cache extension: {path.suffix}")


def _normalize_ohlcv(frame: pd.DataFrame, symbol: str) -> pd.DataFrame:
    """DatetimeIndex/timestamp/date 및 컬럼 대소문자 차이를 V2 표준 스키마로 정규화."""
    df = frame.copy()
    renamed: dict[str, str] = {}
    for col in df.columns:
        low = str(col).strip().lower()
        renamed[str(col)] = _KR_COL_MAP.get(low, _KR_COL_MAP.get(str(col).strip(), low))
    df = df.rename(columns=renamed)

    if "timestamp" in df.columns:
        ts_series = pd.to_datetime(df["timestamp"], errors="coerce")
    elif isinstance(df.index, pd.DatetimeIndex):
        ts_series = pd.Series(df.index, index=df.index)
    else:
        ts_series = pd.to_datetime(pd.Series(df.index, index=df.index), errors="coerce")

    if ts_series.dt.tz is not None:
        ts_series = ts_series.dt.tz_convert("Asia/Seoul").dt.tz_localize(None)
    df["timestamp"] = ts_series.dt.normalize()
    df = df.loc[df["timestamp"].notna()].copy()

    missing = [c for c in _REQUIRED_PRICE_COLS if c not in df.columns]
    if missing:
        raise ValueError(f"{symbol}: missing OHLCV columns {missing}")

    out = pd.DataFrame(
        {
            "timestamp": df["timestamp"].to_numpy(),
            "symbol": symbol,
            **{
                c: pd.to_numeric(df[c], errors="coerce").to_numpy(dtype=float)
                for c in _REQUIRED_PRICE_COLS
            },
        }
    )
    out = out.dropna(subset=list(_REQUIRED_PRICE_COLS))
    out = out.sort_values("timestamp").drop_duplicates(subset=["timestamp"], keep="last")
    return out.reset_index(drop=True)


class LocalCacheMarketDataFeed:
    """로컬 캐시(`.pkl`/`.parquet`/`.csv`)에서 `<= as_of` 확정 일봉만 공급한다."""

    def __init__(
        self,
        cache_dir: Path,
        *,
        benchmark_dir: Path | None = None,
        symbols: Sequence[str] | None = None,
        stale_check_bars: int = 20,
    ) -> None:
        self._cache_dir = cache_dir
        self._benchmark_dir = benchmark_dir
        self._symbols = tuple(symbols) if symbols is not None else None
        self._stale_check_bars = max(1, stale_check_bars)

    def _find_symbol_file(self, base_dir: Path, symbol: str) -> Path | None:
        for ext in (".pkl", ".parquet", ".csv"):
            candidate = base_dir / f"{symbol}{ext}"
            if candidate.exists():
                return candidate
        return None

    def _discover_symbols(self) -> list[str]:
        if self._symbols is not None:
            return list(self._symbols)
        if not self._cache_dir.exists():
            return []
        found: set[str] = set()
        for ext in ("*.pkl", "*.parquet", "*.csv"):
            for path in self._cache_dir.glob(ext):
                if path.stem:
                    found.add(path.stem)
        return sorted(found)

    def load_daily_bars(
        self,
        *,
        as_of: date,
        warmup_bars: int = 120,
        include_halted_symbols: AbstractSet[str] = frozenset(),
    ) -> dict[str, pd.DataFrame]:
        """`<= as_of` 인과 필터, 최소 봉 수, 신규 후보 거래정지(0원) 가드를 적용해 로드."""
        cutoff = pd.Timestamp(as_of)
        bars: dict[str, pd.DataFrame] = {}
        for symbol in self._discover_symbols():
            path = self._find_symbol_file(self._cache_dir, symbol)
            if path is None:
                continue
            try:
                norm = _normalize_ohlcv(_read_frame(path), symbol)
            except (
                OSError,
                ValueError,
                TypeError,
                EOFError,
                pickle.UnpicklingError,
                NotImplementedError,
            ):
                logger.warning("Failed to load daily bars for %s", symbol)
                continue
            causal = norm.loc[norm["timestamp"] <= cutoff].reset_index(drop=True)
            if len(causal) < warmup_bars:
                continue
            if symbol not in include_halted_symbols:
                recent = causal.tail(self._stale_check_bars)
                if (recent["open"] <= 0.0).any() or (recent["close"] <= 0.0).any():
                    continue
            bars[symbol] = causal
        return bars

    def load_benchmark_bars(self, *, as_of: date, symbol: str = "102110") -> pd.DataFrame:
        """벤치마크 지수 일봉(`<= as_of`)을 로드한다."""
        search_dirs: list[Path] = []
        if self._benchmark_dir is not None:
            search_dirs.append(self._benchmark_dir)
        search_dirs.append(self._cache_dir)

        path: Path | None = None
        for d in search_dirs:
            path = self._find_symbol_file(d, symbol)
            if path is not None:
                break
        if path is None:
            return pd.DataFrame(columns=["timestamp", "symbol", *_REQUIRED_PRICE_COLS])

        cutoff = pd.Timestamp(as_of)
        try:
            norm = _normalize_ohlcv(_read_frame(path), symbol)
        except (
            OSError,
            ValueError,
            TypeError,
            EOFError,
            pickle.UnpicklingError,
            NotImplementedError,
        ) as exc:
            logger.warning("Failed to load benchmark %s (%s)", symbol, type(exc).__name__)
            return pd.DataFrame(columns=["timestamp", "symbol", *_REQUIRED_PRICE_COLS])
        return norm.loc[norm["timestamp"] <= cutoff].reset_index(drop=True)

    def verify_freshness(
        self,
        bars: dict[str, pd.DataFrame],
        benchmark_df: pd.DataFrame,
        *,
        as_of: date,
        required_symbols: Sequence[str] = (),
        benchmark_symbol: str = "102110",
    ) -> tuple[bool, list[str]]:
        """벤치마크 및 필수 종목의 마지막 확정 봉 날짜가 `as_of`와 일치하는지 검사한다."""
        stale: list[str] = []
        if benchmark_df.empty or pd.Timestamp(benchmark_df["timestamp"].max()).date() != as_of:
            stale.append(benchmark_symbol)
        for symbol in required_symbols:
            df = bars.get(symbol)
            if df is None or df.empty or pd.Timestamp(df["timestamp"].max()).date() != as_of:
                stale.append(symbol)
        unique_stale = sorted(set(stale))
        return len(unique_stale) == 0, unique_stale


def is_halted_latest_bar(df: pd.DataFrame) -> bool:
    """최신 일봉이 거래정지·결측(시가 또는 종가 <= 0)인지 판정한다."""
    if df.empty:
        return True
    last = df.iloc[-1]
    return float(last["open"]) <= 0.0 or float(last["close"]) <= 0.0
