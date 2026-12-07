"""Step 0 PIT 보통주 수급 인벤토리·구간 병합 백필 CLI 단위 테스트."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Any, cast
from unittest.mock import patch

import httpx
import pandas as pd
import pytest

from scripts.backfill_pit_flow import (
    _fetch_kis_window,
    _KisFetchContext,
    backfill_missing_spans,
    is_krx_common_stock_code,
    merge_date_spans,
    plan_missing_flow_spans,
    write_flow_manifest,
)
from scripts.backfill_pit_flow import (
    main as backfill_main,
)
from src.collector.investor_flow import PitFundamentalRecord
from src.collector.kis_gate import KisBlockedError, KisCallGate, KisDailyCapError

_WARMUP_DAYS = 45
_MAX_GAP_DAYS = 60
_TOTAL_BARS = 30
_MIN_ADTV_10B = 10_000_000_000.0
_MAX_DEBT_200 = 200.0
_EXPECTED_UNIQUE_TWO = 2
_EXPECTED_MISSING_ONE = 1
_EXPECTED_COV_HALF = 0.5
_EXPECTED_SHA_LEN = 64
_CAP_ON_SECOND_CALL = 2
_HTTP_OK = 200
_EXPECTED_TWO_ATTEMPTS = 2
_HTTP_FORBIDDEN = 403


def test_is_krx_common_stock_code_rejects_preferred_etf_and_alnum() -> None:
    assert is_krx_common_stock_code("005930") is True
    assert is_krx_common_stock_code("005935") is False
    assert is_krx_common_stock_code("0001A0") is False
    assert is_krx_common_stock_code("130730") is False


def test_merge_date_spans_splits_large_gaps_and_pads_warmup() -> None:
    spans = merge_date_spans(
        [date(2020, 3, 2), date(2020, 3, 10), date(2021, 5, 3)],
        warmup_days=_WARMUP_DAYS,
        max_gap_days=_MAX_GAP_DAYS,
    )
    assert spans == [
        (date(2020, 1, 17), date(2020, 3, 10)),
        (date(2021, 3, 19), date(2021, 5, 3)),
    ]


def test_plan_missing_flow_spans_detects_gaps_and_partial_cache_coverage(
    tmp_path: Path,
) -> None:
    idx = pd.bdate_range("2020-01-02", periods=_TOTAL_BARS)
    prices = {
        "005930": pd.DataFrame(
            {
                "open": 50_000.0,
                "high": 50_500.0,
                "low": 49_500.0,
                "close": 50_000.0,
                "volume": 400_000.0,
            },
            index=idx,
        ),
        "000660": pd.DataFrame(
            {
                "open": 80_000.0,
                "high": 80_500.0,
                "low": 79_500.0,
                "close": 80_000.0,
                "volume": 300_000.0,
            },
            index=idx,
        ),
    }
    pit_records = [
        PitFundamentalRecord("005930", date(2020, 1, 1), 100.0, 50.0),
        PitFundamentalRecord("000660", date(2020, 1, 1), 100.0, 80.0),
    ]
    pd.DataFrame({"foreign_net": 1.0, "inst_net": 1.0, "net_sum": 2.0}, index=idx).to_pickle(
        tmp_path / "005930_20200102_20200212.pkl"
    )
    days = [ts.date() for ts in idx[20:]]
    plan = plan_missing_flow_spans(
        prices,
        pit_records,
        days,
        flow_cache_dir=tmp_path,
        top_n=100,
        min_adtv20=_MIN_ADTV_10B,
        max_debt_ratio=_MAX_DEBT_200,
    )
    assert plan.unique_pit_codes == _EXPECTED_UNIQUE_TWO
    assert plan.missing_codes == _EXPECTED_MISSING_ONE
    assert "000660" in plan.missing_spans
    assert plan.avg_daily_coverage == pytest.approx(_EXPECTED_COV_HALF)


def test_backfill_missing_spans_resumes_cleanly_on_daily_cap_and_writes_manifest(
    tmp_path: Path,
) -> None:
    idx = pd.bdate_range("2020-01-02", periods=_TOTAL_BARS)
    prices = {
        "000660": pd.DataFrame(
            {
                "open": 80_000.0,
                "high": 80_500.0,
                "low": 79_500.0,
                "close": 80_000.0,
                "volume": 300_000.0,
            },
            index=idx,
        ),
        "035420": pd.DataFrame(
            {
                "open": 90_000.0,
                "high": 90_500.0,
                "low": 89_500.0,
                "close": 90_000.0,
                "volume": 300_000.0,
            },
            index=idx,
        ),
    }
    pit = [
        PitFundamentalRecord("000660", date(2020, 1, 1), 100.0, 50.0),
        PitFundamentalRecord("035420", date(2020, 1, 1), 100.0, 50.0),
    ]
    plan = plan_missing_flow_spans(
        prices, pit, [ts.date() for ts in idx[20:]], flow_cache_dir=tmp_path
    )
    calls = {"n": 0}

    async def fake_fetch(
        _code: str, _span_start: date, _span_end: date
    ) -> Sequence[dict[str, str]]:
        calls["n"] += 1
        if calls["n"] == _CAP_ON_SECOND_CALL:
            raise KisDailyCapError("daily cap")
        return [
            {
                "stck_bsop_date": "20200130",
                "frgn_ntby_tr_pbmn": "10",
                "orgn_ntby_tr_pbmn": "5",
            }
        ]

    res = asyncio.run(backfill_missing_spans(plan, out_dir=tmp_path, fetch_span=fake_fetch))
    assert res["stopped_reason"] == "daily_cap"
    assert res["saved_files"] == _EXPECTED_MISSING_ONE
    manifest_path = tmp_path / "manifest.json"
    sha = write_flow_manifest(tmp_path, manifest_path)
    assert len(sha) == _EXPECTED_SHA_LEN
    assert json.loads(manifest_path.read_text(encoding="utf-8"))["sha256"] == sha


def test_plan_missing_flow_spans_includes_dart_unfiltered_adtv_top100_stocks(
    tmp_path: Path,
) -> None:
    """Step 0 인벤토리는 DART 미확인/고부채 종목을 포함한 전체 ADTV20 상위 100 보통주를 포함한다."""
    idx = pd.bdate_range("2020-01-02", periods=_TOTAL_BARS)
    base_frame = pd.DataFrame(
        {
            "open": 50_000.0,
            "high": 50_500.0,
            "low": 49_500.0,
            "close": 50_000.0,
            "volume": 400_000.0,
        },
        index=idx,
    )
    prices = {"005930": base_frame, "000660": base_frame.copy()}
    # 000660은 DART 부채비율 300%(>200)이지만 유동성 상위 100 보통주이므로 Step 0에 포함되어야 한다.
    pit_records = [
        PitFundamentalRecord("005930", date(2020, 1, 1), 100.0, 50.0),
        PitFundamentalRecord("000660", date(2020, 1, 1), 100.0, 300.0),
    ]
    pd.DataFrame({"foreign_net": 1.0, "inst_net": 1.0, "net_sum": 2.0}, index=idx).to_pickle(
        tmp_path / "005930_20200102_20200212.pkl"
    )
    plan = plan_missing_flow_spans(
        prices,
        pit_records,
        [ts.date() for ts in idx[20:]],
        flow_cache_dir=tmp_path,
        top_n=100,
        min_adtv20=_MIN_ADTV_10B,
    )
    assert plan.unique_pit_codes == _EXPECTED_UNIQUE_TWO
    assert plan.missing_codes == _EXPECTED_MISSING_ONE
    assert "000660" in plan.missing_spans


def test_fetch_kis_window_retries_http_error_and_raises_on_auth_block(
    tmp_path: Path,
) -> None:
    """일시적 HTTP/JSON 오류는 재시도하고 인증 차단은 KisBlockedError를 발생시켜야 한다."""

    class _FakeClient:
        def __init__(self, responses: list[object]) -> None:
            self._responses = responses
            self.calls = 0

        async def get(self, *_args: object, **_kwargs: object) -> object:
            item = self._responses[self.calls]
            self.calls += 1
            if isinstance(item, Exception):
                raise item
            return item

    class _Resp:
        def __init__(self, status_code: int, payload: dict[str, Any]) -> None:
            self.status_code = status_code
            self._payload = payload

        def json(self) -> dict[str, Any]:
            return self._payload

    ok_resp = _Resp(
        _HTTP_OK,
        {"rt_cd": "0", "output2": [{"stck_bsop_date": "20200130"}]},
    )
    client_retry = _FakeClient([httpx.ConnectTimeout("timeout"), ok_resp])
    ctx = _KisFetchContext(
        client=cast(httpx.AsyncClient, client_retry),
        gate=KisCallGate(
            state_path=tmp_path / "gate_retry.json",
            daily_cap=100,
            min_interval=0.0,
            jitter=0.0,
        ),
        base_url="https://example.test",
        token="tok",
        appkey="key",
        appsecret="sec",
    )

    async def _no_sleep(_sec: float) -> None:
        return None

    with patch("scripts.backfill_pit_flow.asyncio.sleep", side_effect=_no_sleep):
        rows = asyncio.run(_fetch_kis_window(ctx, "005930", date(2020, 1, 30)))
    assert client_retry.calls == _EXPECTED_TWO_ATTEMPTS
    assert rows == [{"stck_bsop_date": "20200130"}]

    block_client = _FakeClient([_Resp(_HTTP_FORBIDDEN, {"msg_cd": "EGW00103"})])
    block_ctx = _KisFetchContext(
        client=cast(httpx.AsyncClient, block_client),
        gate=KisCallGate(
            state_path=tmp_path / "gate_block.json",
            daily_cap=100,
            min_interval=0.0,
            jitter=0.0,
        ),
        base_url="https://example.test",
        token="tok",
        appkey="key",
        appsecret="sec",
    )
    with pytest.raises(KisBlockedError):
        asyncio.run(_fetch_kis_window(block_ctx, "005930", date(2020, 1, 30)))


def test_backfill_main_writes_manifest_even_when_missing_codes_is_zero(
    tmp_path: Path,
) -> None:
    """누락 종목이 0건이어도 --dry-run이 아니면 매니페스트 JSON을 생성해야 한다."""
    idx = pd.bdate_range("2020-01-02", periods=_TOTAL_BARS)
    stock_dir = tmp_path / "stocks"
    flow_dir = tmp_path / "flows"
    stock_dir.mkdir()
    flow_dir.mkdir()
    pd.DataFrame(
        {
            "open": 50_000.0,
            "high": 50_500.0,
            "low": 49_500.0,
            "close": 50_000.0,
            "volume": 400_000.0,
        },
        index=idx,
    ).to_pickle(stock_dir / "005930.pkl")
    pd.DataFrame({"foreign_net": 1.0, "inst_net": 1.0, "net_sum": 2.0}, index=idx).to_pickle(
        flow_dir / "005930_20200102_20200212.pkl"
    )
    pit_path = tmp_path / "pit.json"
    pit_path.write_text("[]", encoding="utf-8")
    manifest_out = tmp_path / "manifest.json"

    backfill_main(
        [
            "--stock-data",
            str(stock_dir),
            "--pit-file",
            str(pit_path),
            "--flow-cache",
            str(flow_dir),
            "--start",
            idx[20].date().isoformat(),
            "--end",
            idx[-1].date().isoformat(),
            "--manifest-out",
            str(manifest_out),
        ]
    )
    assert manifest_out.exists()
