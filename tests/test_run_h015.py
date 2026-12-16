"""H-015 Stage 1/2 검증 러너(scripts/run_h015.py) E2E 및 가드 테스트."""

# ruff: noqa: PLR2004

from __future__ import annotations

import json
import math
from pathlib import Path

import pandas as pd
import pytest

from scripts.run_h015 import main, strategy_fingerprint
from src.research.h015_core import WARMUP_BARS, H015Config

WARMUP_START = "2015-11-02"
IS_START = "2016-01-04"
IS_END = "2016-12-30"
OOS_END = "2024-06-28"
HIGH_VOLUME = 1_000_000.0


def _build_synthetic_ohlcv(start: str, end: str, *, phase: float = 0.0) -> pd.DataFrame:
    """주기적 ZLR 신호가 발생하도록 합성 일봉 OHLCV DataFrame을 생성한다."""
    index = pd.bdate_range(start, end)
    rows: list[dict[str, float]] = []
    for i in range(len(index)):
        base = (
            10_000.0
            + 6.0 * i
            + 320.0 * math.sin(i / 7.0 + 1.5 + phase)
            + 110.0 * math.sin(i / 2.0 + 4.5 + phase)
        )
        rows.append(
            {
                "open": base,
                "high": base * 1.005,
                "low": base * 0.995,
                "close": base,
                "volume": HIGH_VOLUME,
            }
        )
    return pd.DataFrame(rows, index=index)


def _write_synthetic_pickles(
    base_dir: Path,
    *,
    start: str = WARMUP_START,
    end: str = IS_END,
) -> tuple[Path, Path, Path]:
    """069500·229200·102110 합성 피클 3종을 tmp 디렉터리에 저장한다."""
    p_069500 = base_dir / "069500.pkl"
    p_229200 = base_dir / "229200.pkl"
    p_102110 = base_dir / "102110.pkl"
    _build_synthetic_ohlcv(start, end, phase=0.0).to_pickle(p_069500)
    _build_synthetic_ohlcv(start, end, phase=0.4).to_pickle(p_229200)
    _build_synthetic_ohlcv(start, end, phase=0.8).to_pickle(p_102110)
    return p_069500, p_229200, p_102110


def test_main_is_mode_writes_ledger_and_reports(tmp_path: Path) -> None:
    p_069500, p_229200, p_102110 = _write_synthetic_pickles(tmp_path)
    out_md = tmp_path / "report.md"
    out_json = tmp_path / "report.json"
    ledger = tmp_path / "ledger.jsonl"

    main(
        [
            "--etf-069500",
            str(p_069500),
            "--etf-229200",
            str(p_229200),
            "--bench-file",
            str(p_102110),
            "--start",
            IS_START,
            "--end",
            IS_END,
            "--out",
            str(out_md),
            "--json-out",
            str(out_json),
            "--ledger",
            str(ledger),
        ]
    )

    assert out_md.exists()
    assert out_json.exists()
    assert ledger.exists()

    rows = [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines() if line]
    assert len(rows) == 1
    row = rows[0]
    assert row["hypothesis_id"] == "H-015"
    assert row["arm"] == "h015_zlr_trend_pullback"
    assert row["mode"] == "is_only"
    assert row["executor_mode"] == "paper_only"
    assert row["n_trials"] == 1
    assert row["summary"]["total_trades"] >= 1
    assert set(row["data_manifest"]) == {"069500", "229200", "102110"}
    assert row["not_tested"] == ["oos_not_evaluated"]

    report_payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert report_payload["hypothesis_id"] == "H-015"
    assert report_payload["mode"] == "is_only"
    assert "H-015" in out_md.read_text(encoding="utf-8")


def test_end_beyond_is_without_flags_exits(tmp_path: Path) -> None:
    ledger = tmp_path / "ledger.jsonl"
    out_md = tmp_path / "report.md"
    out_json = tmp_path / "report.json"

    with pytest.raises(SystemExit):
        main(
            [
                "--etf-069500",
                str(tmp_path / "missing_069500.pkl"),
                "--etf-229200",
                str(tmp_path / "missing_229200.pkl"),
                "--bench-file",
                str(tmp_path / "missing_102110.pkl"),
                "--start",
                IS_START,
                "--end",
                "2024-01-02",
                "--out",
                str(out_md),
                "--json-out",
                str(out_json),
                "--ledger",
                str(ledger),
            ]
        )

    assert not ledger.exists()


def test_stage2_blocked_without_stage1_row(tmp_path: Path) -> None:
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text("", encoding="utf-8")
    out_md = tmp_path / "report.md"
    out_json = tmp_path / "report.json"

    with pytest.raises(SystemExit):
        main(
            [
                "--etf-069500",
                str(tmp_path / "missing_069500.pkl"),
                "--etf-229200",
                str(tmp_path / "missing_229200.pkl"),
                "--bench-file",
                str(tmp_path / "missing_102110.pkl"),
                "--start",
                IS_START,
                "--end",
                OOS_END,
                "--out",
                str(out_md),
                "--json-out",
                str(out_json),
                "--ledger",
                str(ledger),
                "--allow-oos",
                "--stage2",
            ]
        )

    assert ledger.read_text(encoding="utf-8") == ""


def test_stage2_blocked_on_fingerprint_mismatch(tmp_path: Path) -> None:
    ledger = tmp_path / "ledger.jsonl"
    prior_row = {
        "hypothesis_id": "H-015",
        "stage1_passed": True,
        "strategy_fingerprint": "deadbeef_mismatch",
    }
    ledger.write_text(json.dumps(prior_row) + "\n", encoding="utf-8")
    out_md = tmp_path / "report.md"
    out_json = tmp_path / "report.json"

    with pytest.raises(SystemExit):
        main(
            [
                "--etf-069500",
                str(tmp_path / "missing_069500.pkl"),
                "--etf-229200",
                str(tmp_path / "missing_229200.pkl"),
                "--bench-file",
                str(tmp_path / "missing_102110.pkl"),
                "--start",
                IS_START,
                "--end",
                OOS_END,
                "--out",
                str(out_md),
                "--json-out",
                str(out_json),
                "--ledger",
                str(ledger),
                "--allow-oos",
                "--stage2",
            ]
        )

    assert len(ledger.read_text(encoding="utf-8").splitlines()) == 1


def test_jitter_and_placebo_are_deterministic(tmp_path: Path) -> None:
    p_069500, p_229200, p_102110 = _write_synthetic_pickles(tmp_path)
    ledger_a = tmp_path / "ledger_a.jsonl"
    ledger_b = tmp_path / "ledger_b.jsonl"

    for idx, ledger in enumerate((ledger_a, ledger_b)):
        main(
            [
                "--etf-069500",
                str(p_069500),
                "--etf-229200",
                str(p_229200),
                "--bench-file",
                str(p_102110),
                "--start",
                IS_START,
                "--end",
                IS_END,
                "--out",
                str(tmp_path / f"report_{idx}.md"),
                "--json-out",
                str(tmp_path / f"report_{idx}.json"),
                "--ledger",
                str(ledger),
            ]
        )

    row_a = json.loads(ledger_a.read_text(encoding="utf-8").splitlines()[0])
    row_b = json.loads(ledger_b.read_text(encoding="utf-8").splitlines()[0])
    assert row_a["jitters"] == row_b["jitters"]
    assert row_a["placebo_metrics"] == row_b["placebo_metrics"]


def test_pickle_beyond_end_fails_closed(tmp_path: Path) -> None:
    p_069500, p_229200, p_102110 = _write_synthetic_pickles(tmp_path, end="2024-01-05")
    ledger = tmp_path / "ledger.jsonl"

    with pytest.raises(SystemExit):
        main(
            [
                "--etf-069500",
                str(p_069500),
                "--etf-229200",
                str(p_229200),
                "--bench-file",
                str(p_102110),
                "--start",
                IS_START,
                "--end",
                IS_END,
                "--out",
                str(tmp_path / "report.md"),
                "--json-out",
                str(tmp_path / "report.json"),
                "--ledger",
                str(ledger),
            ]
        )

    assert not ledger.exists()


def test_warmup_below_minimum_fails_closed(tmp_path: Path) -> None:
    short_warmup_days = pd.bdate_range(end=IS_START, periods=WARMUP_BARS)
    # start 당일 포함 WARMUP_BARS개이므로 start 이전 봉은 WARMUP_BARS - 1개다.
    short_start = short_warmup_days[0].strftime("%Y-%m-%d")
    p_069500, p_229200, p_102110 = _write_synthetic_pickles(tmp_path, start=short_start)
    ledger = tmp_path / "ledger.jsonl"

    with pytest.raises(SystemExit):
        main(
            [
                "--etf-069500",
                str(p_069500),
                "--etf-229200",
                str(p_229200),
                "--bench-file",
                str(p_102110),
                "--start",
                IS_START,
                "--end",
                IS_END,
                "--out",
                str(tmp_path / "report.md"),
                "--json-out",
                str(tmp_path / "report.json"),
                "--ledger",
                str(ledger),
            ]
        )

    assert not ledger.exists()


def test_stage2_happy_path_evaluates_holdout(tmp_path: Path) -> None:
    p_069500, p_229200, p_102110 = _write_synthetic_pickles(tmp_path, end=OOS_END)
    ledger = tmp_path / "ledger.jsonl"
    prior_row = {
        "hypothesis_id": "H-015",
        "stage1_passed": True,
        "strategy_fingerprint": strategy_fingerprint(H015Config()),
    }
    ledger.write_text(json.dumps(prior_row) + "\n", encoding="utf-8")
    out_md = tmp_path / "stage2.md"
    out_json = tmp_path / "stage2.json"

    main(
        [
            "--etf-069500",
            str(p_069500),
            "--etf-229200",
            str(p_229200),
            "--bench-file",
            str(p_102110),
            "--start",
            IS_START,
            "--end",
            OOS_END,
            "--out",
            str(out_md),
            "--json-out",
            str(out_json),
            "--ledger",
            str(ledger),
            "--allow-oos",
            "--stage2",
        ]
    )

    lines = [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines() if line]
    assert len(lines) == 2
    row = lines[1]
    assert row["mode"] == "oos_holdout"
    assert row["holdout_summary"] is not None
    assert "Stage 2" in out_md.read_text(encoding="utf-8")
