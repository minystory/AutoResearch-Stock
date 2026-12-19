"""H-023 단기자금 코어 + 미국 ETF CCI9 A2 신호·실행 단위 테스트."""

# ruff: noqa: PLR2004

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from scripts import run_h023
from src.research.h017_core import H017Config, H017Cost, RunSpec, run_portfolio
from src.research.h023_signals import (
    H023_CCI_CONFIRM_LEVEL,
    H023_CCI_LEVEL,
    H023_CORE_CAPITAL,
    H023_CORE_COST,
    H023_CORE_WEIGHT,
    H023_DEFAULT_CONFIG,
    H023_FX_HALF,
    H023_MA_TREND,
    H023_MIN_ADTV,
    H023_SATELLITE_CAPITAL,
    H023_SATELLITE_CODES,
    H023_SATELLITE_WEIGHT,
    H023_SELL_TAX,
    H023_TOTAL_CAPITAL,
    H023_US_COMMISSION,
    H023_US_COST,
    H023_W_MAX,
    H023_WITHHOLD,
    _after_withholding_ohlc,
    _fx_before_series,
    build_core_curve,
    check_h023_prefix_invariance,
    compute_h023_signal,
    convert_us_frame_to_krw,
    load_sealed_fx,
    load_sealed_krx_etf,
    load_sealed_us,
)


def _make_us_frame(n: int = 340) -> pd.DataFrame:
    dates = pd.bdate_range(start="2016-01-04", periods=n)
    px = 100.0
    closes: list[float] = []
    for i in range(n):
        px *= 1.006 if i % 7 == 0 else (0.992 if i % 5 == 0 else 1.001)
        closes.append(float(px))
    close = np.asarray(closes, dtype=float)
    return pd.DataFrame(
        {
            "open": close * 0.999,
            "high": close * 1.006,
            "low": close * 0.994,
            "close": close,
            "adj": close,
            "volume": np.full(n, 1.0e8, dtype=float),
            "div": np.zeros(n, dtype=float),
        },
        index=dates,
    )


def _make_ohlcv(n: int = 340, start: str = "2016-01-04", base: float = 100.0) -> pd.DataFrame:
    dates = pd.bdate_range(start=start, periods=n)
    close = base + np.arange(n, dtype=float) * 0.1
    return pd.DataFrame(
        {
            "open": close,
            "high": close * 1.01,
            "low": close * 0.99,
            "close": close,
            "volume": np.full(n, 5.0e7, dtype=float),
        },
        index=dates,
    )


def test_h023_constants_and_cost_conventions() -> None:
    assert H023_TOTAL_CAPITAL == 50_000_000
    assert H023_SATELLITE_CAPITAL == 15_000_000
    assert H023_CORE_CAPITAL == 35_000_000
    assert H023_CORE_WEIGHT == 0.70
    assert H023_SATELLITE_WEIGHT == 0.30
    assert H023_SATELLITE_CODES == ("SPY", "QQQ", "TLT", "GLD")
    assert H023_DEFAULT_CONFIG.entry_mode == "single_100"
    assert H023_DEFAULT_CONFIG.w_max == H023_W_MAX == 0.34
    assert H023_CCI_LEVEL == -100.0
    assert H023_CCI_CONFIRM_LEVEL == -50.0
    assert H023_MA_TREND == 200
    assert H023_MIN_ADTV == 2_000_000_000.0
    assert H023_SELL_TAX == 0.0
    assert H023_US_COMMISSION == 0.0001
    assert H023_FX_HALF == 0.001
    assert H023_WITHHOLD == 0.15
    assert H023_US_COST.commission == pytest.approx(0.0011)
    assert H023_US_COST.slippage == pytest.approx(0.0002)
    defaults = H017Config()
    assert H023_DEFAULT_CONFIG.k_sl == defaults.k_sl
    assert H023_DEFAULT_CONFIG.k_tp1 == defaults.k_tp1
    assert H023_DEFAULT_CONFIG.k_trail == defaults.k_trail
    assert H023_DEFAULT_CONFIG.max_hold == defaults.max_hold


def test_after_withholding_ohlc_reduces_dividend_by_15pct() -> None:
    raw = pd.DataFrame(
        {
            "open": [100.0, 97.0, 95.0],
            "high": [101.0, 98.0, 96.0],
            "low": [99.0, 94.0, 94.0],
            "close": [100.0, 95.0, 95.0],
            "adj": [100.0, 100.0, 100.0],
            "volume": [1.0, 1.0, 1.0],
            "div": [0.0, 5.0, 0.0],
        },
        index=pd.bdate_range("2020-01-01", periods=3),
    )
    out = _after_withholding_ohlc(raw)
    assert float(out["close"].iloc[0]) == pytest.approx(100.0)
    assert float(out["close"].iloc[1]) == pytest.approx(99.25)
    assert float(out["close"].iloc[2]) == pytest.approx(99.25)
    assert float(out["high"].iloc[2] / out["close"].iloc[2]) == pytest.approx(96.0 / 95.0)


def test_fx_before_d_minus_one_and_krw_conversion() -> None:
    fx = pd.Series(
        [1000.0, 1100.0, 1200.0],
        index=pd.to_datetime(["2020-01-01", "2020-01-02", "2020-01-03"]),
    )
    days = pd.DatetimeIndex(pd.to_datetime(["2020-01-02", "2020-01-03", "2020-01-04"]))
    got = _fx_before_series(fx, days)
    assert got.tolist() == [1000.0, 1100.0, 1200.0]
    raw = pd.DataFrame(
        {
            "open": [100.0, 101.0, 102.0],
            "high": [102.0, 103.0, 104.0],
            "low": [98.0, 99.0, 100.0],
            "close": [101.0, 102.0, 103.0],
            "adj": [101.0, 102.0, 103.0],
            "volume": [10.0, 10.0, 10.0],
            "div": [0.0, 0.0, 0.0],
        },
        index=days,
    )
    common = pd.DatetimeIndex([pd.Timestamp("2020-01-02"), pd.Timestamp("2020-01-03")])
    conv = convert_us_frame_to_krw(raw, fx, common_index=common)
    assert float(conv.loc["2020-01-02", "close"]) == pytest.approx(101.0 * 1000.0)
    assert float(conv.loc["2020-01-03", "close"]) == pytest.approx(102.0 * 1100.0)


def test_sealed_loaders_reject_oos_rows(tmp_path: Path) -> None:
    us = _make_us_frame(3)
    us.index = pd.to_datetime(["2023-12-27", "2023-12-28", "2024-01-02"])
    p_us = tmp_path / "SPY.pkl"
    us.to_pickle(p_us)
    with pytest.raises(SystemExit, match="OOS"):
        load_sealed_us(p_us, "SPY")

    krx = _make_ohlcv(3).drop(columns=[])
    krx.index = pd.to_datetime(["2023-12-27", "2023-12-28", "2024-01-02"])
    p_krx = tmp_path / "130730.pkl"
    krx.to_pickle(p_krx)
    with pytest.raises(SystemExit, match="OOS"):
        load_sealed_krx_etf(p_krx, "130730")

    fx = pd.DataFrame(
        {"close": [1300.0, 1301.0, 1302.0]},
        index=pd.to_datetime(["2023-12-27", "2023-12-28", "2024-01-02"]),
    )
    p_fx = tmp_path / "fx.pkl"
    fx.to_pickle(p_fx)
    with pytest.raises(SystemExit, match="OOS"):
        load_sealed_fx(p_fx)


def test_core_curve_buy_and_hold_accounting() -> None:
    days = pd.bdate_range("2020-01-01", periods=3)
    frame = pd.DataFrame(
        {
            "open": [100_000.0, 101_000.0, 102_000.0],
            "high": [101_000.0, 102_000.0, 103_000.0],
            "low": [99_000.0, 100_000.0, 101_000.0],
            "close": [100_000.0, 102_000.0, 103_000.0],
            "volume": [1.0, 1.0, 1.0],
        },
        index=days,
    )
    cost = H017Cost(commission=0.001, slippage=0.001, sell_tax=0.0)
    core = build_core_curve(frame, days, capital=1_000_000, cost=cost)
    unit = cost.buy_price(100_000)
    expected_qty = 1_000_000 // unit
    expected_cash = 1_000_000 - expected_qty * unit
    assert core.qty == expected_qty
    assert core.cash == pytest.approx(expected_cash)
    assert core.fees == expected_qty * (unit - 100_000)
    assert float(core.equity.iloc[0]) == pytest.approx(expected_cash + expected_qty * 100_000.0)
    assert float(core.equity.iloc[-1]) == pytest.approx(expected_cash + expected_qty * 103_000.0)


def test_h023_signal_filters_and_prefix_invariance() -> None:
    frame = _make_us_frame(340)
    regime_on = pd.Series(True, index=frame.index, dtype=bool)
    sig = compute_h023_signal(frame, regime_on)
    assert isinstance(sig, pd.Series)
    assert bool(compute_h023_signal(frame, pd.Series(False, index=frame.index)).any()) is False
    low_vol = frame.copy()
    low_vol["volume"] = 1.0
    assert bool(compute_h023_signal(low_vol, regime_on).any()) is False
    # prefix 불변성(SMA200·Lambert CCI9·ATR 모두 인과적)
    dyn = _make_us_frame(360)
    ok, reason = check_h023_prefix_invariance({"SPY": dyn}, regime_on)
    assert ok, reason


def test_combine_sleeves_summary_and_index_guard() -> None:
    days = pd.bdate_range("2020-01-02", periods=5)
    close = np.linspace(100.0, 104.0, len(days))
    bench = pd.DataFrame(
        {
            "open": close,
            "high": close * 1.01,
            "low": close * 0.99,
            "close": close,
            "volume": np.full(len(days), 1.0e9),
        },
        index=days,
    )
    inds = {
        "SPY": bench.assign(atr14=1.0, adtv20=5.0e9, tradable=True),
    }
    signals = {"SPY": pd.Series(False, index=days, dtype=bool)}
    sat = run_portfolio(
        inds,
        signals,
        bench,
        RunSpec(
            cost=H023_US_COST,
            cfg=H023_DEFAULT_CONFIG,
            start=days[0],
            end=days[-1],
            starting_capital=H023_SATELLITE_CAPITAL,
        ),
    )
    core = build_core_curve(
        bench,
        days,
        capital=H023_CORE_CAPITAL,
        cost=H023_CORE_COST,
    )
    combined = run_h023._combine_sleeves(sat, core)  # noqa: SLF001
    expected_net = (
        (float(sat.equity.iloc[-1]) + float(core.equity.iloc[-1])) / 50_000_000 * 100 - 100
    )
    assert combined.summary.net_return_pct == pytest.approx(round(expected_net, 2), abs=0.02)
    assert combined.summary.total_trades == 0
    assert combined.total_fees == int(sat.total_fees) + int(core.fees)
    bad_core = build_core_curve(
        bench.iloc[:-1], days[:-1], capital=H023_CORE_CAPITAL, cost=H023_CORE_COST
    )
    with pytest.raises(ValueError, match="mismatch"):
        run_h023._combine_sleeves(sat, bad_core)  # noqa: SLF001


def _write_synthetic_runner_inputs(tmp_path: Path) -> dict[str, Path]:
    us_dir = tmp_path / "us"
    us_dir.mkdir()
    paths: dict[str, Path] = {}
    base = _make_us_frame(345)
    for i, code in enumerate(H023_SATELLITE_CODES):
        frame = base.copy()
        frame["close"] = frame["close"] * (1.0 + 0.03 * i)
        frame["adj"] = frame["close"]
        frame["open"] = frame["open"] * (1.0 + 0.03 * i)
        frame["high"] = frame["high"] * (1.0 + 0.03 * i)
        frame["low"] = frame["low"] * (1.0 + 0.03 * i)
        path = us_dir / f"{code}.pkl"
        frame.to_pickle(path)
        paths[code] = path
    fx = pd.DataFrame(
        {"close": np.full(len(base), 1100.0)},
        index=pd.bdate_range(start="2015-12-24", periods=len(base)),
    )
    fx_path = tmp_path / "fx.pkl"
    fx.to_pickle(fx_path)
    core = _make_ohlcv(len(base), start="2016-01-04", base=100_000.0)
    core_path = tmp_path / "130730.pkl"
    core.to_pickle(core_path)
    bench = _make_ohlcv(len(base), start="2016-01-04", base=100.0)
    bench_path = tmp_path / "102110.pkl"
    bench.to_pickle(bench_path)
    paths.update({"fx": fx_path, "core": core_path, "bench": bench_path})
    return paths


def test_runner_oos_and_duplicate_ledger_guards(tmp_path: Path) -> None:
    paths = _write_synthetic_runner_inputs(tmp_path)
    with pytest.raises(SystemExit, match="sealed"):
        run_h023.main(
            [
                "--us-dir",
                str(paths["SPY"].parent),
                "--fx-file",
                str(paths["fx"]),
                "--core-etf",
                str(paths["core"]),
                "--bench-file",
                str(paths["bench"]),
                "--allow-oos",
                "--out-md",
                str(tmp_path / "r.md"),
                "--out-json",
                str(tmp_path / "r.json"),
                "--ledger",
                str(tmp_path / "ledger.jsonl"),
            ]
        )
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text('{"hypothesis_id": "H-023"}\n', encoding="utf-8")
    with pytest.raises(SystemExit, match="already evaluated"):
        run_h023.main(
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
                str(tmp_path / "r.md"),
                "--out-json",
                str(tmp_path / "r.json"),
                "--ledger",
                str(ledger),
            ]
        )


def test_runner_e2e_synthetic_is_writes_report_and_one_ledger_row(tmp_path: Path) -> None:
    paths = _write_synthetic_runner_inputs(tmp_path)
    out_md = tmp_path / "h023.md"
    out_json = tmp_path / "h023.json"
    ledger = tmp_path / "ledger.jsonl"
    run_h023.main(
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
        ]
    )
    assert out_md.exists()
    assert out_json.exists()
    payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert payload["hypothesis_id"] == "H-023"
    assert payload["mode"] == "is_only"
    assert payload["not_tested"] == ["oos_not_evaluated"]
    assert payload["n_trials"] == 1
    assert all(payload["g0"].values())
    rows = [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines() if line]
    assert len(rows) == 1
    row = rows[0]
    assert row["hypothesis_id"] == "H-023"
    assert row["mode"] == "is_only"
    assert row["n_trials"] == 1
    assert row["config_fingerprint"]
