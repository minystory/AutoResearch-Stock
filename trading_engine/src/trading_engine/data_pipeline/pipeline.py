"""DataPipeline — Look-ahead 방지 시계열 데이터 제공.

08_DATA_PIPELINE.md §14~§15 근거.
"""

from __future__ import annotations

from datetime import datetime

import pandas as pd

from trading_engine.data.csv_provider import CSVDataProvider
from trading_engine.data.validator import validate
from trading_engine.data_pipeline.models import Bar, DataQuality


class DataPipeline:
    """데이터 파이프라인 (08_DATA_PIPELINE §14).

    Collector → Normalizer → Validator → Store 흐름을 통합.
    Backtest Engine이 직접 API를 호출하지 않고 이 파이프라인을 통해 데이터 조회.
    """

    def __init__(self, data_dir: str = "data/processed") -> None:
        self._provider = CSVDataProvider(data_dir)
        self._cache: dict[str, list[Bar]] = {}

    def load_bars(
        self, symbol: str, start: datetime, end: datetime
    ) -> list[Bar]:
        """지정 기간 Bar 목록 조회."""
        df = self._provider.load(symbol, start, end)
        return [_row_to_bar(row) for _, row in df.iterrows()]

    def load_until(
        self, symbol: str, timestamp: datetime, lookback: int = 200
    ) -> list[Bar]:
        """특정 시점 이전 데이터만 조회 — Look-ahead 방지 핵심 API."""
        cache_key = f"{symbol}:{timestamp.isoformat()}"
        if cache_key in self._cache:
            return self._cache[cache_key]

        df = self._provider.load(
            symbol,
            start=timestamp.replace(year=timestamp.year - 5),
            end=timestamp,
        )
        mask = df["timestamp"] <= pd.Timestamp(timestamp)
        bars = [_row_to_bar(row) for _, row in df.loc[mask].iterrows()]
        # 최근 N개만 유지
        result = bars[-lookback:] if len(bars) > lookback else bars
        self._cache[cache_key] = result
        return result

    def load_recent(
        self, symbol: str, timestamp: datetime, count: int = 50
    ) -> list[Bar]:
        """최근 N개 Bar 조회."""
        bars = self.load_until(symbol, timestamp, lookback=count)
        return bars[-count:] if len(bars) >= count else bars

    def validate_quality(
        self, symbol: str, start: datetime, end: datetime
    ) -> DataQuality:
        """데이터 품질 검증 후 리포트 반환."""
        df = self._provider.load(symbol, start, end)
        result = validate(df)

        return DataQuality(
            symbol=symbol,
            start_date=start,
            end_date=end,
            total_rows=len(df),
            valid_rows=result.rows_checked - len(result.errors),
            invalid_rows=len(result.errors),
            duplicate_dates=(
                [df["timestamp"].iloc[0]] if not result.valid else []
            ),
        )


def _row_to_bar(row) -> Bar:
    return Bar(
        symbol=str(row.get("symbol", "")),
        timestamp=row["timestamp"].to_pydatetime(),
        open=float(row["open"]),
        high=float(row["high"]),
        low=float(row["low"]),
        close=float(row["close"]),
        volume=float(row["volume"]),
    )
