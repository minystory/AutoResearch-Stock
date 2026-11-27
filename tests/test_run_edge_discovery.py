"""엣지 탐색 CLI 파이프라인 테스트."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from scripts.run_edge_discovery import main

N_CODES = 12
N_DAYS = 780
IS_START = "2021-01-01"
IS_END = "2023-12-31"


def _synthetic_cache(root: Path) -> tuple[str, str, str]:
    rng = np.random.default_rng(11)
    idx = pd.bdate_range("2021-01-01", periods=N_DAYS)
    data_dir = root / "cache"
    data_dir.mkdir()
    codes = [f"C{i:02d}" for i in range(N_CODES)]
    for pos, code in enumerate(codes):
        rets = rng.normal(0.0003 + pos * 0.00002, 0.012, N_DAYS)
        close = 10_000.0 * np.cumprod(1.0 + rets)
        pd.DataFrame(
            {
                "open": close,
                "high": close * 1.005,
                "low": close * 0.995,
                "close": close,
                "volume": [2_000_000] * N_DAYS,
            },
            index=idx,
        ).to_pickle(data_dir / f"{code}.pkl")
    market = pd.DataFrame({"close": 100.0 + np.cumsum(rng.normal(0.02, 0.3, N_DAYS))}, index=idx)
    market_path = root / "market.pkl"
    market.to_pickle(market_path)
    tickers_path = root / "tickers.json"
    tickers_path.write_text(json.dumps(codes), encoding="utf-8")
    return str(data_dir), str(market_path), str(tickers_path)


def _argv(
    data_dir: str,
    market: str,
    tickers: str,
    out: Path,
    json_out: Path,
    *extra: str,
) -> list[str]:
    return [
        "run_edge_discovery.py",
        "--data", data_dir,
        "--market-file", market,
        "--tickers", tickers,
        "--start", IS_START,
        "--end", IS_END,
        "--out", str(out),
        "--json-out", str(json_out),
        *extra,
    ]


def test_discovery_runner_blocks_oos_range_by_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir, market, tickers = _synthetic_cache(tmp_path)
    argv = _argv(
        data_dir, market, tickers, tmp_path / "out.md", tmp_path / "out.json",
        "--end", "2024-06-30",
    )
    monkeypatch.setattr(sys, "argv", argv)
    with pytest.raises(SystemExit):
        main()


def test_discovery_runner_executes_ic_then_stress_gate_on_synthetic_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir, market, tickers = _synthetic_cache(tmp_path)
    out_json = tmp_path / "out.json"
    argv = _argv(
        data_dir, market, tickers, tmp_path / "out.md", out_json,
        "--run-all-candidates",
    )
    monkeypatch.setattr(sys, "argv", argv)
    main()
    payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert payload.get("ic_reports")
    assert payload.get("candidates")
    assert payload.get("stress_gates")
    assert set(payload["stress_gates"]) == set(payload["candidates"])
