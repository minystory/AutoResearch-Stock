"""Strategy Discovery v2 CLI — IS 전용 실행·원장·보고서 테스트."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from scripts.run_strategy_discovery_v2 import (
    _entry_probability,
    _family_trial_count,
    main,
)
from src.backtest.engine import CostModel
from src.backtest.summary import BacktestOutput, BacktestSummary
from src.research.edge_stress import _run_placebo_multi

N_CODES = 6
N_DAYS = 300
IS_START = "2021-01-01"
IS_END = "2022-03-31"
N_CANDIDATES = 8
FINGERPRINT_LENGTH = 64
EXPECTED_HOLD_DAYS = 20
MAX_ENTRY_PROB = 0.5
MAX_OCCUPANCY_GAP = 0.15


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


def _summary(total_trades: int, avg_hold_days: float) -> BacktestSummary:
    return BacktestSummary(
        net_return_pct=0.0,
        cagr_pct=0.0,
        max_drawdown_pct=0.0,
        sharpe_ratio=0.0,
        hit_ratio_pct=0.0,
        total_trades=total_trades,
        total_profit_krw=0,
        total_fees_krw=0,
        avg_hold_days=avg_hold_days,
    )


def test_entry_probability_uses_free_slot_days_without_saturation() -> None:
    output = BacktestOutput(
        summary=_summary(total_trades=40, avg_hold_days=20.4),
        equity_curve=pd.DataFrame(),
    )
    probability, hold_days = _entry_probability(output, n_days=200, max_positions=5)
    assert hold_days == EXPECTED_HOLD_DAYS
    assert probability == pytest.approx(40.0 / 200.0)
    assert probability < MAX_ENTRY_PROB


def test_multi_position_placebo_occupancy_tracks_strategy_occupancy() -> None:
    idx = pd.bdate_range("2021-01-04", periods=300)
    prices = {
        f"C{i}": pd.DataFrame(
            {
                "open": 100.0 * (1.002 ** np.arange(300)),
                "high": 100.0 * (1.002 ** np.arange(300)) * 1.01,
                "low": 100.0 * (1.002 ** np.arange(300)) * 0.99,
                "close": 100.0 * (1.002 ** np.arange(300)),
                "volume": [2_000_000.0] * 300,
            },
            index=idx,
        )
        for i in range(6)
    }
    universe = {stamp.date(): sorted(prices) for stamp in idx}
    probability, hold_days = _entry_probability(
        BacktestOutput(
            summary=_summary(total_trades=60, avg_hold_days=15.0),
            equity_curve=pd.DataFrame(),
        ),
        n_days=len(idx),
        max_positions=5,
    )
    trades, _, _ = _run_placebo_multi(
        prices,
        universe,
        entry_prob=probability,
        hold_days=hold_days,
        max_positions=5,
        cost=CostModel(),
        year_tax_table=True,
        seed=7,
        capital=10_000_000,
    )
    strategy_occupancy = 60 * hold_days / (len(idx) * 5)
    placebo_occupancy = len(trades) * hold_days / (len(idx) * 5)
    assert abs(placebo_occupancy - strategy_occupancy) < MAX_OCCUPANCY_GAP


def test_family_trial_count_is_independent_of_candidate_order() -> None:
    forward = ["mom_6_1", "low_vol_60", "rev_20", "dist_52w_high"]
    reverse = list(reversed(forward))
    forward_trials = {
        name: _family_trial_count(3, len(forward), True) for name in forward
    }
    reverse_trials = {
        name: _family_trial_count(3, len(reverse), True) for name in reverse
    }
    assert forward_trials == reverse_trials
    assert set(forward_trials.values()) == {11}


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
