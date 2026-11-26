"""공식 모드 러너 테스트 (게이트·잔여 알파 자동 부착, 빈 WFO 거부)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from scripts.compare_kmomentum_s003 import main

CODES = ("900001", "900002")
TRADING_DAYS = 260
IS_END_OFFSET = 150
OOS_START_OFFSET = 151


def _synthetic_data(root: Path) -> dict[str, str]:
    rng = np.random.default_rng(42)
    idx = pd.bdate_range("2024-01-01", periods=TRADING_DAYS)
    data_dir = root / "cache"
    data_dir.mkdir()
    for pos, code in enumerate(CODES):
        drift = 0.0004 + pos * 0.0002
        rets = drift + rng.normal(0.0, 0.008, TRADING_DAYS)
        close = 10000.0 * np.cumprod(1.0 + rets)
        frame = pd.DataFrame(
            {
                "open": close * (1.0 + rng.normal(0.0, 0.001, TRADING_DAYS)),
                "high": close * 1.01,
                "low": close * 0.99,
                "close": close,
                "volume": 1_000_000,
            },
            index=idx,
        )
        frame.to_pickle(data_dir / f"{code}.pkl")
    market = pd.DataFrame(
        {
            "open": 100.0 + np.cumsum(rng.normal(0.05, 0.4, TRADING_DAYS)),
            "high": 101.0,
            "low": 99.0,
            "close": 100.0 + np.cumsum(rng.normal(0.05, 0.4, TRADING_DAYS)),
            "volume": 1_000_000,
        },
        index=idx,
    )
    market_path = root / "market.pkl"
    market.to_pickle(market_path)
    tickers_path = root / "tickers.json"
    tickers_path.write_text(json.dumps(list(CODES)), encoding="utf-8")
    return {
        "data_dir": str(data_dir),
        "tickers": str(tickers_path),
        "market": str(market_path),
        "is_start": idx[60].date().isoformat(),
        "is_end": idx[IS_END_OFFSET].date().isoformat(),
        "oos_start": idx[OOS_START_OFFSET].date().isoformat(),
        "oos_end": idx[-1].date().isoformat(),
    }


def _argv(
    ctx: dict[str, str], out: Path, json_out: Path, *extra: str
) -> list[str]:
    return [
        "compare_kmomentum_s003.py",
        "--data", ctx["data_dir"],
        "--tickers", ctx["tickers"],
        "--market-file", ctx["market"],
        "--strategies", "allocator",
        "--is-start", ctx["is_start"],
        "--is-end", ctx["is_end"],
        "--oos-start", ctx["oos_start"],
        "--oos-end", ctx["oos_end"],
        "--out", str(out),
        "--json-out", str(json_out),
        *extra,
    ]


def test_runner_attaches_gate_and_rejects_empty_wfo_in_official_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = _synthetic_data(tmp_path)
    argv = _argv(
        ctx, tmp_path / "out.md", tmp_path / "out.json",
        "--official", "--wfo-step", "0",
    )
    monkeypatch.setattr(sys, "argv", argv)
    with pytest.raises(SystemExit):
        main()


def test_runner_outputs_attribution_and_gate_manifest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = _synthetic_data(tmp_path)
    out_json = tmp_path / "out.json"
    argv = _argv(
        ctx, tmp_path / "out.md", out_json,
        "--official",
        "--wfo-is-days", "90", "--wfo-oos-days", "60", "--wfo-step", "60",
    )
    monkeypatch.setattr(sys, "argv", argv)
    main()
    payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert payload["wfo"], "official mode must produce non-empty WFO"
    assert "oos" in payload["attribution"] and "is" in payload["attribution"]
    assert "config_fingerprint" in payload["gate"]
