"""paper_trade 수집 부분 실패 원자화(RT-05) 테스트.

S-003 전략 조건은 건드리지 않는다. 부분 수집 시 실패를 loud하게
(DataGapError → 종료 코드 1, signals.json 미갱신) 검증한다.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import paper_trade
from paper_trade import SYMBOLS, DataGapError, compute_signals


def _frame(symbol: str, closes: list[float]) -> pd.DataFrame:
    idx = pd.date_range("2026-09-01", periods=len(closes), freq="B")
    return pd.DataFrame(
        {
            "timestamp": idx,
            "symbol": symbol,
            "open": closes,
            "high": closes,
            "low": closes,
            "close": closes,
            "volume": [1000] * len(closes),
        }
    )


def _entry_closes() -> list[float]:
    """r20 > 0 이고 r5 <= -5 인 ENTRY 유발 시계열 (70 bars)."""
    closes = [100.0] * 50
    # t-20..t-6: 100 → 120 상승
    closes += [100.0 + (20.0 * i / 14) for i in range(15)]
    # t-5..t: 120 → 110 하락 (r5 ≈ -8.3%)
    closes += [120.0 - (10.0 * i / 5) for i in range(1, 6)]
    return closes


def four_symbol_data() -> dict:
    return {sym: _frame(sym, [100.0] * 70) for sym in SYMBOLS[:4]}


def full_entry_data() -> dict:
    return {sym: _frame(sym, _entry_closes()) for sym in SYMBOLS}


def _ok_fetch(*_args: object, **_kwargs: object) -> dict:
    return full_entry_data()


def _gap_fetch(*_args: object, **_kwargs: object) -> dict:
    return four_symbol_data()


def test_compute_signals_raises_on_partial_data() -> None:
    with pytest.raises(DataGapError):
        compute_signals(four_symbol_data())


def test_corporate_action_exclusions_default_empty() -> None:
    assert not paper_trade.CORPORATE_ACTION_EXCLUSIONS


def test_excluded_symbol_forced_hold_with_log(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    target = SYMBOLS[0]
    monkeypatch.setattr(paper_trade, "CORPORATE_ACTION_EXCLUSIONS", {target})
    signals = compute_signals(full_entry_data())
    by_sym = {s["symbol"]: s for s in signals}
    assert by_sym[target]["signal"] == "HOLD"
    assert by_sym[target]["execution_date"] is None
    assert by_sym[target]["expected_entry_price"] is None
    assert by_sym[target]["expected_exit_date"] is None
    for sym in SYMBOLS[1:]:
        assert by_sym[sym]["signal"] == "ENTRY"
    assert f"[EXCLUDED corp-action] {target}" in capsys.readouterr().out


def test_exclusion_runs_after_gap_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(paper_trade, "CORPORATE_ACTION_EXCLUSIONS", {SYMBOLS[4]})
    with pytest.raises(DataGapError):
        compute_signals(four_symbol_data())


def test_main_gap_does_not_overwrite_signals_and_positions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log_file = tmp_path / "signals.json"
    pos_file = tmp_path / "positions.json"
    trades_file = tmp_path / "trades.json"
    monkeypatch.setattr(paper_trade, "LOG_FILE", str(log_file))
    monkeypatch.setattr(paper_trade, "POSITIONS_FILE", str(pos_file))
    monkeypatch.setattr(paper_trade, "TRADES_FILE", str(trades_file))
    monkeypatch.setattr(paper_trade, "fetch_data", _ok_fetch)
    monkeypatch.setattr(sys, "argv", ["paper_trade.py"])

    assert paper_trade.main() == 0
    log = json.loads(log_file.read_text(encoding="utf-8"))
    assert len(log) == 1
    positions_after_ok = json.loads(pos_file.read_text(encoding="utf-8"))

    monkeypatch.setattr(paper_trade, "fetch_data", _gap_fetch)
    assert paper_trade.main() == 1
    log_after_gap = json.loads(log_file.read_text(encoding="utf-8"))
    assert log_after_gap == log
    assert json.loads(pos_file.read_text(encoding="utf-8")) == positions_after_ok
