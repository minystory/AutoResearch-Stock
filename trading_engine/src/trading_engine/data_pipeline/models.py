"""Data Pipeline 모델.

08_DATA_PIPELINE.md §5 근거.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


@dataclass(frozen=True)
class Bar:
    """표준 OHLCV Bar (08_DATA_PIPELINE §5.1)."""

    symbol: str
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float


@dataclass
class DataQuality:
    """데이터 품질 리포트 (08_DATA_PIPELINE §5.2)."""

    symbol: str
    start_date: datetime | None = None
    end_date: datetime | None = None
    total_rows: int = 0
    valid_rows: int = 0
    invalid_rows: int = 0
    missing_dates: list[datetime] = field(default_factory=list)
    duplicate_dates: list[datetime] = field(default_factory=list)
    invalid_ohlc_rows: list[datetime] = field(default_factory=list)

    @property
    def is_valid(self) -> bool:
        return self.invalid_rows == 0 and len(self.missing_dates) == 0


@dataclass
class DataGap:
    """데이터 갭 (08_DATA_PIPELINE §12)."""

    symbol: str
    expected_date: datetime
    previous_date: datetime | None = None
    next_date: datetime | None = None
    gap_type: str = "UNKNOWN"  # EXPECTED_HOLIDAY, MISSING_DATA, TRADING_SUSPENSION
