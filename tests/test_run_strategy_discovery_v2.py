"""Strategy Discovery v2 CLI — IS 전용 실행·원장·보고서 테스트."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from scripts.run_strategy_discovery_v2 import main

N_CODES = 6
N_DAYS = 300
IS_START = "2021-01-01"
IS_END = "2022-03-31"
N_CANDIDATES = 8
FINGERPRINT_LENGTH = 64


def _synthetic_cache(root: Path) -> tuple[str, str, str]:
    rng = np.random.default_rng(17)
    idx = pd.bdate_range(IS_START, periods=N_DAYS)
    data_dir = root / "cache"
    data_dir.mkdir()
    codes = [f"C{i:02d}" for i in range(N_CODES)]
    for pos, code in enumerate(codes):
        rets = rng.normal(0.0002 + pos * 0.00003, 0.01, N_DAYS)
        close = 10_000.0 * np.cumprod(1.0 + rets)
        pd.DataFrame(
            {
                "open": close,
                "high": close * 1.005,
                "low": close * 0.995,
                "close": close,
                "volume": [2_000_000.0] * N_DAYS,
            },
            index=idx,
        ).to_pickle(data_dir / f"{code}.pkl")
    market = pd.DataFrame(
        {"close": 100.0 + np.cumsum(rng.normal(0.01, 0.2, N_DAYS))}, index=idx
    )
    market_path = root / "market.pkl"
    market.to_pickle(market_path)
    tickers_path = root / "tickers.json"
    tickers_path.write_text(json.dumps(codes), encoding="utf-8")
    return str(data_dir), str(market_path), str(tickers_path)


def _argv(  # noqa: PLR0913, PLR0917 — CLI 인자 조립
    data_dir: str,
    market: str,
    tickers: str,
    out: Path,
    json_out: Path,
    ledger: Path,
    *extra: str,
) -> list[str]:
    return [
        "run_strategy_discovery_v2.py",
        "--data", data_dir,
        "--market-file", market,
        "--tickers", tickers,
        "--start", IS_START,
        "--end", IS_END,
        "--out", str(out),
        "--json-out", str(json_out),
        "--ledger", str(ledger),
        "--top-k", "3",
        "--buffer-rank", "5",
        "--rebalance-days", "20",
        "--min-cross-section", "5",
        *extra,
    ]


def test_discovery_v2_blocks_oos_range_by_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir, market, tickers = _synthetic_cache(tmp_path)
    argv = _argv(
        data_dir,
        market,
        tickers,
        tmp_path / "out.md",
        tmp_path / "out.json",
        tmp_path / "ledger.jsonl",
        "--end", "2024-06-30",
    )
    monkeypatch.setattr(sys, "argv", argv)
    with pytest.raises(SystemExit):
        main()


def test_discovery_v2_runs_candidates_regime_defense_and_ledger(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir, market, tickers = _synthetic_cache(tmp_path)
    out_md = tmp_path / "out.md"
    out_json = tmp_path / "out.json"
    ledger = tmp_path / "ledger.jsonl"
    argv = _argv(
        data_dir,
        market,
        tickers,
        out_md,
        out_json,
        ledger,
        "--run-all-candidates",
        "--regime-defense",
    )
    monkeypatch.setattr(sys, "argv", argv)
    main()

    payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert payload["config"]["start"] == IS_START
    assert payload["config"]["end"] == IS_END
    assert payload["ic_reports"]
    assert len(payload["candidates"]) == N_CANDIDATES
    assert set(payload["gates"]) == set(payload["candidates"])
    assert all(
        gate["executor_mode"] == "paper_only"
        for gate in payload["gates"].values()
        if "executor_mode" in gate
    )
    evaluated = [
        name for name, row in payload["candidates"].items()
        if row.get("status") == "evaluated"
    ]
    assert evaluated
    assert payload["ledger_trials"] == len(evaluated)
    assert len(ledger.read_text(encoding="utf-8").splitlines()) == len(evaluated)
    assert out_md.exists() and out_md.stat().st_size > 0
    first = json.loads(ledger.read_text(encoding="utf-8").splitlines()[0])
    assert len(first["config_fingerprint"]) == FINGERPRINT_LENGTH
