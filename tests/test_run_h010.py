"""IS 가드·무결성 중단 규칙이 적용된 H-010 CLI 실행기(`scripts/run_h010.py`) 테스트."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from scripts.run_h010 import OOS_CUTOFF, _json_safe, main
from src.research.h010_validation import EXPECTED_JITTER_KEYS, H010Config

WARMUP_BARS = 260
SHORT_WARMUP_BARS = 251  # eval 첫 거래일 포함 시 days[0] 이하 252바(< 253)
EVAL_BARS = 200
OOS_EVAL_BARS = 160
SYNTHETIC_SEED = 42

START_DATE_STR = "2016-04-01"
WARMUP_END_STR = "2016-03-31"
OOS_WARMUP_END_STR = "2023-07-31"
OOS_START_STR = "2023-08-01"
REVERSE_START_STR = "2017-01-02"
REVERSE_END_STR = "2016-12-01"

BASE_PRICE_KRW = 10_000.0
BENCH_PRICE_KRW = 30_000.0
HIGH_BAND = 1.005
LOW_BAND = 0.995
DEFAULT_VOLUME = 1_000_000.0
CASH_DAILY_DRIFT = 0.00004
BENCH_DAILY_DRIFT = 0.0001
TREND_UP_DRIFT = 0.0010
ASSET_NOISE_STD = 0.004
BENCH_NOISE_STD = 0.003

EXPECTED_ONE_ROW = 1
EXPECTED_STAGE1_GATE_COUNT = 7
EXPECTED_TREND_SEED_COUNT = 5
EXPECTED_ERC_SEED_COUNT = 5
EXPECTED_TOTAL_PLACEBO_SEEDS = 10
TARGET_CORRUPT_OFFSET = -5


def _write_ohlcv_pickle(path: Path, idx: pd.DatetimeIndex, closes: np.ndarray) -> None:
    """단일 ETF OHLCV 피클을 생성한다."""
    open_px = np.concatenate([[closes[0]], closes[:-1]])
    pd.DataFrame(
        {
            "open": open_px,
            "high": np.maximum(open_px, closes) * HIGH_BAND,
            "low": np.minimum(open_px, closes) * LOW_BAND,
            "close": closes,
            "volume": np.full(len(idx), DEFAULT_VOLUME, dtype=float),
        },
        index=idx,
    ).to_pickle(path)


def _write_synthetic_h010_env(
    root: Path,
    *,
    warmup_bars: int = WARMUP_BARS,
    eval_bars: int = EVAL_BARS,
    warmup_end_str: str = WARMUP_END_STR,
    start_date_str: str = START_DATE_STR,
) -> dict[str, Path | str]:
    """7개 KRX ETF 피클(`krx_etf` 구조) 합성 테스트 환경을 생성한다."""
    warmup_idx = pd.bdate_range(end=warmup_end_str, periods=warmup_bars)
    eval_idx = pd.bdate_range(start_date_str, periods=eval_bars)
    idx = warmup_idx.append(eval_idx)
    total = len(idx)
    t_arr = np.arange(total, dtype=float)
    rng = np.random.default_rng(SYNTHETIC_SEED)

    etf_dir = root / "krx_etf"
    etf_dir.mkdir(parents=True, exist_ok=True)
    cfg = H010Config()

    cash_closes = BASE_PRICE_KRW * np.exp(CASH_DAILY_DRIFT * t_arr)
    _write_ohlcv_pickle(etf_dir / f"{cfg.cash_etf}.pkl", idx, cash_closes)

    for code in cfg.asset_etfs:
        noise = rng.normal(0.0, ASSET_NOISE_STD, size=total)
        closes = BASE_PRICE_KRW * np.cumprod(1.0 + TREND_UP_DRIFT + noise)
        _write_ohlcv_pickle(etf_dir / f"{code}.pkl", idx, closes)

    bench_noise = rng.normal(0.0, BENCH_NOISE_STD, size=total)
    bench_closes = BENCH_PRICE_KRW * np.cumprod(1.0 + BENCH_DAILY_DRIFT + bench_noise)
    _write_ohlcv_pickle(etf_dir / f"{cfg.benchmark_etf}.pkl", idx, bench_closes)

    return {
        "etf": etf_dir,
        "out": root / "h010_report.md",
        "json": root / "h010_report.json",
        "ledger": root / "ledger.jsonl",
        "start": start_date_str,
        "end": eval_idx[-1].date().isoformat(),
    }


def _cli_args(
    paths: dict[str, Path | str],
    *,
    start_override: str | None = None,
    end_override: str | None = None,
    market_file: Path | None = None,
    allow_oos: bool = False,
) -> list[str]:
    """테스트용 `scripts.run_h010.main` 인자 리스트를 생성한다."""
    args = [
        "--etf-data",
        str(paths["etf"]),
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
    if market_file is not None:
        args.extend(["--market-file", str(market_file)])
    if allow_oos:
        args.append("--allow-oos")
    return args


def test_run_h010_blocks_oos_and_reversed_dates_before_side_effects(tmp_path: Path) -> None:
    """`--allow-oos` 없는 OOS 기간 또는 역전 날짜 입력 시 파일·원장 기록 전 차단한다."""
    empty_env: dict[str, Path | str] = {
        "etf": tmp_path / "nonexistent_etf",
        "out": tmp_path / "h010_report.md",
        "json": tmp_path / "h010_report.json",
        "ledger": tmp_path / "ledger.jsonl",
        "start": START_DATE_STR,
        "end": OOS_CUTOFF.isoformat(),
    }
    out_path = Path(empty_env["out"])
    json_path = Path(empty_env["json"])
    ledger_path = Path(empty_env["ledger"])

    with pytest.raises(SystemExit, match="OOS"):
        main(_cli_args(empty_env))
    assert not out_path.exists()
    assert not json_path.exists()
    assert not ledger_path.exists()

    with pytest.raises(SystemExit, match="start"):
        main(
            _cli_args(
                empty_env,
                start_override=REVERSE_START_STR,
                end_override=REVERSE_END_STR,
            )
        )
    assert not out_path.exists()
    assert not json_path.exists()
    assert not ledger_path.exists()


def test_run_h010_aborts_before_ledger_on_missing_etf(tmp_path: Path) -> None:
    """필수 ETF 6종 또는 벤치마크 `102110` 피클 누락 시 원장·리포트 기록 전 중단한다."""
    missing_asset = _write_synthetic_h010_env(tmp_path / "missing_asset")
    Path(missing_asset["etf"], "138230.pkl").unlink()
    with pytest.raises(SystemExit, match="integrity"):
        main(_cli_args(missing_asset))
    assert not Path(missing_asset["ledger"]).exists()
    assert not Path(missing_asset["out"]).exists()
    assert not Path(missing_asset["json"]).exists()

    missing_bench = _write_synthetic_h010_env(tmp_path / "missing_bench")
    Path(missing_bench["etf"], "102110.pkl").unlink()
    with pytest.raises(SystemExit, match="integrity"):
        main(_cli_args(missing_bench))
    assert not Path(missing_bench["ledger"]).exists()
    assert not Path(missing_bench["out"]).exists()
    assert not Path(missing_bench["json"]).exists()


def test_run_h010_aborts_before_ledger_on_short_warmup_bars(tmp_path: Path) -> None:
    """예열 바 `< 253`거래일(`trend_lookback + 1`) 시 원장·리포트 기록 전 중단한다."""
    short_env = _write_synthetic_h010_env(tmp_path / "short_warmup", warmup_bars=SHORT_WARMUP_BARS)
    with pytest.raises(SystemExit, match="warmup bars"):
        main(_cli_args(short_env))
    assert not Path(short_env["ledger"]).exists()
    assert not Path(short_env["out"]).exists()
    assert not Path(short_env["json"]).exists()


def test_run_h010_aborts_before_ledger_on_invalid_eval_open_or_close(tmp_path: Path) -> None:
    """평가 구간 내 비양수·NaN `open`/`close` 또는 컬럼 누락 시 원장 기록 전 중단한다."""
    bad_close_env = _write_synthetic_h010_env(tmp_path / "bad_close")
    target_pkl = Path(bad_close_env["etf"], "152380.pkl")
    bad_df = pd.read_pickle(target_pkl)
    bad_df.iloc[TARGET_CORRUPT_OFFSET, bad_df.columns.get_loc("close")] = 0.0
    bad_df.to_pickle(target_pkl)
    with pytest.raises(SystemExit, match="integrity"):
        main(_cli_args(bad_close_env))
    assert not Path(bad_close_env["ledger"]).exists()

    nan_close_env = _write_synthetic_h010_env(tmp_path / "nan_close")
    nan_pkl = Path(nan_close_env["etf"], "069500.pkl")
    nan_df = pd.read_pickle(nan_pkl)
    nan_df.iloc[TARGET_CORRUPT_OFFSET, nan_df.columns.get_loc("close")] = float("nan")
    nan_df.to_pickle(nan_pkl)
    with pytest.raises(SystemExit, match="integrity"):
        main(_cli_args(nan_close_env))
    assert not Path(nan_close_env["ledger"]).exists()

    bad_open_env = _write_synthetic_h010_env(tmp_path / "bad_open")
    bad_open_pkl = Path(bad_open_env["etf"], "143850.pkl")
    bad_open_df = pd.read_pickle(bad_open_pkl)
    bad_open_df.iloc[TARGET_CORRUPT_OFFSET, bad_open_df.columns.get_loc("open")] = -1.0
    bad_open_df.to_pickle(bad_open_pkl)
    with pytest.raises(SystemExit, match="integrity"):
        main(_cli_args(bad_open_env))
    assert not Path(bad_open_env["ledger"]).exists()

    bench_open_env = _write_synthetic_h010_env(tmp_path / "bench_no_open")
    bench_pkl = Path(bench_open_env["etf"], "102110.pkl")
    bench_df = pd.read_pickle(bench_pkl).drop(columns=["open"])
    bench_df.to_pickle(bench_pkl)
    with pytest.raises(SystemExit, match="integrity"):
        main(_cli_args(bench_open_env))
    assert not Path(bench_open_env["ledger"]).exists()


def test_json_safe_converts_nonfinite_values_to_none() -> None:
    """`_json_safe`가 NaN/Inf를 ``None``으로 변환해 `allow_nan=False` 직렬화를 보장한다."""
    raw = {
        "ok": 1.25,
        "flag": True,
        "nan": float("nan"),
        "inf": float("inf"),
        "nested": [np.float64("nan"), np.int64(3), np.bool_(False)],
    }
    cleaned = _json_safe(raw)
    serialized = json.dumps(cleaned, allow_nan=False)
    parsed = json.loads(serialized)
    assert parsed == {
        "ok": 1.25,
        "flag": True,
        "nan": None,
        "inf": None,
        "nested": [None, 3, False],
    }


def _assert_is_markdown_report(md_text: str, gate_names: list[str]) -> None:
    """IS Markdown 리포트의 필수 섹션·지표·비교군·지터·게이트 문구를 검증한다."""
    required_tokens = (
        "H-010",
        "ew_trend",
        "static_ew",
        "102110",
        "Total Fees (KRW)",
        "Cost 2x",
        "trend_signal_spread",
        "erc_vol_reduction",
        "mean_erc_vol",
        "mean_ew_vol",
        "n_periods",
        "Residual Alpha",
        "Block WFO",
        "DSR",
        "Config Fingerprint",
        "Track A (trend)",
        "Track B (erc)",
        "Overall Max Sharpe",
    )
    for token in required_tokens:
        assert token in md_text
    assert "Stage 2 홀드아웃 (OOS)" not in md_text
    for gate_name in gate_names:
        assert gate_name in md_text
    for jitter_key in EXPECTED_JITTER_KEYS:
        assert jitter_key in md_text


def test_run_h010_end_to_end_is_writes_markdown_json_and_single_ledger_row(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """정상 IS 환경 E2E 실행 시 JSON·Markdown·원장 1행·표준출력 JSON 요약을 기록한다."""
    paths = _write_synthetic_h010_env(tmp_path)
    main(_cli_args(paths))

    captured = capsys.readouterr().out.strip().splitlines()
    assert len(captured) == EXPECTED_ONE_ROW
    stdout_summary = json.loads(captured[0])
    assert stdout_summary["hypothesis_id"] == "H-010"
    assert stdout_summary["executor_mode"] == "paper_only"
    assert stdout_summary["n_trials"] == EXPECTED_ONE_ROW

    payload = json.loads(Path(paths["json"]).read_text(encoding="utf-8"))
    assert payload["hypothesis_id"] == "H-010"
    assert payload["executor_mode"] == "paper_only"
    assert payload["allow_oos"] is False
    assert payload["n_trials"] == EXPECTED_ONE_ROW
    assert payload["holdout_summary"] is None
    assert len(payload["gates"]) == EXPECTED_STAGE1_GATE_COUNT
    assert set(payload["jitters"].keys()) == set(EXPECTED_JITTER_KEYS)
    assert len(payload["placebo_results"]) == EXPECTED_TOTAL_PLACEBO_SEEDS
    assert sum(1 for r in payload["placebo_results"] if r["track"] == "trend") == (
        EXPECTED_TREND_SEED_COUNT
    )
    assert sum(1 for r in payload["placebo_results"] if r["track"] == "erc") == (
        EXPECTED_ERC_SEED_COUNT
    )
    for key in (
        "trend_signal_metrics",
        "erc_vol_metrics",
        "ew_trend",
        "static_ew",
        "benchmark_summary",
        "residual_alpha",
        "block_wfo",
        "config_fingerprint",
    ):
        assert key in payload

    md_text = Path(paths["out"]).read_text(encoding="utf-8")
    _assert_is_markdown_report(md_text, list(payload["gates"]))

    ledger_lines = Path(paths["ledger"]).read_text(encoding="utf-8").splitlines()
    assert len(ledger_lines) == EXPECTED_ONE_ROW


def test_run_h010_allow_oos_renders_stage2_holdout_section(tmp_path: Path) -> None:
    """`--allow-oos` 활성화 시 홀드아웃 요약과 Stage 2 섹션이 Markdown/JSON에 포함된다."""
    paths = _write_synthetic_h010_env(
        tmp_path,
        eval_bars=OOS_EVAL_BARS,
        warmup_end_str=OOS_WARMUP_END_STR,
        start_date_str=OOS_START_STR,
    )
    custom_market = tmp_path / "custom_102110.pkl"
    Path(paths["etf"], "102110.pkl").replace(custom_market)

    main(_cli_args(paths, market_file=custom_market, allow_oos=True))

    payload = json.loads(Path(paths["json"]).read_text(encoding="utf-8"))
    assert payload["allow_oos"] is True
    assert payload["holdout_summary"] is not None

    md_text = Path(paths["out"]).read_text(encoding="utf-8")
    assert "Stage 2 홀드아웃 (OOS)" in md_text

    ledger_lines = Path(paths["ledger"]).read_text(encoding="utf-8").splitlines()
    assert len(ledger_lines) == EXPECTED_ONE_ROW
