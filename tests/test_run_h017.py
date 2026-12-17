"""H-017 Stage 1/2 검증 러너 가드 및 E2E 단위 테스트 (tmp_path 격리)."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from scripts import run_h017


def _make_trend_frame(n_rows: int, *, seed: int, start: str = "2020-01-01") -> pd.DataFrame:
    """여러 차례 Donchian 20일 돌파가 발생하는 결정론적 OHLCV를 생성한다."""
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range(start=start, periods=n_rows)
    closes = np.empty(n_rows, dtype=float)
    px = 10_000.0
    drift_start_idx = 60
    for i in range(n_rows):
        wave = 140.0 * np.sin(i / 6.0)
        drift = 15.0 if i >= drift_start_idx else 2.0
        px = max(2_000.0, px + drift + wave + float(rng.normal(0.0, 20.0)))
        closes[i] = round(px)
    return pd.DataFrame(
        {
            "open": closes,
            "high": closes + 250.0,
            "low": closes - 250.0,
            "close": closes,
            "volume": np.full(n_rows, 500_000.0, dtype=float),
        },
        index=dates,
    )


def test_oos_blocked_without_allow_oos(tmp_path: Path) -> None:
    """2024-01-01 이후 종료일 지정 시 --allow-oos 없이는 즉시 SystemExit로 차단된다."""
    with pytest.raises(SystemExit, match="OOS evaluation blocked"):
        run_h017.main(
            [
                "--start",
                "2020-05-01",
                "--end",
                "2024-06-30",
                "--out",
                str(tmp_path / "r.md"),
                "--json-out",
                str(tmp_path / "r.json"),
                "--ledger",
                str(tmp_path / "ledger.jsonl"),
            ]
        )


def test_stage2_blocked_without_prior_stage1_pass(tmp_path: Path) -> None:
    """원장에 Stage 1 통과 이력이 없으면 Stage 2가 차단된다."""
    with pytest.raises(SystemExit, match="without prior Stage 1 pass"):
        run_h017.main(
            [
                "--start",
                "2020-05-01",
                "--end",
                "2024-06-30",
                "--allow-oos",
                "--stage2",
                "--out",
                str(tmp_path / "r.md"),
                "--json-out",
                str(tmp_path / "r.json"),
                "--ledger",
                str(tmp_path / "ledger.jsonl"),
            ]
        )


def test_oos_pickle_leakage_fails_closed(tmp_path: Path) -> None:
    """피클 파일에 --end 초과 행이 포함되면 fail-closed로 중단한다."""
    df_leaked = _make_trend_frame(140, seed=1, start="2023-08-01")
    p069 = tmp_path / "069500.pkl"
    p229 = tmp_path / "229200.pkl"
    p102 = tmp_path / "102110.pkl"
    for p in (p069, p229, p102):
        df_leaked.to_pickle(p)

    with pytest.raises(SystemExit, match="OOS data leakage blocked"):
        run_h017.main(
            [
                "--etf-069500",
                str(p069),
                "--etf-229200",
                str(p229),
                "--bench-file",
                str(p102),
                "--start",
                "2023-11-15",
                "--end",
                "2023-12-29",
                "--out",
                str(tmp_path / "r.md"),
                "--json-out",
                str(tmp_path / "r.json"),
                "--ledger",
                str(tmp_path / "ledger.jsonl"),
            ]
        )


def test_e2e_stage1_is_run_writes_tmp_ledger_and_reports(tmp_path: Path) -> None:
    """합성 IS 데이터로 E2E 실행 시 tmp 원장 1행·리포트·G0 전건 통과를 검증한다."""
    df_069 = _make_trend_frame(420, seed=11, start="2019-01-01")
    df_229 = _make_trend_frame(420, seed=22, start="2019-01-01")
    df_102 = _make_trend_frame(420, seed=33, start="2019-01-01")
    p069 = tmp_path / "069500.pkl"
    p229 = tmp_path / "229200.pkl"
    p102 = tmp_path / "102110.pkl"
    df_069.to_pickle(p069)
    df_229.to_pickle(p229)
    df_102.to_pickle(p102)

    start_str = df_102.index[70].date().isoformat()
    end_str = df_102.index[-1].date().isoformat()
    md_out = tmp_path / "h017.md"
    json_out = tmp_path / "h017.json"
    ledger = tmp_path / "ledger.jsonl"

    run_h017.main(
        [
            "--etf-069500",
            str(p069),
            "--etf-229200",
            str(p229),
            "--bench-file",
            str(p102),
            "--start",
            start_str,
            "--end",
            end_str,
            "--out",
            str(md_out),
            "--json-out",
            str(json_out),
            "--ledger",
            str(ledger),
        ]
    )

    assert md_out.exists()
    assert json_out.exists()
    assert ledger.exists()
    rows = [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines() if line]
    assert len(rows) == 1
    row = rows[0]
    assert row["hypothesis_id"] == "H-017"
    assert row["mode"] == "is_only"
    assert row["not_tested"] == ["oos_not_evaluated"]
    assert all(v["passed"] for v in row["g0"].values())
