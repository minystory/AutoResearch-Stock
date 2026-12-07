"""IS 가드·DART/수급 커버리지 중단 규칙이 적용된 H-004 CLI(`scripts/run_h004.py`) 테스트."""

from __future__ import annotations

import hashlib
import json
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from scripts.run_h004 import OOS_CUTOFF, main
from src.collector.dart_quarterly_pit import QuarterlyPitRecord

START_DATE_STR = "2016-05-16"
END_DATE_STR = "2018-12-28"
WARMUP_START_STR = "2015-07-01"
REVERSE_START_STR = "2018-01-02"
REVERSE_END_STR = "2017-12-01"

STOCK_COUNT = 22
PARTIAL_FLOW_KEEP = 16
SYNTHETIC_SEED = 88

ETF_PRICE_KRW = 10_000.0
MKT_PRICE_KRW = 30_000.0
STOCK_BASE_PRICE_KRW = 20_000.0
HIGH_BAND = 1.005
LOW_BAND = 0.995
STOCK_VOLUME = 500_000.0  # 20,000 * 500,000 = 100억 (>= 20억)
ETF_VOLUME = 5_000_000.0
FLOW_BASE_LEVEL = 300.0
FLOW_RANK_STEP = 10.0
HALF_RATIO = 0.5
EXPECTED_ONE_ROW = 1
MIN_FLOW_COVERAGE_VAL = 0.98
PASSING_DART_COVERAGE = 0.98
LOW_DART_COVERAGE = 0.90

QUARTER_FILING_SPECS: tuple[tuple[str, int, int], ...] = (
    ("11011", 3, 25),
    ("11013", 5, 14),
    ("11012", 8, 12),
    ("11014", 11, 14),
)


def _write_ohlcv_pkl(path: Path, idx: pd.DatetimeIndex, closes: np.ndarray, vol: float) -> None:
    """단일 종목/ETF OHLCV 피클을 저장한다."""
    pd.DataFrame(
        {
            "open": closes,
            "high": closes * HIGH_BAND,
            "low": closes * LOW_BAND,
            "close": closes,
            "volume": np.full(len(idx), vol, dtype=float),
        },
        index=idx,
    ).to_pickle(path)


def _build_quarterly_records(codes: list[str]) -> list[dict[str, object]]:
    """2015~2018년 분기·연간 PIT 레코드(4Q 역산용 Q3 누적 포함)를 생성한다."""
    rows: list[dict[str, object]] = []
    for year in range(2015, 2019):
        for reprt_code, mm, dd in QUARTER_FILING_SPECS:
            avail = date(year, mm, dd) if reprt_code != "11011" else date(year + 1, mm, dd)
            rcept_no = avail.strftime("%Y%m%d") + "000001"
            for rank_idx, code in enumerate(codes):
                equity = float((STOCK_COUNT - rank_idx) * 1_000_000_000)
                oi = float((STOCK_COUNT - rank_idx) * 50_000_000)
                oi_prev = float((STOCK_COUNT - rank_idx) * 20_000_000)
                if reprt_code == "11011":
                    oi *= 4.0
                    oi_prev *= 4.0
                oi_add = oi * 3.0 if reprt_code == "11014" else oi
                oi_prev_add = oi_prev * 3.0 if reprt_code == "11014" else oi_prev
                rec = QuarterlyPitRecord(
                    code=code,
                    bsns_year=year,
                    reprt_code=reprt_code,
                    fs_div="CFS",
                    rcept_no=rcept_no,
                    available_date=avail,
                    operating_income=oi,
                    operating_income_prev=oi_prev,
                    operating_income_add=oi_add,
                    operating_income_prev_add=oi_prev_add,
                    equity=equity,
                    liabilities=equity * 0.5,
                    debt_ratio=50.0,
                )
                rows.append(rec.to_dict())
    return rows


def _write_synthetic_h004_env(
    root: Path,
    *,
    dart_coverage: float = PASSING_DART_COVERAGE,
    with_flow_for_all: bool = True,
) -> dict[str, Path | str]:
    """H-004 E2E 테스트용 OHLCV·분기 DART JSON/manifest·수급 캐시 환경을 생성한다."""
    idx = pd.bdate_range(WARMUP_START_STR, END_DATE_STR)
    t_arr = np.arange(len(idx), dtype=float)
    rng = np.random.default_rng(SYNTHETIC_SEED)

    etf_dir = root / "etf"
    stock_dir = root / "stocks"
    flow_dir = root / "flows"
    etf_dir.mkdir(parents=True, exist_ok=True)
    stock_dir.mkdir(parents=True, exist_ok=True)
    flow_dir.mkdir(parents=True, exist_ok=True)

    _write_ohlcv_pkl(
        etf_dir / "130730.pkl", idx, ETF_PRICE_KRW * np.exp(0.00005 * t_arr), ETF_VOLUME
    )
    mkt_close = MKT_PRICE_KRW * np.exp(0.0001 * t_arr + rng.normal(0.0, 0.002, len(idx)))
    mkt_path = root / "102110.pkl"
    _write_ohlcv_pkl(mkt_path, idx, mkt_close, ETF_VOLUME)

    codes = [f"000{idx_c:02d}0" for idx_c in range(1, STOCK_COUNT + 1)]
    span_s = idx[0].strftime("%Y%m%d")
    span_e = idx[-1].strftime("%Y%m%d")

    for rank_idx, code in enumerate(codes):
        drift = 0.0012 - rank_idx * 0.00008
        closes = np.round(
            STOCK_BASE_PRICE_KRW
            * np.exp(drift * t_arr + np.cumsum(rng.normal(0.0, 0.0015, len(idx))))
        )
        _write_ohlcv_pkl(stock_dir / f"{code}.pkl", idx, closes, STOCK_VOLUME)
        if with_flow_for_all or rank_idx < PARTIAL_FLOW_KEEP:
            base_flow = max(-50.0, FLOW_BASE_LEVEL - FLOW_RANK_STEP * rank_idx)
            net = base_flow * (closes / STOCK_BASE_PRICE_KRW)
            pd.DataFrame(
                {
                    "foreign_net": net * HALF_RATIO,
                    "inst_net": net * HALF_RATIO,
                    "net_sum": net,
                },
                index=idx,
            ).to_pickle(flow_dir / f"{code}_{span_s}_{span_e}.pkl")

    dart_path = root / "dart_quarterly.json"
    dart_bytes = json.dumps(_build_quarterly_records(codes), ensure_ascii=False).encode("utf-8")
    dart_path.write_bytes(dart_bytes)
    manifest_path = dart_path.with_suffix(".manifest.json")
    manifest_path.write_text(
        json.dumps(
            {
                "coverage": dart_coverage,
                "sha256": hashlib.sha256(dart_bytes).hexdigest(),
            }
        ),
        encoding="utf-8",
    )
    return {
        "etf": etf_dir,
        "stocks": stock_dir,
        "market": mkt_path,
        "dart": dart_path,
        "manifest": manifest_path,
        "flow": flow_dir,
        "out": root / "h004_report.md",
        "json": root / "h004_report.json",
        "ledger": root / "ledger.jsonl",
        "start": START_DATE_STR,
        "end": END_DATE_STR,
    }


def _cli_args(
    paths: dict[str, Path | str],
    *,
    start_override: str | None = None,
    end_override: str | None = None,
) -> list[str]:
    """테스트용 ``scripts.run_h004.main`` CLI 인자 리스트를 생성한다."""
    return [
        "--etf-data",
        str(paths["etf"]),
        "--stock-data",
        str(paths["stocks"]),
        "--market-file",
        str(paths["market"]),
        "--dart-quarterly",
        str(paths["dart"]),
        "--flow-cache",
        str(paths["flow"]),
        "--start",
        start_override if start_override is not None else str(paths["start"]),
        "--end",
        end_override if end_override is not None else str(paths["end"]),
        "--out",
        str(paths["out"]),
        "--json-out",
        str(paths["json"]),
        "--ledger",
        str(paths["ledger"]),
    ]


def test_run_h004_blocks_oos_range_and_reversed_dates_before_ledger(tmp_path: Path) -> None:
    """`--allow-oos` 없는 OOS 기간 및 역전 일자는 원장 기록 전 SystemExit로 차단해야 한다."""
    paths = _write_synthetic_h004_env(tmp_path)
    ledger = Path(paths["ledger"])

    with pytest.raises(SystemExit, match="OOS"):
        main(_cli_args(paths, end_override=OOS_CUTOFF.isoformat()))
    assert not ledger.exists()

    with pytest.raises(SystemExit, match="start"):
        main(_cli_args(paths, start_override=REVERSE_START_STR, end_override=REVERSE_END_STR))
    assert not ledger.exists()


def test_run_h004_aborts_before_ledger_on_low_dart_or_flow_coverage(tmp_path: Path) -> None:
    """DART 커버리지(<95%)·매니페스트 누락/해시 불일치·수급 미달(<98%) 시 원장 전 중단한다."""
    low_dart = _write_synthetic_h004_env(tmp_path / "low_dart", dart_coverage=LOW_DART_COVERAGE)
    with pytest.raises(SystemExit, match="DART coverage"):
        main(_cli_args(low_dart))
    assert not Path(low_dart["ledger"]).exists()

    bad_hash = _write_synthetic_h004_env(tmp_path / "bad_hash")
    bad_manifest = Path(bad_hash["manifest"])
    bad_manifest.write_text(
        json.dumps({"coverage": PASSING_DART_COVERAGE, "sha256": "0" * 64}),
        encoding="utf-8",
    )
    with pytest.raises(SystemExit, match="sha256"):
        main(_cli_args(bad_hash))
    assert not Path(bad_hash["ledger"]).exists()

    missing_manifest = _write_synthetic_h004_env(tmp_path / "missing_manifest")
    Path(missing_manifest["manifest"]).unlink()
    with pytest.raises(SystemExit, match="Missing DART manifest"):
        main(_cli_args(missing_manifest))
    assert not Path(missing_manifest["ledger"]).exists()

    low_flow = _write_synthetic_h004_env(tmp_path / "low_flow", with_flow_for_all=False)
    with pytest.raises(SystemExit, match="flow coverage"):
        main(_cli_args(low_flow))
    assert not Path(low_flow["ledger"]).exists()


def test_run_h004_end_to_end_is_writes_markdown_json_and_single_ledger_row(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """정상 IS 환경 E2E 실행 시 JSON·Markdown·원장 1행·표준출력 요약을 생성해야 한다."""
    paths = _write_synthetic_h004_env(tmp_path)
    main(_cli_args(paths))

    out_lines = capsys.readouterr().out.strip().splitlines()
    assert len(out_lines) == EXPECTED_ONE_ROW
    stdout_obj = json.loads(out_lines[0])
    assert stdout_obj["hypothesis_id"] == "H-004"
    assert stdout_obj["n_trials"] == EXPECTED_ONE_ROW

    payload = json.loads(Path(paths["json"]).read_text(encoding="utf-8"))
    assert payload["hypothesis_id"] == "H-004"
    assert payload["executor_mode"] == "paper_only"
    assert payload["allow_oos"] is False
    assert payload["flow_coverage"] >= MIN_FLOW_COVERAGE_VAL
    assert "pure_pead_summary" in payload
    assert "benchmark_net_return_pct" in payload
    assert payload["n_trials"] == EXPECTED_ONE_ROW

    md_text = Path(paths["out"]).read_text(encoding="utf-8")
    assert "H-004" in md_text
    assert "pure_pead" in md_text
    assert "102110" in md_text

    assert len(Path(paths["ledger"]).read_text(encoding="utf-8").splitlines()) == EXPECTED_ONE_ROW
