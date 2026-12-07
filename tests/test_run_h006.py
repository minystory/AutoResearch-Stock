"""IS 가드·QMJ/MCap/수급 커버리지 중단 규칙이 적용된 H-006 CLI(`scripts/run_h006.py`) 테스트."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from scripts.run_h006 import (
    MIN_FLOW_COVERAGE,
    MIN_MCAP_COVERAGE,
    MIN_QMJ_COVERAGE,
    OOS_CUTOFF,
    main,
)
from src.collector.dart_qmj_pit import QmjPitRecord, ShareCountPitRecord
from src.research.allocator_validation import config_fingerprint
from src.research.h006_validation import H006Config

WARMUP_START_STR = "2015-01-02"
START_DATE_STR = "2016-05-16"
SHORT_START_DATE_STR = "2018-01-02"
END_DATE_STR = "2018-12-28"
POST_END_DATE_STR = "2024-01-05"
REVERSE_START_STR = "2018-01-02"
REVERSE_END_STR = "2017-12-01"
IS_YEARS: tuple[int, ...] = (2014, 2015, 2016, 2017, 2018)
OOS_YEARS: tuple[int, ...] = (2021, 2022, 2023, 2024)
POST_END_YEAR = 2024
BASE_FISCAL_YEAR = 2014

SEED_STOCK_COUNT = 36
# 시드 36개보다 많은 비대상 가격 피클(40개)로 전 종목 분모 MCap 커버리지(<0.5) 통과 여부를 검증한다.
EXTRA_NON_SEED_COUNT = 40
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


@dataclass(frozen=True, slots=True)
class _SyntheticEnvSpec:
    """합성 H-006 CLI 테스트 환경 생성 옵션."""

    qmj_coverage: float = PASSING_COVERAGE
    mcap_coverage: float = PASSING_COVERAGE
    with_flow_for_all: bool = True
    extra_non_seed_count: int = EXTRA_NON_SEED_COUNT
    warmup_start_str: str = WARMUP_START_STR
    start_str: str = START_DATE_STR
    end_str: str = END_DATE_STR
    years: tuple[int, ...] = (*IS_YEARS, POST_END_YEAR)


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


def _build_qmj_records(
    codes: list[str],
    *,
    years: tuple[int, ...],
) -> list[dict[str, object]]:
    """지정 연도 범위의 QMJ 안전망 검증용 PIT 재무 레코드를 생성한다."""
    rows: list[dict[str, object]] = []
    for year in years:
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


def _build_share_records(
    codes: list[str],
    *,
    years: tuple[int, ...],
) -> list[dict[str, object]]:
    """보통주 발행주식총수 PIT 레코드 목록(인과 절단 검증용 OOS 레코드 포함)을 생성한다."""
    rows: list[dict[str, object]] = []
    for year in years:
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


def _write_synthetic_h006_env(
    root: Path,
    spec: _SyntheticEnvSpec | None = None,
) -> dict[str, Path | str]:
    """H-006 E2E 테스트용 OHLCV·QMJ JSON/manifest·PIT MCap JSON/manifest·수급 캐시를 생성한다."""
    cfg_spec = spec or _SyntheticEnvSpec()
    idx = pd.bdate_range(cfg_spec.warmup_start_str, cfg_spec.end_str)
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

        if cfg_spec.with_flow_for_all or rank_idx < PARTIAL_FLOW_KEEP:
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

    for extra_idx in range(1, cfg_spec.extra_non_seed_count + 1):
        extra_code = f"009{extra_idx:02d}0"
        extra_closes = np.round(STOCK_BASE_PRICE_KRW * np.exp(0.0001 * t_arr))
        _write_ohlcv_pkl(stock_dir / f"{extra_code}.pkl", idx, extra_closes, STOCK_VOLUME)

    qmj_path = root / "dart_pit_qmj.json"
    qmj_bytes = json.dumps(
        _build_qmj_records(seed_codes, years=cfg_spec.years), ensure_ascii=False
    ).encode("utf-8")
    qmj_path.write_bytes(qmj_bytes)
    qmj_manifest = qmj_path.with_suffix(".manifest.json")
    qmj_manifest.write_text(
        json.dumps(
            {
                "coverage": cfg_spec.qmj_coverage,
                "sha256": hashlib.sha256(qmj_bytes).hexdigest(),
            }
        ),
        encoding="utf-8",
    )

    mcap_path = root / "pit_mcap.json"
    mcap_payload = {
        "schema_version": "1",
        "as_of": cfg_spec.end_str,
        "seed_codes": seed_codes,
        "coverage": cfg_spec.mcap_coverage,
        "share_records": _build_share_records(seed_codes, years=cfg_spec.years),
        "unadjusted_closes": unadjusted_closes,
    }
    mcap_bytes = json.dumps(mcap_payload, ensure_ascii=False).encode("utf-8")
    mcap_path.write_bytes(mcap_bytes)
    mcap_manifest = mcap_path.with_suffix(".manifest.json")
    mcap_manifest.write_text(
        json.dumps(
            {
                "coverage": cfg_spec.mcap_coverage,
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
        "out": root / "h006_report.md",
        "json": root / "h006_report.json",
        "ledger": root / "ledger.jsonl",
        "start": cfg_spec.start_str,
        "end": cfg_spec.end_str,
    }


def _cli_args(
    paths: dict[str, Path | str],
    *,
    start_override: str | None = None,
    end_override: str | None = None,
    extra_args: Sequence[str] = (),
) -> list[str]:
    """테스트용 ``scripts.run_h006.main`` CLI 인자 리스트를 생성한다."""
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
    argv.extend(extra_args)
    return argv


def _assert_stdout_summary(raw_stdout: str) -> None:
    """표준출력 1줄 JSON 요약 형식을 검증한다."""
    out_lines = raw_stdout.strip().splitlines()
    assert len(out_lines) == EXPECTED_ONE_ROW
    stdout_obj = json.loads(out_lines[0])
    assert stdout_obj["hypothesis_id"] == "H-006"
    assert stdout_obj["executor_mode"] == "paper_only"
    assert stdout_obj["qmj_coverage"] >= MIN_QMJ_COVERAGE
    assert stdout_obj["mcap_coverage"] >= MIN_MCAP_COVERAGE
    assert stdout_obj["flow_coverage"] >= MIN_FLOW_COVERAGE
    assert "stage1_passed" in stdout_obj
    assert "stage2_passed" in stdout_obj
    assert stdout_obj["n_trials"] == EXPECTED_ONE_ROW
    assert "sharpe_ratio" in stdout_obj
    assert "dsr" in stdout_obj


def _assert_json_payload(json_path: Path, expected_fp: str) -> None:
    """JSON 리포트의 엄격한 직렬화(NaN/Inf 금지)와 H-006 필수 필드를 검증한다."""
    raw_json_text = json_path.read_text(encoding="utf-8")
    payload = json.loads(
        raw_json_text,
        parse_constant=lambda token: (_ for _ in ()).throw(ValueError(f"NaN/Inf found: {token}")),
    )
    assert payload["hypothesis_id"] == "H-006"
    assert payload["executor_mode"] == "paper_only"
    assert payload["allow_oos"] is False
    assert payload["qmj_coverage"] == PASSING_COVERAGE
    assert payload["mcap_coverage"] == PASSING_COVERAGE
    assert payload["flow_coverage"] >= MIN_FLOW_COVERAGE
    assert payload["start"] == START_DATE_STR
    assert payload["end"] == END_DATE_STR
    assert "unscaled_summary" in payload
    assert "benchmark_net_return_pct" in payload
    assert "placebo_metrics" in payload
    assert "h60_ic" in payload
    assert "long_h60_ic" in payload
    assert len(payload["jitter_outputs"]) == EXPECTED_JITTER_COUNT
    assert payload["n_trials"] == EXPECTED_ONE_ROW
    assert payload["config_fingerprint"] == expected_fp


def _assert_markdown_and_ledger(md_path: Path, ledger_path: Path, expected_fp: str) -> None:
    """Markdown 리포트 필수 섹션과 원장 1행 기록을 검증한다."""
    md_text = md_path.read_text(encoding="utf-8")
    assert "H-006" in md_text
    assert "H-006 (Vol-Target 10%)" in md_text
    assert "## 보조 비교 (unscaled_100pct · 102110 Buy&Hold)" in md_text
    assert "unscaled_100pct" in md_text
    assert "102110 Buy&Hold" in md_text
    assert "H60 Rank IC (IC Pool)" in md_text
    assert "Long Eligible H60 IC (Aux)" in md_text
    assert "Placebo Median" in md_text
    assert expected_fp in md_text
    assert "DART QMJ Coverage" in md_text
    assert "PIT MCap Coverage" in md_text
    assert "PIT Flow Coverage" in md_text
    for jitter_key in ("k12_b25_tv10", "k18_b25_tv10", "k15_b25_tv08", "k15_b25_tv12"):
        assert jitter_key in md_text

    ledger_lines = ledger_path.read_text(encoding="utf-8").splitlines()
    assert len(ledger_lines) == EXPECTED_ONE_ROW
    ledger_row = json.loads(ledger_lines[0])
    assert ledger_row["hypothesis_id"] == "H-006"
    assert ledger_row["config_fingerprint"] == expected_fp
    assert ledger_row["n_trials"] == EXPECTED_ONE_ROW


def test_run_h006_blocks_oos_and_reversed_dates_before_ledger(tmp_path: Path) -> None:
    """``--allow-oos`` 없는 OOS 기간 및 역전 일자는 원장 기록 전 SystemExit로 차단해야 한다."""
    paths = _write_synthetic_h006_env(tmp_path)
    ledger = Path(paths["ledger"])

    with pytest.raises(SystemExit, match="OOS"):
        main(_cli_args(paths, end_override=OOS_CUTOFF.isoformat()))
    assert not ledger.exists()

    with pytest.raises(SystemExit, match="start"):
        main(_cli_args(paths, start_override=REVERSE_START_STR, end_override=REVERSE_END_STR))
    assert not ledger.exists()


def test_run_h006_aborts_before_ledger_on_manifest_defects_and_allows_extra_non_seed(
    tmp_path: Path,
) -> None:
    """QMJ/MCap 누락·해시 불일치·저커버리지 시 원장 전 중단하고 매니페스트 0.98은 통과한다."""
    low_qmj = _write_synthetic_h006_env(
        tmp_path / "low_qmj", _SyntheticEnvSpec(qmj_coverage=LOW_COVERAGE)
    )
    with pytest.raises(SystemExit, match="DART QMJ coverage"):
        main(_cli_args(low_qmj))
    assert not Path(low_qmj["ledger"]).exists()

    bad_qmj_hash = _write_synthetic_h006_env(tmp_path / "bad_qmj_hash")
    Path(bad_qmj_hash["qmj_manifest"]).write_text(
        json.dumps({"coverage": PASSING_COVERAGE, "sha256": "0" * 64}),
        encoding="utf-8",
    )
    with pytest.raises(SystemExit, match="sha256"):
        main(_cli_args(bad_qmj_hash))
    assert not Path(bad_qmj_hash["ledger"]).exists()

    missing_qmj_manifest = _write_synthetic_h006_env(tmp_path / "missing_qmj_manifest")
    Path(missing_qmj_manifest["qmj_manifest"]).unlink()
    with pytest.raises(SystemExit, match="Missing DART QMJ manifest"):
        main(_cli_args(missing_qmj_manifest))
    assert not Path(missing_qmj_manifest["ledger"]).exists()

    low_mcap = _write_synthetic_h006_env(
        tmp_path / "low_mcap", _SyntheticEnvSpec(mcap_coverage=LOW_COVERAGE)
    )
    with pytest.raises(SystemExit, match="PIT MCap coverage"):
        main(_cli_args(low_mcap))
    assert not Path(low_mcap["ledger"]).exists()

    bad_mcap_hash = _write_synthetic_h006_env(tmp_path / "bad_mcap_hash")
    Path(bad_mcap_hash["mcap_manifest"]).write_text(
        json.dumps({"coverage": PASSING_COVERAGE, "sha256": "f" * 64}),
        encoding="utf-8",
    )
    with pytest.raises(SystemExit, match="sha256"):
        main(_cli_args(bad_mcap_hash))
    assert not Path(bad_mcap_hash["ledger"]).exists()

    missing_mcap_manifest = _write_synthetic_h006_env(tmp_path / "missing_mcap_manifest")
    Path(missing_mcap_manifest["mcap_manifest"]).unlink()
    with pytest.raises(SystemExit, match="Missing PIT MCap manifest"):
        main(_cli_args(missing_mcap_manifest))
    assert not Path(missing_mcap_manifest["ledger"]).exists()

    # pit_mcap 매니페스트 커버리지가 0.98이면 비대상 종목 가격 피클이 더 많아도 차단하지 않는다.
    extra_stocks_ok = _write_synthetic_h006_env(
        tmp_path / "extra_stocks_ok",
        _SyntheticEnvSpec(
            mcap_coverage=PASSING_COVERAGE,
            extra_non_seed_count=EXTRA_NON_SEED_COUNT,
        ),
    )
    main(_cli_args(extra_stocks_ok, start_override=SHORT_START_DATE_STR))
    extra_payload = json.loads(Path(extra_stocks_ok["json"]).read_text(encoding="utf-8"))
    assert extra_payload["mcap_coverage"] == PASSING_COVERAGE
    assert (
        len(Path(extra_stocks_ok["ledger"]).read_text(encoding="utf-8").splitlines())
        == EXPECTED_ONE_ROW
    )


def test_run_h006_aborts_before_ledger_on_low_flow_coverage(tmp_path: Path) -> None:
    """분기 60일 수급 커버리지가 0.98 미만이면 원장 기록 전 SystemExit로 차단해야 한다."""
    low_flow = _write_synthetic_h006_env(
        tmp_path / "low_flow", _SyntheticEnvSpec(with_flow_for_all=False)
    )
    with pytest.raises(SystemExit, match="flow coverage"):
        main(_cli_args(low_flow))
    assert not Path(low_flow["ledger"]).exists()


def test_run_h006_end_to_end_is_writes_markdown_json_and_single_ledger_row(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """합성 IS 환경 E2E 실행 시 JSON·Markdown·원장 1행·표준출력 1줄 요약을 생성한다."""
    paths = _write_synthetic_h006_env(tmp_path)
    main(_cli_args(paths))

    expected_fp = config_fingerprint(asdict(H006Config()))
    _assert_stdout_summary(capsys.readouterr().out)
    _assert_json_payload(Path(paths["json"]), expected_fp)
    _assert_markdown_and_ledger(Path(paths["out"]), Path(paths["ledger"]), expected_fp)


def test_run_h006_supports_explicit_manifest_paths_and_allow_oos_holdout(tmp_path: Path) -> None:
    """명시 매니페스트 오버라이드와 ``--allow-oos`` 지정 시 Holdout Standalone을 생성한다."""
    paths = _write_synthetic_h006_env(
        tmp_path,
        _SyntheticEnvSpec(
            extra_non_seed_count=2,
            warmup_start_str="2022-01-03",
            start_str="2023-05-16",
            end_str="2024-06-28",
            years=OOS_YEARS,
        ),
    )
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
            extra_args=[
                "--qmj-manifest",
                str(custom_qmj_manifest),
                "--mcap-manifest",
                str(custom_mcap_manifest),
                "--allow-oos",
            ],
        )
    )
    payload = json.loads(Path(paths["json"]).read_text(encoding="utf-8"))
    assert payload["allow_oos"] is True
    assert payload["holdout_summary"] is not None
    md_text = Path(paths["out"]).read_text(encoding="utf-8")
    assert "Holdout Standalone" in md_text
    assert len(Path(paths["ledger"]).read_text(encoding="utf-8").splitlines()) == EXPECTED_ONE_ROW
