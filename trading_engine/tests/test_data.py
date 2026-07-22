"""Data Layer 테스트.

01_DATA_LAYER.md §14 근거.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd
import pytest

from trading_engine.data.csv_provider import CSVDataProvider
from trading_engine.data.exceptions import DataLoadError
from trading_engine.data.models import MarketData, ValidationResult
from trading_engine.data.validator import validate


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def normal_ohlcv() -> pd.DataFrame:
    """정상 OHLCV 데이터 (01_DATA_LAYER §3)."""
    dates = pd.date_range("2023-01-02", periods=5, freq="B")
    return pd.DataFrame(
        {
            "timestamp": dates,
            "symbol": ["005930"] * 5,
            "open": [100.0, 101.0, 102.0, 103.0, 104.0],
            "high": [105.0, 106.0, 107.0, 108.0, 109.0],
            "low": [95.0, 96.0, 97.0, 98.0, 99.0],
            "close": [102.0, 103.0, 104.0, 105.0, 106.0],
            "volume": [10000.0, 12000.0, 11000.0, 13000.0, 14000.0],
        }
    )


# ---------------------------------------------------------------------------
# §14.1 정상 데이터 → Validation PASS
# ---------------------------------------------------------------------------


def test_validate_normal_data(normal_ohlcv: pd.DataFrame) -> None:
    result = validate(normal_ohlcv)
    assert result.valid, f"정상 데이터가 실패: {result.errors}"
    assert result.rows_checked == len(normal_ohlcv)


# ---------------------------------------------------------------------------
# §14.2 잘못된 High → Validation FAIL
# ---------------------------------------------------------------------------


def test_validate_high_lt_open(normal_ohlcv: pd.DataFrame) -> None:
    df = normal_ohlcv.copy()
    df.loc[2, "high"] = 90.0  # high < open(102)
    result = validate(df)
    assert not result.valid
    assert any("high" in e for e in result.errors)


# ---------------------------------------------------------------------------
# §14.3 잘못된 Low → Validation FAIL
# ---------------------------------------------------------------------------


def test_validate_low_gt_close(normal_ohlcv: pd.DataFrame) -> None:
    df = normal_ohlcv.copy()
    df.loc[3, "low"] = 110.0  # low > close(105)
    result = validate(df)
    assert not result.valid
    assert any("low" in e for e in result.errors)


# ---------------------------------------------------------------------------
# §14.4 중복 timestamp → Validation FAIL
# ---------------------------------------------------------------------------


def test_validate_duplicate_timestamp(normal_ohlcv: pd.DataFrame) -> None:
    df = normal_ohlcv.copy()
    df.loc[4, "timestamp"] = df.loc[0, "timestamp"]  # 첫 행과 중복
    result = validate(df)
    assert not result.valid
    assert any("중복" in e for e in result.errors)


# ---------------------------------------------------------------------------
# §14.5 NaN → Validation FAIL
# ---------------------------------------------------------------------------


def test_validate_nan(normal_ohlcv: pd.DataFrame) -> None:
    df = normal_ohlcv.copy()
    df.loc[1, "close"] = np.nan
    result = validate(df)
    assert not result.valid
    assert any("NaN" in e for e in result.errors)


# ---------------------------------------------------------------------------
# §14.6 음수 거래량 → Validation FAIL
# ---------------------------------------------------------------------------


def test_validate_negative_volume(normal_ohlcv: pd.DataFrame) -> None:
    df = normal_ohlcv.copy()
    df.loc[2, "volume"] = -500.0
    result = validate(df)
    assert not result.valid
    assert any("volume" in e for e in result.errors)


# ---------------------------------------------------------------------------
# 추가: timestamp 정렬 경고
# ---------------------------------------------------------------------------


def test_validate_unsorted_timestamp(normal_ohlcv: pd.DataFrame) -> None:
    df = normal_ohlcv.iloc[::-1].reset_index(drop=True)
    result = validate(df)
    # 정렬 경고는 warning, valid 여부는 NaN/중복 여부에 따라 다름
    assert any("정렬" in w for w in result.warnings)


# ---------------------------------------------------------------------------
# 추가: 고가 < 저가
# ---------------------------------------------------------------------------


def test_validate_high_lt_low(normal_ohlcv: pd.DataFrame) -> None:
    df = normal_ohlcv.copy()
    df.loc[0, "high"] = 80.0
    df.loc[0, "low"] = 90.0
    result = validate(df)
    assert not result.valid
    assert any("high < low" in e for e in result.errors)


# ---------------------------------------------------------------------------
# 추가: 가격 0 이하
# ---------------------------------------------------------------------------


def test_validate_price_zero_or_negative(normal_ohlcv: pd.DataFrame) -> None:
    df = normal_ohlcv.copy()
    df.loc[3, "close"] = 0.0
    result = validate(df)
    assert not result.valid


# ---------------------------------------------------------------------------
# MarketData 모델
# ---------------------------------------------------------------------------


def test_market_data_valid(normal_ohlcv: pd.DataFrame) -> None:
    md = MarketData(symbol="005930", frame=normal_ohlcv)
    assert md.symbol == "005930"
    assert len(md.frame) == 5


def test_market_data_missing_column() -> None:
    df = pd.DataFrame({"timestamp": [], "open": []})
    with pytest.raises(ValueError, match="컬럼 누락"):
        MarketData(symbol="005930", frame=df)


# ---------------------------------------------------------------------------
# CSVDataProvider
# ---------------------------------------------------------------------------


def test_csv_provider_load() -> None:
    """CSV 파일 → DataFrame 로드 + 타입 캐스팅 검증."""
    with TemporaryDirectory() as tmp:
        csv_path = Path(tmp) / "005930.csv"
        csv_path.write_text(
            "timestamp,open,high,low,close,volume\n"
            "2023-01-02,100.0,105.0,95.0,102.0,10000\n"
            "2023-01-03,101.0,106.0,96.0,103.0,12000\n"
        )

        provider = CSVDataProvider(data_dir=tmp)
        df = provider.load(
            symbol="005930",
            start=datetime(2023, 1, 1),
            end=datetime(2023, 12, 31),
        )

        assert len(df) == 2
        assert df["symbol"].iloc[0] == "005930"
        assert df["open"].dtype == np.float64
        assert pd.api.types.is_string_dtype(df["symbol"])


def test_csv_provider_file_not_found() -> None:
    provider = CSVDataProvider(data_dir="/nonexistent")
    with pytest.raises(FileNotFoundError):
        provider.load(
            symbol="999999",
            start=datetime(2023, 1, 1),
            end=datetime(2023, 12, 31),
        )


def test_csv_provider_date_filter() -> None:
    """시간 범위 필터링 검증."""
    with TemporaryDirectory() as tmp:
        csv_path = Path(tmp) / "005930.csv"
        csv_path.write_text(
            "timestamp,open,high,low,close,volume\n"
            "2023-01-02,100.0,105.0,95.0,102.0,10000\n"
            "2023-01-03,101.0,106.0,96.0,103.0,12000\n"
            "2023-01-04,102.0,107.0,97.0,104.0,11000\n"
        )

        provider = CSVDataProvider(data_dir=tmp)
        df = provider.load(
            symbol="005930",
            start=datetime(2023, 1, 3),
            end=datetime(2023, 1, 3),
        )

        assert len(df) == 1
        assert df["timestamp"].iloc[0] == pd.Timestamp("2023-01-03")


# ---------------------------------------------------------------------------
# ValidationResult
# ---------------------------------------------------------------------------


def test_validation_result_structure() -> None:
    result = ValidationResult(
        valid=False,
        errors=["중복 timestamp: 2023-04-01"],
        warnings=[],
        rows_checked=1240,
    )
    assert not result.valid
    assert len(result.errors) == 1
    assert result.rows_checked == 1240
