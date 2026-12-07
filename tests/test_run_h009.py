"""IS 가드·무결성 중단 규칙이 적용된 H-009 CLI 실행기(`scripts/run_h009.py`) 테스트."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from scripts.run_h009 import main

WARMUP_BARS = 270
EVAL_BARS = 300
N_STOCKS = 20
SEED = 42
WARMUP_END = "2020-12-31"
START = "2021-01-04"
BASE_PX = 50_000.0
VOLUME = 1_000_000.0
SHARES = 1_000_000.0
EXPECTED_ONE_ROW = 1
EXPECTED_GATES = 7
EXPECTED_SEEDS = 5
EXPECTED_JITTERS = 4


def _write_pickle(path: Path, idx: pd.DatetimeIndex, closes: np.ndarray) -> None:
    """단일 OHLCV 피클을 생성한다."""
    open_px = np.concatenate([[closes[0]], closes[:-1]])
    pd.DataFrame(
        {
            "open": open_px,
            "high": np.maximum(open_px, closes) * 1.005,
            "low": np.minimum(open_px, closes) * 0.995,
            "close": closes,
            "volume": np.full(len(idx), VOLUME),
        },
        index=idx,
    ).to_pickle(path)


def _make_env(
    root: Path,
    *,
    warmup: int = WARMUP_BARS,
    drop_stocks: int = 0,
    drop_share_records: int = 0,
    pit_start_offset: int = 0,
) -> dict[str, Path | str]:
    """합성 개별주·ETF 피클과 실데이터와 동일한 희소(분기) PIT 시총 JSON 환경을 생성한다."""
    idx = pd.bdate_range(end=WARMUP_END, periods=warmup).append(
        pd.bdate_range(START, periods=EVAL_BARS)
    )
    total = len(idx)
    rng = np.random.default_rng(SEED)
    stock_dir = root / "stocks"
    etf_dir = root / "etf"
    inv_dir = root / "inv"
    for folder in (stock_dir, etf_dir, inv_dir):
        folder.mkdir(parents=True, exist_ok=True)

    mkt = 0.0002 + rng.normal(0.0, 0.006, size=total)
    _write_pickle(etf_dir / "102110.pkl", idx, 30_000.0 * np.cumprod(1.0 + mkt))
    _write_pickle(inv_dir / "114800.pkl", idx, 10_000.0 * np.cumprod(1.0 - mkt))
    _write_pickle(etf_dir / "130730.pkl", idx, 100_000.0 * np.exp(0.00005 * np.arange(total)))

    pit_eval_stride = 63
    eval_indices = list(range(warmup + pit_start_offset, total, pit_eval_stride))
    unadj: dict[str, dict[str, float]] = {}
    records: list[dict[str, object]] = []
    for i in range(N_STOCKS):
        code = f"{100000 + i:06d}"
        rets = mkt + 0.0005 * (i - N_STOCKS / 2) / N_STOCKS + rng.normal(0, 0.004, size=total)
        closes = BASE_PX * np.cumprod(1.0 + rets)
        if i >= drop_stocks:
            _write_pickle(stock_dir / f"{code}.pkl", idx, closes)
        # 실제 pit_mcap_h005_is.json과 동일하게 희소 PIT 공시일 종가만 기록한다.
        unadj[code] = {idx[pos].date().isoformat(): float(closes[pos]) for pos in eval_indices}
        if i >= drop_share_records:
            records.append(
                {
                    "code": code,
                    "bsns_year": 2019,
                    "reprt_code": "11011",
                    "rcept_no": f"2020{i:04d}",
                    "available_date": "2020-03-31",
                    "common_shares": SHARES * (i + 1),
                }
            )
    pit = root / "pit.json"
    pit.write_text(
        json.dumps({"share_records": records, "unadjusted_closes": unadj}), encoding="utf-8"
    )
    return {
        "stock": stock_dir,
        "etf": etf_dir,
        "inv": inv_dir / "114800.pkl",
        "pit": pit,
        "out": root / "r.md",
        "json": root / "r.json",
        "ledger": root / "ledger.jsonl",
        "end": idx[-1].date().isoformat(),
    }


def _args(
    p: dict[str, Path | str],
    *,
    start: str = START,
    end: str | None = None,
    allow_oos: bool = False,
) -> list[str]:
    """CLI 인자 리스트를 생성한다."""
    args = [
        "--stock-data", str(p["stock"]),
        "--pit-mcap-file", str(p["pit"]),
        "--etf-data", str(p["etf"]),
        "--inverse-file", str(p["inv"]),
        "--start", start,
        "--end", end if end is not None else str(p["end"]),
        "--out", str(p["out"]),
        "--json-out", str(p["json"]),
        "--ledger", str(p["ledger"]),
    ]  # fmt: skip
    if allow_oos:
        args.append("--allow-oos")
    return args


def _assert_no_side_effects(p: dict[str, Path | str]) -> None:
    """리포트·원장 파일이 생성되지 않았음을 단언한다."""
    for key in ("out", "json", "ledger"):
        assert not Path(str(p[key])).exists()


def test_oos_end_refused_before_side_effects(tmp_path: Path) -> None:
    """``end >= 2024-01-01`` 이고 ``--allow-oos`` 부재 시 즉시 중단한다."""
    p = _make_env(tmp_path)
    with pytest.raises(SystemExit, match="OOS"):
        main(_args(p, end="2024-01-02"))
    _assert_no_side_effects(p)


def test_reversed_dates_refused(tmp_path: Path) -> None:
    """``start > end`` 는 파일 적재 전에 중단한다."""
    p = _make_env(tmp_path)
    with pytest.raises(SystemExit, match="start"):
        main(_args(p, start="2021-06-01", end="2021-05-01"))
    _assert_no_side_effects(p)


def test_missing_pit_file_aborts(tmp_path: Path) -> None:
    """PIT 시총 파일 누락 시 무결성 중단한다."""
    p = _make_env(tmp_path)
    Path(str(p["pit"])).unlink()
    with pytest.raises(SystemExit, match="missing"):
        main(_args(p))
    _assert_no_side_effects(p)


def test_missing_etf_aborts(tmp_path: Path) -> None:
    """130730 ETF 피클 누락 시 무결성 중단한다."""
    p = _make_env(tmp_path)
    (Path(str(p["etf"])) / "130730.pkl").unlink()
    with pytest.raises(SystemExit, match="missing"):
        main(_args(p))
    _assert_no_side_effects(p)


def test_short_etf_warmup_aborts(tmp_path: Path) -> None:
    """ETF 예열 바가 253 미만이면 중단한다."""
    p = _make_env(tmp_path, warmup=200)
    with pytest.raises(SystemExit, match="warmup"):
        main(_args(p))
    _assert_no_side_effects(p)


def test_invalid_etf_price_aborts(tmp_path: Path) -> None:
    """평가일 ETF 종가가 비양수면 중단한다."""
    p = _make_env(tmp_path)
    path = Path(str(p["etf"])) / "130730.pkl"
    frame = pd.read_pickle(path)
    frame.iloc[-5, frame.columns.get_loc("close")] = -1.0
    frame.to_pickle(path)
    with pytest.raises(SystemExit, match="invalid"):
        main(_args(p))
    _assert_no_side_effects(p)


def test_low_pit_stock_coverage_aborts(tmp_path: Path) -> None:
    """PIT 유니버스 종목 피클 커버리지가 80% 미만이면 중단한다."""
    p = _make_env(tmp_path, drop_stocks=8)
    with pytest.raises(SystemExit, match="coverage"):
        main(_args(p))
    _assert_no_side_effects(p)


def test_end_to_end_is_run_writes_reports_and_one_ledger_row(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """합성 IS 실행이 Markdown·JSON 리포트와 정확히 1행의 임시 원장을 기록한다."""
    p = _make_env(tmp_path)
    main(_args(p))

    md = Path(str(p["out"])).read_text(encoding="utf-8")
    payload = json.loads(Path(str(p["json"])).read_text(encoding="utf-8"))
    rows = Path(str(p["ledger"])).read_text(encoding="utf-8").strip().splitlines()

    assert len(rows) == EXPECTED_ONE_ROW
    assert payload["hypothesis_id"] == "H-009"
    assert len(payload["gates"]) == EXPECTED_GATES
    assert len(payload["placebo_results"]) == EXPECTED_SEEDS
    assert len(payload["jitters"]) == EXPECTED_JITTERS
    assert "mean_ic" in payload["ic_metrics"]
    assert "stage1:ic" in md
    assert "unhedged_resmom" in md
    assert "k10_ma120" in md
    assert "Stage 2 홀드아웃" not in md
    summary = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert summary["hypothesis_id"] == "H-009"


def test_pit_snapshot_low_coverage_aborts(tmp_path: Path) -> None:
    """PIT 스냅샷 자체 커버리지가 80% 미만이면 백테스트 전에 중단한다."""
    p = _make_env(tmp_path, drop_share_records=6)
    with pytest.raises(SystemExit, match="snapshot coverage"):
        main(_args(p))
    _assert_no_side_effects(p)


def test_empty_universe_on_rebalance_day_aborts(tmp_path: Path) -> None:
    """첫 리밸런싱일(days[0]) 기준 이전 PIT 날짜가 없어 유니버스가 비면 중단한다."""
    p = _make_env(tmp_path, pit_start_offset=10)
    with pytest.raises(SystemExit, match="empty PIT universe"):
        main(_args(p))
    _assert_no_side_effects(p)
