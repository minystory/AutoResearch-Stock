"""IS 가드·QMJ/MCap/수급 커버리지 중단 규칙이 적용된 H-005 CLI(`scripts/run_h005.py`) 테스트."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from scripts.run_h005 import (
    MIN_FLOW_COVERAGE,
    MIN_MCAP_COVERAGE,
    MIN_QMJ_COVERAGE,
    OOS_CUTOFF,
    main,
)
from src.collector.dart_qmj_pit import QmjPitRecord, ShareCountPitRecord
from src.research.allocator_validation import config_fingerprint
from src.research.h005_validation import H005Config

WARMUP_START_STR = "2015-01-02"
START_DATE_STR = "2016-05-16"
SHORT_START_DATE_STR = "2018-01-02"
END_DATE_STR = "2018-12-28"
POST_END_DATE_STR = "2024-01-05"
REVERSE_START_STR = "2018-01-02"
REVERSE_END_STR = "2017-12-01"
IS_YEARS: tuple[int, ...] = (2014, 2015, 2016, 2017, 2018)
POST_END_YEAR = 2024
BASE_FISCAL_YEAR = 2014

SEED_STOCK_COUNT = 36
EXTRA_NON_SEED_COUNT = 4
PARTIAL_FLOW_KEEP = 24
SYNTHETIC_SEED = 97

ETF_PRICE_KRW = 10_000.0
MKT_PRICE_KRW = 30_000.0
STOCK_BASE_PRICE_KRW = 20_000.0
HIGH_BAND = 1.005
LOW_BAND = 0.995
STOCK_VOLUME = 500_000.0
ETF_VOLUME = 5_000_000.0
FLOW_BASE_LEVEL = 350.0
FLOW_RANK_STEP = 12.0
HALF_RATIO = 0.5
SPLIT_MULTIPLIER = 2.0

EXPECTED_ONE_ROW = 1
EXPECTED_JITTER_COUNT = 4
PASSING_COVERAGE = 0.98
LOW_COVERAGE = 0.90
BASE_DEBT_RATIO_PCT = 40.0
DEBT_RATIO_STEP_PCT = 1.5
PCT_SCALE = 100.0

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


def _build_qmj_records(codes: list[str]) -> list[dict[str, object]]:
    """2014~2018년(OOS 이후 포함) QMJ 3대 기둥 전체 PIT 레코드를 생성한다."""
    rows: list[dict[str, object]] = []
    for year in (*IS_YEARS, POST_END_YEAR):
        for reprt_code, mm, dd in QUARTER_FILING_SPECS:
            avail = date(year, mm, dd) if reprt_code != "11011" else date(year + 1, mm, dd)
            rcept_no = avail.strftime("%Y%m%d") + "000001"
            for rank_idx, code in enumerate(codes):
                scale = float(SEED_STOCK_COUNT - rank_idx)
                equity = scale * 1_000_000_000.0
                debt_ratio = BASE_DEBT_RATIO_PCT + rank_idx * DEBT_RATIO_STEP_PCT
                liabilities = equity * (debt_ratio / PCT_SCALE)
                assets = equity + liabilities
                growth_boost = (
                    1.0 + 0.03 * (year - BASE_FISCAL_YEAR) + 0.01 * ((rank_idx + year) % 3)
                )
                oi = scale * 40_000_000.0 * growth_boost
                oi_prev = scale * 30_000_000.0
                ni = oi * 0.75
                ni_prev = oi_prev * 0.75
                rev = assets * 0.25
                rev_prev = assets * 0.22
                if reprt_code == "11011":
                    oi *= 4.0
                    oi_prev *= 4.0
                    ni *= 4.0
                    ni_prev *= 4.0
                    rev *= 4.0
                    rev_prev *= 4.0
                mult_add = 3.0 if reprt_code == "11014" else (2.0 if reprt_code == "11012" else 1.0)
                rec = QmjPitRecord(
                    code=code,
                    bsns_year=year,
                    reprt_code=reprt_code,
                    fs_div="CFS",
                    rcept_no=rcept_no,
                    available_date=avail,
                    assets=assets,
                    liabilities=liabilities,
                    equity=equity,
                    debt_ratio=debt_ratio,
                    revenue=rev,
                    revenue_prev=rev_prev,
                    revenue_add=rev * mult_add,
                    revenue_prev_add=rev_prev * mult_add,
                    operating_income=oi,
                    operating_income_prev=oi_prev,
                    operating_income_add=oi * mult_add,
                    operating_income_prev_add=oi_prev * mult_add,
                    net_income=ni,
                    net_income_prev=ni_prev,
                    net_income_add=ni * mult_add,
                    net_income_prev_add=ni_prev * mult_add,
                )
                rows.append(rec.to_dict())
    return rows


def _build_share_records(codes: list[str]) -> list[dict[str, object]]:
    """보통주 발행주식총수 PIT 레코드 목록(인과 절단 검증용 OOS 레코드 포함)을 생성한다."""
    rows: list[dict[str, object]] = []
    for year in (*IS_YEARS, POST_END_YEAR):
        for reprt_code, mm, dd in QUARTER_FILING_SPECS:
            avail = date(year, mm, dd) if reprt_code != "11011" else date(year + 1, mm, dd)
            rcept_no = avail.strftime("%Y%m%d") + "000002"
            for rank_idx, code in enumerate(codes):
                base_shares = float((SEED_STOCK_COUNT - rank_idx) * 2_000_000)
                shares = base_shares / SPLIT_MULTIPLIER if rank_idx == 0 else base_shares
                rec = ShareCountPitRecord(
                    code=code,
                    bsns_year=year,
                    reprt_code=reprt_code,
                    rcept_no=rcept_no,
                    available_date=avail,
                    common_shares=shares,
                )
                rows.append(rec.to_dict())
    return rows


def _write_synthetic_h005_env(
    root: Path,
    *,
    qmj_coverage: float = PASSING_COVERAGE,
    mcap_coverage: float = PASSING_COVERAGE,
    with_flow_for_all: bool = True,
) -> dict[str, Path | str]:
    """H-005 E2E 테스트용 OHLCV·QMJ JSON/manifest·PIT MCap JSON/manifest·수급 캐시를 생성한다."""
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
        etf_dir / "130730.pkl", idx, ETF_PRICE_KRW * np.exp(0.00006 * t_arr), ETF_VOLUME
    )
    mkt_close = MKT_PRICE_KRW * np.exp(0.0002 * t_arr + rng.normal(0.0, 0.002, len(idx)))
    mkt_path = root / "102110.pkl"
    _write_ohlcv_pkl(mkt_path, idx, mkt_close, ETF_VOLUME)

    seed_codes = [f"000{idx_c:02d}0" for idx_c in range(1, SEED_STOCK_COUNT + 1)]
    span_s = idx[0].strftime("%Y%m%d")
    span_e = idx[-1].strftime("%Y%m%d")

    unadjusted_closes: dict[str, dict[str, float]] = {}
    for rank_idx, code in enumerate(seed_codes):
        drift = 0.0009 - rank_idx * 0.00004
        closes = np.round(
            STOCK_BASE_PRICE_KRW
            * np.exp(drift * t_arr + np.cumsum(rng.normal(0.0, 0.0018, len(idx))))
        )
        _write_ohlcv_pkl(stock_dir / f"{code}.pkl", idx, closes, STOCK_VOLUME)

        px_mult = SPLIT_MULTIPLIER if rank_idx == 0 else 1.0
        code_unadj = {
            ts.date().isoformat(): float(px * px_mult) for ts, px in zip(idx, closes, strict=True)
        }
        code_unadj[POST_END_DATE_STR] = float(closes[-1] * px_mult * 1.1)
        unadjusted_closes[code] = code_unadj

        if with_flow_for_all or rank_idx < PARTIAL_FLOW_KEEP:
            base_flow = max(-80.0, FLOW_BASE_LEVEL - FLOW_RANK_STEP * rank_idx)
            net = base_flow * (closes / STOCK_BASE_PRICE_KRW)
            pd.DataFrame(
                {
                    "foreign_net": net * HALF_RATIO,
                    "inst_net": net * HALF_RATIO,
                    "net_sum": net,
                },
                index=idx,
            ).to_pickle(flow_dir / f"{code}_{span_s}_{span_e}.pkl")

    for extra_idx in range(1, EXTRA_NON_SEED_COUNT + 1):
        extra_code = f"009{extra_idx:02d}0"
        extra_closes = np.round(STOCK_BASE_PRICE_KRW * np.exp(0.0001 * t_arr))
        _write_ohlcv_pkl(stock_dir / f"{extra_code}.pkl", idx, extra_closes, STOCK_VOLUME)

    qmj_path = root / "dart_pit_qmj.json"
    qmj_bytes = json.dumps(_build_qmj_records(seed_codes), ensure_ascii=False).encode("utf-8")
    qmj_path.write_bytes(qmj_bytes)
    qmj_manifest = qmj_path.with_suffix(".manifest.json")
    qmj_manifest.write_text(
        json.dumps(
            {
                "coverage": qmj_coverage,
                "sha256": hashlib.sha256(qmj_bytes).hexdigest(),
            }
        ),
        encoding="utf-8",
    )

    mcap_path = root / "pit_mcap.json"
    mcap_payload = {
        "schema_version": "1",
        "as_of": END_DATE_STR,
        "seed_codes": seed_codes,
        "coverage": mcap_coverage,
        "share_records": _build_share_records(seed_codes),
        "unadjusted_closes": unadjusted_closes,
    }
    mcap_bytes = json.dumps(mcap_payload, ensure_ascii=False).encode("utf-8")
    mcap_path.write_bytes(mcap_bytes)
    mcap_manifest = mcap_path.with_suffix(".manifest.json")
    mcap_manifest.write_text(
        json.dumps(
            {
                "coverage": mcap_coverage,
                "sha256": hashlib.sha256(mcap_bytes).hexdigest(),
            }
        ),
        encoding="utf-8",
    )

    return {
        "etf": etf_dir,
        "stocks": stock_dir,
        "market": mkt_path,
        "qmj": qmj_path,
        "qmj_manifest": qmj_manifest,
        "mcap": mcap_path,
        "mcap_manifest": mcap_manifest,
        "flow": flow_dir,
        "out": root / "h005_report.md",
        "json": root / "h005_report.json",
        "ledger": root / "ledger.jsonl",
        "start": START_DATE_STR,
        "end": END_DATE_STR,
    }


def _cli_args(
    paths: dict[str, Path | str],
    *,
    start_override: str | None = None,
    end_override: str | None = None,
    qmj_manifest_override: Path | None = None,
    mcap_manifest_override: Path | None = None,
) -> list[str]:
    """테스트용 ``scripts.run_h005.main`` CLI 인자 리스트를 생성한다."""
    argv = [
        "--etf-data",
        str(paths["etf"]),
        "--stock-data",
        str(paths["stocks"]),
        "--market-file",
        str(paths["market"]),
        "--dart-qmj",
        str(paths["qmj"]),
        "--pit-mcap",
        str(paths["mcap"]),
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
    if qmj_manifest_override is not None:
        argv.extend(["--qmj-manifest", str(qmj_manifest_override)])
    if mcap_manifest_override is not None:
        argv.extend(["--mcap-manifest", str(mcap_manifest_override)])
    return argv


def test_run_h005_blocks_oos_and_reversed_dates_before_ledger(tmp_path: Path) -> None:
    """`--allow-oos` 없는 OOS 기간 및 역전 일자는 원장 기록 전 SystemExit로 차단해야 한다."""
    paths = _write_synthetic_h005_env(tmp_path)
    ledger = Path(paths["ledger"])

    with pytest.raises(SystemExit, match="OOS"):
        main(_cli_args(paths, end_override=OOS_CUTOFF.isoformat()))
    assert not ledger.exists()

    with pytest.raises(SystemExit, match="start"):
        main(_cli_args(paths, start_override=REVERSE_START_STR, end_override=REVERSE_END_STR))
    assert not ledger.exists()


def test_run_h005_aborts_before_ledger_on_qmj_mcap_or_flow_manifest_defects(
    tmp_path: Path,
) -> None:
    """QMJ/MCap 커버리지(<95%)·매니페스트 누락/해시 불일치·수급 미달(<98%) 시 원장 전 중단."""
    low_qmj = _write_synthetic_h005_env(tmp_path / "low_qmj", qmj_coverage=LOW_COVERAGE)
    with pytest.raises(SystemExit, match="DART QMJ coverage"):
        main(_cli_args(low_qmj))
    assert not Path(low_qmj["ledger"]).exists()

    bad_qmj_hash = _write_synthetic_h005_env(tmp_path / "bad_qmj_hash")
    Path(bad_qmj_hash["qmj_manifest"]).write_text(
        json.dumps({"coverage": PASSING_COVERAGE, "sha256": "0" * 64}),
        encoding="utf-8",
    )
    with pytest.raises(SystemExit, match="sha256"):
        main(_cli_args(bad_qmj_hash))
    assert not Path(bad_qmj_hash["ledger"]).exists()

    missing_qmj_manifest = _write_synthetic_h005_env(tmp_path / "missing_qmj_manifest")
    Path(missing_qmj_manifest["qmj_manifest"]).unlink()
    with pytest.raises(SystemExit, match="Missing DART QMJ manifest"):
        main(_cli_args(missing_qmj_manifest))
    assert not Path(missing_qmj_manifest["ledger"]).exists()

    low_mcap = _write_synthetic_h005_env(tmp_path / "low_mcap", mcap_coverage=LOW_COVERAGE)
    with pytest.raises(SystemExit, match="PIT MCap coverage"):
        main(_cli_args(low_mcap))
    assert not Path(low_mcap["ledger"]).exists()

    bad_mcap_hash = _write_synthetic_h005_env(tmp_path / "bad_mcap_hash")
    Path(bad_mcap_hash["mcap_manifest"]).write_text(
        json.dumps({"coverage": PASSING_COVERAGE, "sha256": "f" * 64}),
        encoding="utf-8",
    )
    with pytest.raises(SystemExit, match="sha256"):
        main(_cli_args(bad_mcap_hash))
    assert not Path(bad_mcap_hash["ledger"]).exists()

    missing_mcap_manifest = _write_synthetic_h005_env(tmp_path / "missing_mcap_manifest")
    Path(missing_mcap_manifest["mcap_manifest"]).unlink()
    with pytest.raises(SystemExit, match="Missing PIT MCap manifest"):
        main(_cli_args(missing_mcap_manifest))
    assert not Path(missing_mcap_manifest["ledger"]).exists()

    low_flow = _write_synthetic_h005_env(tmp_path / "low_flow", with_flow_for_all=False)
    with pytest.raises(SystemExit, match="flow coverage"):
        main(_cli_args(low_flow))
    assert not Path(low_flow["ledger"]).exists()


def test_run_h005_end_to_end_is_writes_markdown_json_and_single_ledger_row(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """정상 IS 환경(비시드 추가 종목 포함) E2E 실행 시 산출물·원장 1행·표준출력 요약을 생성한다."""
    paths = _write_synthetic_h005_env(tmp_path)
    main(_cli_args(paths))

    out_lines = capsys.readouterr().out.strip().splitlines()
    assert len(out_lines) == EXPECTED_ONE_ROW
    stdout_obj = json.loads(out_lines[0])
    assert stdout_obj["hypothesis_id"] == "H-005"
    assert stdout_obj["executor_mode"] == "paper_only"
    assert stdout_obj["qmj_coverage"] >= MIN_QMJ_COVERAGE
    assert stdout_obj["mcap_coverage"] >= MIN_MCAP_COVERAGE
    assert stdout_obj["flow_coverage"] >= MIN_FLOW_COVERAGE
    assert "stage1_passed" in stdout_obj
    assert "stage2_passed" in stdout_obj
    assert stdout_obj["n_trials"] == EXPECTED_ONE_ROW
    assert "sharpe_ratio" in stdout_obj
    assert "dsr" in stdout_obj

    expected_fp = config_fingerprint(asdict(H005Config()))
    payload = json.loads(Path(paths["json"]).read_text(encoding="utf-8"))
    assert payload["hypothesis_id"] == "H-005"
    assert payload["executor_mode"] == "paper_only"
    assert payload["allow_oos"] is False
    assert payload["qmj_coverage"] == PASSING_COVERAGE
    assert payload["mcap_coverage"] == PASSING_COVERAGE
    assert payload["flow_coverage"] >= MIN_FLOW_COVERAGE
    assert payload["start"] == START_DATE_STR
    assert payload["end"] == END_DATE_STR
    assert "pure_qmj_summary" in payload
    assert "benchmark_net_return_pct" in payload
    assert len(payload["jitter_outputs"]) == EXPECTED_JITTER_COUNT
    assert payload["n_trials"] == EXPECTED_ONE_ROW
    assert payload["config_fingerprint"] == expected_fp

    md_text = Path(paths["out"]).read_text(encoding="utf-8")
    assert "H-005" in md_text
    assert "pure_qmj" in md_text
    assert "102110" in md_text
    assert expected_fp in md_text
    assert "DART QMJ Coverage" in md_text
    assert "PIT MCap Coverage" in md_text
    assert "PIT Flow Coverage" in md_text
    for jitter_key in ("k20_b40", "k30_b40", "k25_b35", "k25_b45"):
        assert jitter_key in md_text

    ledger_lines = Path(paths["ledger"]).read_text(encoding="utf-8").splitlines()
    assert len(ledger_lines) == EXPECTED_ONE_ROW
    ledger_row = json.loads(ledger_lines[0])
    assert ledger_row["hypothesis_id"] == "H-005"
    assert ledger_row["config_fingerprint"] == expected_fp
    assert ledger_row["n_trials"] == EXPECTED_ONE_ROW


def test_run_h005_supports_explicit_manifest_paths(tmp_path: Path) -> None:
    """``--qmj-manifest`` 및 ``--mcap-manifest`` 명시 경로 오버라이드를 정상 검증한다."""
    paths = _write_synthetic_h005_env(tmp_path)
    custom_dir = tmp_path / "custom_manifests"
    custom_dir.mkdir(parents=True, exist_ok=True)

    custom_qmj_manifest = custom_dir / "qmj_custom.json"
    custom_mcap_manifest = custom_dir / "mcap_custom.json"
    custom_qmj_manifest.write_text(
        Path(paths["qmj_manifest"]).read_text(encoding="utf-8"), encoding="utf-8"
    )
    custom_mcap_manifest.write_text(
        Path(paths["mcap_manifest"]).read_text(encoding="utf-8"), encoding="utf-8"
    )
    Path(paths["qmj_manifest"]).unlink()
    Path(paths["mcap_manifest"]).unlink()

    main(
        _cli_args(
            paths,
            start_override=SHORT_START_DATE_STR,
            qmj_manifest_override=custom_qmj_manifest,
            mcap_manifest_override=custom_mcap_manifest,
        )
    )
    assert Path(paths["json"]).exists()
    assert len(Path(paths["ledger"]).read_text(encoding="utf-8").splitlines()) == EXPECTED_ONE_ROW
