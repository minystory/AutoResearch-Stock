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
from position_tracker import PositionTracker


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


def _single_bar(symbol: str, open_: float, close: float) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "timestamp": [pd.Timestamp("2026-08-26")],
            "symbol": [symbol],
            "open": [open_],
            "high": [open_],
            "low": [close],
            "close": [close],
            "volume": [1000],
        }
    )


def _open_position(
    tracker: PositionTracker, symbol: str, market_open: float, entry_date: str = "2026-08-25"
) -> None:
    tracker.create_entry(
        {
            "strategy_id": "S-003",
            "strategy_version": "1.0",
            "symbol": symbol,
            "signal_date": "2026-08-24",
            "signal_close": market_open,
            "signal": "ENTRY",
            "expected_entry_price": market_open,
            "execution_date": entry_date,
            "expected_exit_date": "2026-09-22",
        },
        entry_date,
    )
    tracker.fill_pending(symbol, market_open, entry_date)


def test_execute_positions_stop_preempts_d20_and_mtm(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """RT-12 회귀 잠금: -7% 도달 OPEN 포지션은 D20 이전 날짜에 STOP 청산되고 D20/MTM을 스킵한다."""
    tracker = PositionTracker(str(tmp_path / "positions.json"), str(tmp_path / "trades.json"))
    _open_position(tracker, "005930", 270000.0)  # actual_entry = 270135.0
    _open_position(tracker, "005380", 270000.0)
    data = {
        # (250000 - 270135) / 270135 = 약 -7.45% → STOP. 2026-08-26은 D20(09-22) 이전.
        "005930": _single_bar("005930", 270000.0, 250000.0),
        "005380": _single_bar("005380", 270000.0, 275000.0),  # 약 +1.8% → 유지, MTM.
    }
    paper_trade._execute_positions(tracker, [], data, "2026-08-26")  # noqa: SLF001 — STOP 분기 순서 회귀 잠금이 목적

    stopped = tracker.positions[0]
    held = tracker.positions[1]
    assert stopped["status"] == "CLOSED"
    assert stopped["exit_reason"] == "STOP"
    assert stopped["exit_date"] == "2026-08-26"
    assert held["status"] == "OPEN"  # 손절 미발동 종목은 MTM 경로 유지
    out = capsys.readouterr().out
    assert "[STOP] 005930" in out
    assert "[MTM] 005380" in out
    assert "[EXIT] 005930" not in out
    assert "[MTM] 005930" not in out


def test_main_empty_fetch_tags_data_gap(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Item 4: empty fetch exits 1 with a [DATA_GAP] tag on stdout."""
    monkeypatch.setattr(paper_trade, "fetch_data", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(sys, "argv", ["paper_trade.py"])
    assert paper_trade.main() == 1
    assert "[DATA_GAP]" in capsys.readouterr().out


def _halted_entry_data() -> dict:
    """ENTRY 조건 충족 종목 1곳의 최근 3봉을 0원으로 만든 데이터."""
    data = full_entry_data()
    target = SYMBOLS[0]
    frame = data[target].copy()
    for col in ("open", "high", "low", "close"):
        frame.iloc[-3:, frame.columns.get_loc(col)] = 0
    data[target] = frame
    return data


def test_compute_signals_blocks_zero_price_bars() -> None:
    """0원 봉이 최근 21봉에 있으면 신호 계산을 중단한다(임계값 무변경)."""
    with pytest.raises(DataGapError):
        compute_signals(_halted_entry_data())


def test_main_zero_price_bars_tag_data_gap(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """0원 봉 유입 시 main이 [DATA_GAP] 태그와 함께 exit 1로 종료한다."""
    monkeypatch.setattr(paper_trade, "fetch_data", lambda *_args, **_kwargs: _halted_entry_data())
    monkeypatch.setattr(sys, "argv", ["paper_trade.py"])
    assert paper_trade.main() == 1
    assert "[DATA_GAP]" in capsys.readouterr().out
