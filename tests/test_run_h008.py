"""IS 가드·무결성 중단 규칙이 적용된 H-008 CLI 실행기(`scripts/run_h008.py`) 테스트."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from scripts.run_h008 import OOS_CUTOFF, main
from src.research.h008_validation import EXPECTED_JITTER_KEYS, H008Config

WARMUP_BARS = 140
SHORT_WARMUP_BARS = 100
EVAL_BARS = 140
OOS_EVAL_BARS = 140
SYNTHETIC_SEED = 42

START_DATE_STR = "2016-04-01"
WARMUP_END_STR = "2016-03-31"
OOS_WARMUP_END_STR = "2023-08-31"
OOS_START_STR = "2023-09-01"
REVERSE_START_STR = "2017-01-02"
REVERSE_END_STR = "2016-12-01"

BASE_STOCK_PRICE_KRW = 50_000.0
BASE_PREF_RATIO = 0.80
BASE_CASH_PRICE_KRW = 100_000.0
BASE_INVERSE_PRICE_KRW = 10_000.0
BENCH_PRICE_KRW = 30_000.0
HIGH_BAND = 1.005
LOW_BAND = 0.995
DEFAULT_VOLUME = 1_000_000.0
CASH_DAILY_DRIFT = 0.00005
BENCH_DAILY_DRIFT = 0.0001
BENCH_NOISE_STD = 0.006
STOCK_NOISE_STD = 0.004
SPREAD_AMPLITUDE = 0.08
SPREAD_PERIOD_DAYS = 45.0

EXPECTED_ONE_ROW = 1
EXPECTED_STAGE1_GATE_COUNT = 7
EXPECTED_PLACEBO_SEED_COUNT = 5
TARGET_CORRUPT_OFFSET = -5
STOCK_DROP_COUNT_FAIL = 15
STOCK_DROP_COUNT_PASS = 3


def _write_ohlcv_pickle(path: Path, idx: pd.DatetimeIndex, closes: np.ndarray) -> None:
    """단일 종목/ETF OHLCV 피클을 생성한다."""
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


def _write_synthetic_h008_env(
    root: Path,
    *,
    warmup_bars: int = WARMUP_BARS,
    eval_bars: int = EVAL_BARS,
    warmup_end_str: str = WARMUP_END_STR,
    start_date_str: str = START_DATE_STR,
) -> dict[str, Path | str]:
    """11쌍 22종목 + 3 ETF(114800·130730·102110) 합성 테스트 환경을 생성한다."""
    warmup_idx = pd.bdate_range(end=warmup_end_str, periods=warmup_bars)
    eval_idx = pd.bdate_range(start_date_str, periods=eval_bars)
    idx = warmup_idx.append(eval_idx)
    total = len(idx)
    t_arr = np.arange(total, dtype=float)
    rng = np.random.default_rng(SYNTHETIC_SEED)

    stock_dir = root / "krx_stocks_v3"
    etf_dir = root / "krx_etf"
    inv_dir = root / "krx_etf_h008"
    stock_dir.mkdir(parents=True, exist_ok=True)
    etf_dir.mkdir(parents=True, exist_ok=True)
    inv_dir.mkdir(parents=True, exist_ok=True)

    cfg = H008Config()

    bench_rets = BENCH_DAILY_DRIFT + rng.normal(0.0, BENCH_NOISE_STD, size=total)
    bench_closes = BENCH_PRICE_KRW * np.cumprod(1.0 + bench_rets)
    _write_ohlcv_pickle(etf_dir / f"{cfg.benchmark_etf}.pkl", idx, bench_closes)

    inv_closes = BASE_INVERSE_PRICE_KRW * np.cumprod(1.0 - bench_rets)
    inverse_path = inv_dir / f"{cfg.inverse_etf}.pkl"
    _write_ohlcv_pickle(inverse_path, idx, inv_closes)

    cash_closes = BASE_CASH_PRICE_KRW * np.exp(CASH_DAILY_DRIFT * t_arr)
    _write_ohlcv_pickle(etf_dir / f"{cfg.cash_etf}.pkl", idx, cash_closes)

    for pair_idx, (common, pref) in enumerate(cfg.pairs):
        common_rets = bench_rets + rng.normal(0.0, STOCK_NOISE_STD, size=total)
        common_closes = BASE_STOCK_PRICE_KRW * np.cumprod(1.0 + common_rets)
        phase = pair_idx * 0.5
        wave = SPREAD_AMPLITUDE * np.sin((2.0 * np.pi * t_arr / SPREAD_PERIOD_DAYS) + phase)
        pref_closes = common_closes * BASE_PREF_RATIO * np.exp(wave)
        _write_ohlcv_pickle(stock_dir / f"{common}.pkl", idx, common_closes)
        _write_ohlcv_pickle(stock_dir / f"{pref}.pkl", idx, pref_closes)

    return {
        "stock": stock_dir,
        "etf": etf_dir,
        "inverse": inverse_path,
        "out": root / "h008_report.md",
        "json": root / "h008_report.json",
        "ledger": root / "ledger.jsonl",
        "start": start_date_str,
        "end": eval_idx[-1].date().isoformat(),
    }


def _cli_args(
    paths: dict[str, Path | str],
    *,
    start_override: str | None = None,
    end_override: str | None = None,
    allow_oos: bool = False,
) -> list[str]:
    """테스트용 `scripts.run_h008.main` 인자 리스트를 생성한다."""
    args = [
        "--stock-data",
        str(paths["stock"]),
        "--etf-data",
        str(paths["etf"]),
        "--inverse-file",
        str(paths["inverse"]),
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
    if allow_oos:
        args.append("--allow-oos")
    return args


def test_run_h008_blocks_oos_range_and_reversed_dates_without_side_effects(
    tmp_path: Path,
) -> None:
    """`--allow-oos` 없는 OOS 기간 및 역전 날짜 입력 시 파일·원장 기록 전 차단한다."""
    paths = _write_synthetic_h008_env(tmp_path)
    out_path = Path(paths["out"])
    json_path = Path(paths["json"])
    ledger_path = Path(paths["ledger"])

    with pytest.raises(SystemExit, match="OOS"):
        main(_cli_args(paths, end_override=OOS_CUTOFF.isoformat()))
    assert not out_path.exists()
    assert not json_path.exists()
    assert not ledger_path.exists()

    with pytest.raises(SystemExit, match="start"):
        main(_cli_args(paths, start_override=REVERSE_START_STR, end_override=REVERSE_END_STR))
    assert not out_path.exists()
    assert not json_path.exists()
    assert not ledger_path.exists()


def test_run_h008_aborts_before_ledger_on_missing_files_or_short_warmup(
    tmp_path: Path,
) -> None:
    """필수 주식·ETF 누락 또는 예열 바 부족(<121일) 시 리포트·원장 기록 전 중단한다."""
    # 케이스 1: 11쌍 중 개별주 피클 누락
    missing_stock_env = _write_synthetic_h008_env(tmp_path / "missing_stock")
    Path(missing_stock_env["stock"], "005935.pkl").unlink()
    with pytest.raises(SystemExit, match="integrity"):
        main(_cli_args(missing_stock_env))
    assert not Path(missing_stock_env["ledger"]).exists()
    assert not Path(missing_stock_env["out"]).exists()

    # 케이스 2: 인버스 ETF 피클 누락
    missing_inv_env = _write_synthetic_h008_env(tmp_path / "missing_inv")
    Path(missing_inv_env["inverse"]).unlink()
    with pytest.raises(SystemExit, match="integrity"):
        main(_cli_args(missing_inv_env))
    assert not Path(missing_inv_env["ledger"]).exists()

    # 케이스 3: 단기자금 ETF 피클 누락
    missing_cash_env = _write_synthetic_h008_env(tmp_path / "missing_cash")
    Path(missing_cash_env["etf"], "130730.pkl").unlink()
    with pytest.raises(SystemExit, match="integrity"):
        main(_cli_args(missing_cash_env))
    assert not Path(missing_cash_env["ledger"]).exists()

    # 케이스 4: 예열 바(<121거래일) 부족
    short_env = _write_synthetic_h008_env(tmp_path / "short", warmup_bars=SHORT_WARMUP_BARS)
    with pytest.raises(SystemExit, match="integrity"):
        main(_cli_args(short_env))
    assert not Path(short_env["ledger"]).exists()
    assert not Path(short_env["json"]).exists()


def test_run_h008_aborts_on_invalid_etf_prices_or_low_stock_coverage(
    tmp_path: Path,
) -> None:
    """평가일 ETF 비정상 가격(`<= 0`/NaN/open 누락) 및 주식 커버리지 미달(<95%) 시 중단한다."""
    # 케이스 1: 114800 평가일 close <= 0
    zero_etf_env = _write_synthetic_h008_env(tmp_path / "zero_etf")
    inv_pkl = Path(zero_etf_env["inverse"])
    bad_df = pd.read_pickle(inv_pkl)
    bad_df.iloc[TARGET_CORRUPT_OFFSET, bad_df.columns.get_loc("close")] = 0.0
    bad_df.to_pickle(inv_pkl)
    with pytest.raises(SystemExit, match="integrity"):
        main(_cli_args(zero_etf_env))
    assert not Path(zero_etf_env["ledger"]).exists()

    # 케이스 2: 102110 평가일 open == NaN
    nan_etf_env = _write_synthetic_h008_env(tmp_path / "nan_etf")
    bm_pkl = Path(nan_etf_env["etf"], "102110.pkl")
    nan_df = pd.read_pickle(bm_pkl)
    nan_df.iloc[TARGET_CORRUPT_OFFSET, nan_df.columns.get_loc("open")] = float("nan")
    nan_df.to_pickle(bm_pkl)
    with pytest.raises(SystemExit, match="integrity"):
        main(_cli_args(nan_etf_env))
    assert not Path(nan_etf_env["ledger"]).exists()

    # 케이스 3: 130730 open 컬럼 누락
    no_open_env = _write_synthetic_h008_env(tmp_path / "no_open")
    cash_pkl = Path(no_open_env["etf"], "130730.pkl")
    cash_df = pd.read_pickle(cash_pkl).drop(columns=["open"])
    cash_df.to_pickle(cash_pkl)
    with pytest.raises(SystemExit, match="integrity"):
        main(_cli_args(no_open_env))
    assert not Path(no_open_env["ledger"]).exists()

    # 케이스 4: 개별주 평가 구간 커버리지 < 95%
    low_cov_env = _write_synthetic_h008_env(tmp_path / "low_cov")
    stock_pkl = Path(low_cov_env["stock"], "005930.pkl")
    stock_df = pd.read_pickle(stock_pkl)
    stock_df = stock_df.iloc[:-STOCK_DROP_COUNT_FAIL]
    stock_df.to_pickle(stock_pkl)
    with pytest.raises(SystemExit, match="integrity"):
        main(_cli_args(low_cov_env))
    assert not Path(low_cov_env["ledger"]).exists()


def test_run_h008_end_to_end_is_writes_markdown_json_and_single_ledger_row(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """정상 IS 환경(단기 액면분할 결측 포함) E2E 실행 시 리포트·원장 1행을 기록한다."""
    paths = _write_synthetic_h008_env(tmp_path)
    # 005930 단기 거래정지(3거래일 결측, 커버리지 >= 95%) 허용 검증
    samsung_pkl = Path(paths["stock"], "005930.pkl")
    samsung_df = pd.read_pickle(samsung_pkl)
    drop_idx = samsung_df.index[-20 : -20 + STOCK_DROP_COUNT_PASS]
    samsung_df.drop(index=drop_idx).to_pickle(samsung_pkl)

    main(_cli_args(paths))

    captured = capsys.readouterr().out.strip().splitlines()
    assert len(captured) == EXPECTED_ONE_ROW
    stdout_summary = json.loads(captured[0])
    assert stdout_summary["hypothesis_id"] == "H-008"
    assert stdout_summary["executor_mode"] == "paper_only"
    assert stdout_summary["n_trials"] == EXPECTED_ONE_ROW

    payload = json.loads(Path(paths["json"]).read_text(encoding="utf-8"))
    assert payload["hypothesis_id"] == "H-008"
    assert payload["executor_mode"] == "paper_only"
    assert payload["allow_oos"] is False
    assert payload["n_trials"] == EXPECTED_ONE_ROW
    assert len(payload["gates"]) == EXPECTED_STAGE1_GATE_COUNT
    assert set(payload["jitters"].keys()) == set(EXPECTED_JITTER_KEYS)
    assert len(payload["placebo_results"]) == EXPECTED_PLACEBO_SEED_COUNT
    assert "unhedged_long_only" in payload
    assert "benchmark_summary" in payload
    assert "residual_alpha" in payload
    assert "block_wfo" in payload
    assert "config_fingerprint" in payload
    assert "diagnostics" in payload
    assert "stock_trades" in payload["diagnostics"]
    assert "etf_trades" in payload["diagnostics"]

    md_text = Path(paths["out"]).read_text(encoding="utf-8")
    assert "H-008" in md_text
    assert "unhedged_long_only" in md_text
    assert "102110" in md_text
    assert "stock_trades" in md_text
    assert "etf_trades" in md_text
    assert "Total Fees (KRW)" in md_text
    assert "Residual Alpha" in md_text
    assert "Block WFO" in md_text
    assert "Config Fingerprint" in md_text
    assert "Stage 2 홀드아웃 (OOS)" not in md_text
    for gate_name in payload["gates"]:
        assert gate_name in md_text
    for jitter_key in EXPECTED_JITTER_KEYS:
        assert jitter_key in md_text

    ledger_lines = Path(paths["ledger"]).read_text(encoding="utf-8").splitlines()
    assert len(ledger_lines) == EXPECTED_ONE_ROW


def test_run_h008_allow_oos_renders_stage2_holdout_section(tmp_path: Path) -> None:
    """`--allow-oos` 활성화 시 홀드아웃 요약과 Stage 2 섹션이 Markdown/JSON에 포함된다."""
    paths = _write_synthetic_h008_env(
        tmp_path,
        eval_bars=OOS_EVAL_BARS,
        warmup_end_str=OOS_WARMUP_END_STR,
        start_date_str=OOS_START_STR,
    )
    main(_cli_args(paths, allow_oos=True))

    payload = json.loads(Path(paths["json"]).read_text(encoding="utf-8"))
    assert payload["allow_oos"] is True
    assert payload["holdout_summary"] is not None

    md_text = Path(paths["out"]).read_text(encoding="utf-8")
    assert "Stage 2 홀드아웃 (OOS)" in md_text

    ledger_lines = Path(paths["ledger"]).read_text(encoding="utf-8").splitlines()
    assert len(ledger_lines) == EXPECTED_ONE_ROW
