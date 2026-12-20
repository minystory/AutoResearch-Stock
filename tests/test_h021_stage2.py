"""H-021 Stage 2 전 구간·홀드아웃 OOS 러너 테스트 (합성 데이터)."""

# ruff: noqa: PLR2004

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from scripts import run_h021_stage2 as s2
from scripts.run_h021 import ARM_NAME

H021_ID = "H-021"
SNAPSHOT_DATES = ("2016-05-16", "2023-05-16", "2024-05-16", "2025-05-16", "2026-05-16")


def _make_price_frame(start: str, end: str, base: float, slope: float) -> pd.DataFrame:
    dates = pd.bdate_range(start, end)
    n = len(dates)
    idx = np.arange(n, dtype=float)
    close = base + slope * idx + 2.0 * np.sin(idx / 17.0)
    return pd.DataFrame(
        {
            "open": close * 0.999,
            "high": close * 1.01,
            "low": close * 0.99,
            "close": close,
            "volume": np.full(n, 5_000_000.0),
        },
        index=dates,
    )


def _qmj_dict(code: str, year: int, available: str) -> dict[str, object]:
    return {
        "code": code,
        "bsns_year": year,
        "reprt_code": "11011",
        "fs_div": "CFS",
        "rcept_no": f"{year}0331{code}",
        "available_date": available,
        "assets": 2.0e11,
        "liabilities": 5.0e10,
        "equity": 1.5e11,
        "debt_ratio": 33.3,
        "revenue": 1.0e11,
        "revenue_prev": 9.0e10,
        "revenue_add": None,
        "revenue_prev_add": None,
        "operating_income": 1.2e10,
        "operating_income_prev": 1.0e10,
        "operating_income_add": None,
        "operating_income_prev_add": None,
        "net_income": 8.0e9,
        "net_income_prev": 7.0e9,
        "net_income_add": None,
        "net_income_prev_add": None,
        "currency": "KRW",
    }


def _share_dict(code: str, year: int, available: str, shares: float) -> dict[str, object]:
    return {
        "code": code,
        "bsns_year": year,
        "reprt_code": "11011",
        "rcept_no": f"{year}0331{code}",
        "available_date": available,
        "common_shares": shares,
        "distb_shares": shares,
        "treasury_shares": 0.0,
    }


def _write_synthetic_stage2(tmp_path: Path) -> tuple[dict[str, Path], Path]:
    bench_path = tmp_path / "102110.pkl"
    _make_price_frame("2015-01-02", "2026-12-03", 100.0, 0.02).to_pickle(bench_path)

    stocks_dir = tmp_path / "stocks"
    stocks_dir.mkdir()
    codes = ("000001", "000002")
    for idx, code in enumerate(codes):
        frame = _make_price_frame("2015-01-02", "2026-12-03", 50_000.0 + 5_000.0 * idx, 1.0)
        frame.to_pickle(stocks_dir / f"{code}.pkl")

    flow_dir = tmp_path / "flow"
    flow_dir.mkdir()
    flow_dates = pd.bdate_range("2015-01-02", "2026-12-02")
    for code in codes:
        pd.DataFrame(
            {"foreign_net": 0.0, "inst_net": 0.0, "net_sum": 0.0}, index=flow_dates
        ).to_pickle(flow_dir / f"{code}.pkl")

    qmj_records: list[dict[str, object]] = []
    share_records: list[dict[str, object]] = []
    for code in codes:
        shares = 10_000_000.0 if code == "000001" else 20_000_000.0
        for year in range(2015, 2026):
            avail = date(year + 1, 3, 31).isoformat()
            qmj_records.append(_qmj_dict(code, year, avail))
            share_records.append(_share_dict(code, year, avail, shares))

    unadj: dict[str, dict[str, float]] = {code: {} for code in codes}
    for snap in SNAPSHOT_DATES:
        ts = pd.Timestamp(snap)
        for idx, code in enumerate(codes):
            frac = (ts - pd.Timestamp("2015-01-02")).days / 365.25
            price = 50_000.0 + 5_000.0 * idx + frac * 365.0
            unadj[code][snap] = round(float(price), 2)

    pit_mcap = tmp_path / "pit_mcap_h021_full.json"
    pit_mcap.write_text(
        json.dumps(
            {
                "schema_version": "1",
                "as_of": "2026-12-02",
                "seed_codes": list(codes),
                "coverage": 1.0,
                "share_records": share_records,
                "unadjusted_closes": unadj,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    dart_qmj = tmp_path / "dart_pit_qmj_h021_full.json"
    dart_qmj.write_text(json.dumps(qmj_records, ensure_ascii=False), encoding="utf-8")

    ledger = tmp_path / "ledger.jsonl"
    stage1_row = {
        "hypothesis_id": H021_ID,
        "arm_name": ARM_NAME,
        "mode": "is_only",
        "stage1_passed": True,
        "stage2_passed": False,
        "n_trials": 1,
        "failures": [],
        "config_fingerprint": s2._config_fingerprint(),  # noqa: SLF001
    }
    ledger.write_text(json.dumps(stage1_row) + "\n", encoding="utf-8")
    return {
        "bench": bench_path,
        "stocks_dir": stocks_dir,
        "flow_cache": flow_dir,
        "pit_mcap": pit_mcap,
        "dart_qmj": dart_qmj,
    }, ledger


def test_stage2_ledger_guards(tmp_path: Path) -> None:
    ledger = tmp_path / "ledger.jsonl"
    with pytest.raises(SystemExit, match="원장 파일"):
        s2._find_stage1_row(ledger)  # noqa: SLF001
    ledger.write_text(
        json.dumps(
            {
                "hypothesis_id": H021_ID,
                "arm_name": ARM_NAME,
                "mode": "is_only",
                "stage1_passed": True,
                "failures": [],
                "config_fingerprint": "wrong",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    with pytest.raises(SystemExit, match="config fingerprint"):
        s2._find_stage1_row(ledger)  # noqa: SLF001
    stage2_row = {
        "hypothesis_id": H021_ID,
        "arm_name": ARM_NAME,
        "mode": "is_only",
        "stage1_passed": True,
        "failures": [],
        "config_fingerprint": s2._config_fingerprint(),  # noqa: SLF001
    }
    again = dict(stage2_row, mode="oos_holdout")
    ledger.write_text(
        json.dumps(stage2_row) + "\n" + json.dumps(again) + "\n", encoding="utf-8"
    )
    with pytest.raises(SystemExit, match="이미 평가"):
        s2._find_stage1_row(ledger)  # noqa: SLF001


def test_stage2_requires_explicit_allow_oos(tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="explicit --allow-oos"):
        s2.main(["--ledger", str(tmp_path / "l.jsonl")])


def test_stage2_snapshot_end_uses_2026_11_16() -> None:
    assert date(2026, 11, 16) == s2.STAGE2_SNAPSHOT_END
    assert date(2026, 12, 2) == s2.STAGE2_END
    assert date(2024, 1, 1) == s2.HOLDOUT_START
    # 종료일 초과 행 절단 확인용 추가 날짜(2026-12-03 제외)
    assert date(2026, 12, 3) > s2.STAGE2_END
    assert date(2016, 4, 1) + timedelta(days=1) < s2.STAGE2_END


def test_stage2_e2e_synthetic_writes_report_and_second_ledger_row(tmp_path: Path) -> None:
    paths, ledger = _write_synthetic_stage2(tmp_path)
    out_md = tmp_path / "stage2.md"
    out_json = tmp_path / "stage2.json"
    s2.main(
        [
            "--bench-file",
            str(paths["bench"]),
            "--stocks-dir",
            str(paths["stocks_dir"]),
            "--flow-cache",
            str(paths["flow_cache"]),
            "--pit-mcap",
            str(paths["pit_mcap"]),
            "--dart-qmj",
            str(paths["dart_qmj"]),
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
    assert payload["hypothesis_id"] == H021_ID
    assert payload["mode"] == "oos_holdout"
    assert payload["executor_mode"] == "paper_only"
    assert payload["stage1_passed"] is True
    assert payload["n_trials"] == 2
    assert payload["not_tested"] == []
    assert payload["data_audit"]["rows_trimmed_after_end"] == 3
    assert payload["data_audit"]["is_snapshot_count"] == 2
    assert payload["data_audit"]["oos_snapshot_count"] == 3
    assert payload["full_wfo"]["blocks"] >= 8
    assert all(payload["g0_full"].values())
    assert all(payload["g0_holdout"].values())
    assert payload["holdout_summary"] is not None
    assert payload["data_manifest_sha256"]["PIT_MCAP_H021_FULL"]
    assert payload["frozen_code_sha256"]["src/research/h021_signals.py"]
    rows = [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 2
    row = rows[-1]
    assert row["hypothesis_id"] == H021_ID
    assert row["mode"] == "oos_holdout"
    assert row["executor_mode"] == "paper_only"
    assert row["n_trials"] == 2
    assert row["stage1_passed"] is True
    assert row["not_tested"] == []
