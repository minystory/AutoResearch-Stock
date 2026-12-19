"""H-023 Stage 2 전 구간·홀드아웃 OOS 러너 테스트 (합성 데이터)."""

# ruff: noqa: PLR2004

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from scripts import run_h023_stage2 as s2
from scripts.run_h023 import _config_fingerprint
from src.research.h023_signals import (
    H023_ARM_NAME,
    H023_DEFAULT_CONFIG,
    H023_HYPOTHESIS_ID,
)


def _make_full_us(n: int, base: float = 100.0) -> pd.DataFrame:
    dates = pd.bdate_range("2016-01-04", periods=n)
    close = base + np.arange(n, dtype=float) * 0.01
    return pd.DataFrame(
        {
            "open": close,
            "high": close * 1.005,
            "low": close * 0.995,
            "close": close,
            "adj": close,
            "volume": np.full(n, 1.0e8),
            "div": np.zeros(n),
        },
        index=dates,
    )


def _make_full_krx(n: int, base: float) -> pd.DataFrame:
    dates = pd.bdate_range("2016-01-04", periods=n)
    close = base + np.arange(n, dtype=float) * 10.0
    return pd.DataFrame(
        {
            "open": close,
            "high": close * 1.005,
            "low": close * 0.995,
            "close": close,
            "volume": np.full(n, 1.0e8),
        },
        index=dates,
    )


def _write_synthetic_stage2(tmp_path: Path) -> tuple[dict[str, Path], Path]:
    n = len(pd.bdate_range("2016-01-04", "2026-12-02"))
    us_dir = tmp_path / "us_full"
    us_dir.mkdir()
    paths: dict[str, Path] = {}
    for i, code in enumerate(("SPY", "QQQ", "TLT", "GLD")):
        frame = _make_full_us(n, base=100.0 + 10.0 * i)
        p = us_dir / f"{code}.pkl"
        frame.to_pickle(p)
        paths[code] = p
    fx_dates = pd.bdate_range("2015-12-31", "2026-12-03")
    fx = pd.DataFrame({"close": np.full(len(fx_dates), 1100.0)}, index=fx_dates)
    fx_path = tmp_path / "KRW_FX.pkl"
    fx.to_pickle(fx_path)
    paths["fx"] = fx_path
    core_path = tmp_path / "130730.pkl"
    _make_full_krx(n, base=100_000.0).to_pickle(core_path)
    paths["core"] = core_path
    bench_path = tmp_path / "102110.pkl"
    _make_full_krx(n, base=100.0).to_pickle(bench_path)
    paths["bench"] = bench_path
    ledger = tmp_path / "ledger.jsonl"
    stage1_row = {
        "hypothesis_id": H023_HYPOTHESIS_ID,
        "arm_name": H023_ARM_NAME,
        "mode": "is_only",
        "stage1_passed": True,
        "stage2_passed": False,
        "n_trials": 1,
        "failures": [],
        "config_fingerprint": _config_fingerprint(H023_DEFAULT_CONFIG),
    }
    ledger.write_text(json.dumps(stage1_row) + "\n", encoding="utf-8")
    return paths, ledger


def test_stage2_ledger_guards(tmp_path: Path) -> None:
    ledger = tmp_path / "ledger.jsonl"
    with pytest.raises(SystemExit, match="원장 파일"):
        s2._find_stage1_row(ledger)  # noqa: SLF001
    ledger.write_text(
        json.dumps(
            {
                "hypothesis_id": "H-023",
                "mode": "is_only",
                "stage1_passed": True,
                "failures": [],
                "config_fingerprint": "wrong",
                "arm_name": H023_ARM_NAME,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    with pytest.raises(SystemExit, match="config fingerprint"):
        s2._find_stage1_row(ledger)  # noqa: SLF001


def test_stage2_requires_explicit_allow_oos(tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="explicit --allow-oos"):
        s2.main(["--ledger", str(tmp_path / "l.jsonl")])


def test_stage2_atr_audit_flags_violation() -> None:
    days = pd.bdate_range("2020-01-01", periods=2)
    inds = {
        "SPY": pd.DataFrame({"atr14": [1.0, 0.0]}, index=days),
        "QQQ": pd.DataFrame({"atr14": [1.0, 1.0]}, index=days),
        "TLT": pd.DataFrame({"atr14": [1.0, 1.0]}, index=days),
        "GLD": pd.DataFrame({"atr14": [1.0, 1.0]}, index=days),
    }
    sig = pd.Series([True, True], index=days)
    signals = {c: sig.copy() for c in inds}
    audit = s2._audit_atr_filter(inds, signals)  # noqa: SLF001
    assert audit["raw_signal_count"] == 8
    assert audit["atr_positive_signal_count"] == 7
    assert audit["atr_violation_count"] == 1
    assert audit["atr_requirement_identically_satisfied"] is False


def test_stage2_e2e_synthetic_writes_report_and_second_ledger_row(tmp_path: Path) -> None:
    paths, ledger = _write_synthetic_stage2(tmp_path)
    out_md = tmp_path / "stage2.md"
    out_json = tmp_path / "stage2.json"
    s2.main(
        [
            "--us-dir",
            str(paths["SPY"].parent),
            "--fx-file",
            str(paths["fx"]),
            "--core-etf",
            str(paths["core"]),
            "--bench-file",
            str(paths["bench"]),
            "--out-md",
            str(out_md),
            "--out-json",
            str(out_json),
            "--ledger",
            str(ledger),
            "--allow-oos",
        ]
    )
    assert out_md.exists()
    assert out_json.exists()
    payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert payload["hypothesis_id"] == "H-023"
    assert payload["mode"] == "oos_holdout"
    assert payload["executor_mode"] == "paper_only"
    assert payload["stage1_passed"] is True
    assert payload["n_trials"] == 2
    assert payload["not_tested"] == []
    assert payload["data_audit"]["rows_trimmed_after_end"] == 1
    assert payload["atr_filter_audit"]["atr_violation_count"] == 0
    assert payload["full_wfo"]["blocks"] >= 8
    assert all(payload["g0_full"].values())
    assert all(payload["g0_holdout"].values())
    assert payload["holdout_summary"] is not None
    rows = [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 2
    row = rows[-1]
    assert row["hypothesis_id"] == "H-023"
    assert row["mode"] == "oos_holdout"
    assert row["executor_mode"] == "paper_only"
    assert row["n_trials"] == 2
    assert row["stage1_passed"] is True
    assert row["not_tested"] == []
