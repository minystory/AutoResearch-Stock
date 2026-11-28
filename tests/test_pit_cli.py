"""PIT CLI 연결 테스트 (filter_pit_fundamentals → run_edge_discovery).

네트워크를 사용하지 않으며, 합성 캐시와 JSON PIT 파일만 사용한다.
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from scripts.run_edge_discovery import apply_pit_universe_filter, load_pit_records
from src.collector.investor_flow import PitFundamentalRecord


def _universe() -> dict[date, list[str]]:
    day = date(2023, 3, 30)
    return {day: ["005930", "000660"]}


def test_load_pit_records_parses_json(tmp_path: Path) -> None:
    pit = tmp_path / "pit.json"
    pit.write_text(
        json.dumps(
            [
                {
                    "code": "005930",
                    "available_date": "2023-03-30",
                    "operating_income": -100.0,
                    "debt_ratio": 50.0,
                },
                {
                    "code": "000660",
                    "available_date": "2023-01-01",
                    "operating_income": 100.0,
                    "debt_ratio": 40.0,
                },
            ]
        ),
        encoding="utf-8",
    )
    records = load_pit_records(str(pit))
    assert [r.code for r in records] == ["005930", "000660"]
    assert records[0].available_date == date(2023, 3, 30)


def test_apply_pit_universe_filter_excludes_loss_maker() -> None:
    # 005930 영업적자 공시 (asof 당일 차단), 000660 정상.
    records = [
        PitFundamentalRecord(
            code="005930",
            available_date=date(2023, 3, 30),
            operating_income=-100.0,
            debt_ratio=50.0,
        ),
        PitFundamentalRecord(
            code="000660",
            available_date=date(2023, 1, 1),
            operating_income=100.0,
            debt_ratio=40.0,
        ),
    ]
    filtered = apply_pit_universe_filter(
        _universe(), records, max_debt_ratio=300.0
    )
    assert filtered[date(2023, 3, 30)] == ["000660"]


def test_apply_pit_universe_filter_drops_empty_day() -> None:
    records = [
        PitFundamentalRecord(
            code="005930",
            available_date=date(2023, 1, 1),
            operating_income=-1.0,
            debt_ratio=10.0,
        ),
        PitFundamentalRecord(
            code="000660",
            available_date=date(2023, 1, 1),
            operating_income=-1.0,
            debt_ratio=10.0,
        ),
    ]
    filtered = apply_pit_universe_filter(
        _universe(), records, max_debt_ratio=300.0
    )
    assert filtered == {}


def test_apply_pit_universe_filter_returns_sorted_list() -> None:
    # universe 값은 정렬된 리스트로 돌려준다 (결정적 실행).
    universe = {date(2023, 3, 30): ["000660", "005930"]}
    records = [
        PitFundamentalRecord(
            code="005930",
            available_date=date(2023, 1, 1),
            operating_income=10.0,
            debt_ratio=10.0,
        ),
    ]
    filtered = apply_pit_universe_filter(
        universe, records, max_debt_ratio=300.0
    )
    assert filtered[date(2023, 3, 30)] == ["000660", "005930"]
    assert isinstance(filtered[date(2023, 3, 30)], list)
