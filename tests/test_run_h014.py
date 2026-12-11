"""H-014 러너(`scripts/run_h014.py`) 단위·E2E 테스트 (합성 데이터, 원장 무접촉)."""

from __future__ import annotations

import json
import math
from datetime import date
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

import scripts.run_h014 as run_h014_mod
from scripts.run_h014 import (
    ADTV_MIN,
    CAPITAL,
    H014Config,
    H014Cost,
    _fixed_horizon_diag,
    _forward_spread,
    _g0_cuts,
    _gates,
    _group_signals,
    _placebo_sharpe,
    _price_signal,
    _scan_events,
    _SignalEvent,
    _size_position,
    _strategy_fingerprint,
    _Trace,
    _verify_g0,
    main,
    run_h014,
)
from src.backtest.summary import BacktestSummary
from src.research.g0_checks import prefix_invariance_ok

WARMUP_BARS = 220
EVAL_BARS = 70
START = "2016-05-16"
WARMUP_END = "2016-05-13"
BASE_PRICE = 10_000.0
VOLUME = 1_000_000.0
STOCK_VOL = 0.035
BENCH_VOL = 0.002
STOCK_SEED = 11
BENCH_SEED = 29
PIT_DATES = ("2016-04-01", "2016-06-15", "2016-08-01")
CODES = ("000010", "000020")
POS_CAP = 0.15
PARTICIPATION_CAP = 0.01
SYNTHETIC_PIT_OP = 1_000_000_000.0
SYNTHETIC_DEBT = 100.0
DOW_WEDNESDAY = 2
DOW_FRIDAY = 4
EXPECTED_ALL_EVENTS = 3
SHARPE_TWO = 2
EXPECTED_CODES_COUNT = 2


def _prices(idx: pd.DatetimeIndex, seed: int, vol: float, base: float) -> pd.DataFrame:
    """기하 랜덤워크 OHLCV 합성 프레임을 만든다."""
    rng = np.random.default_rng(seed)
    returns = rng.normal(0.0, vol, len(idx))
    close = base * np.exp(np.cumsum(returns))
    open_px = np.concatenate([[base], close[:-1]])
    return pd.DataFrame(
        {
            "open": open_px,
            "high": np.maximum(open_px, close) * 1.01,
            "low": np.minimum(open_px, close) * 0.99,
            "close": close,
            "volume": np.full(len(idx), VOLUME),
        },
        index=idx,
    )


def _write_env(
    root: Path,
    *,
    start: str = START,
    warmup_end: str = WARMUP_END,
    warmup_bars: int = WARMUP_BARS,
    eval_bars: int = EVAL_BARS,
) -> dict[str, Path | str]:
    """2종목 + 벤치 + PIT 합성 환경을 생성한다."""
    warmup_idx = pd.bdate_range(end=warmup_end, periods=warmup_bars)
    eval_idx = pd.bdate_range(start, periods=eval_bars)
    idx = warmup_idx.append(eval_idx)
    stocks = root / "stocks"
    stocks.mkdir(parents=True, exist_ok=True)
    for offset, code in enumerate(CODES):
        _prices(idx, STOCK_SEED + offset, STOCK_VOL, BASE_PRICE).to_pickle(stocks / f"{code}.pkl")
    bench = _prices(idx, BENCH_SEED, BENCH_VOL, BASE_PRICE * 3.0)
    bench_path = root / "102110.pkl"
    bench.to_pickle(bench_path)
    pit_dates = tuple({*PIT_DATES, *(str(d.date()) for d in eval_idx[::20])})
    pit_rows = [
        {
            "code": code,
            "available_date": available,
            "operating_income": SYNTHETIC_PIT_OP,
            "debt_ratio": SYNTHETIC_DEBT,
        }
        for code in CODES
        for available in sorted(pit_dates)
    ]
    pit_path = root / "pit.json"
    pit_path.write_text(json.dumps(pit_rows, ensure_ascii=False), encoding="utf-8")
    return {
        "stocks": stocks,
        "bench": bench_path,
        "pit": pit_path,
        "out": root / "h014_report.md",
        "json": root / "h014_report.json",
        "ledger": root / "ledger.jsonl",
        "end": eval_idx[-1].date().isoformat(),
    }


def _pit_by_code(pit_path: Path | str) -> dict[str, list[dict[str, object]]]:
    """PIT JSON을 종목별로 묶는다."""
    rows = json.loads(Path(pit_path).read_text(encoding="utf-8"))
    by_code: dict[str, list[dict[str, object]]] = {}
    for row in rows:
        by_code.setdefault(str(row["code"]), []).append(row)
    for recs in by_code.values():
        recs.sort(key=lambda r: str(r["available_date"]))
    return by_code


def _reject_constant(value: str) -> object:
    """엄격 JSON 검증용 parse_constant 콜백."""
    raise ValueError(f"non-finite constant: {value}")


def test_oos_guard_blocks_without_flag(tmp_path: Path) -> None:
    """OOS 구간은 --allow-oos 및 --stage2 없이 즉시 차단된다."""
    with pytest.raises(SystemExit, match="OOS"):
        main(
            [
                "--stocks-dir",
                str(tmp_path),
                "--pit-file",
                str(tmp_path / "pit.json"),
                "--bench-file",
                str(tmp_path / "102110.pkl"),
                "--end",
                "2024-01-02",
                "--out",
                str(tmp_path / "report.md"),
                "--json-out",
                str(tmp_path / "report.json"),
                "--ledger",
                str(tmp_path / "ledger.jsonl"),
            ]
        )


def test_stage2_guards_require_stage2_and_prior_stage1_pass(tmp_path: Path) -> None:
    """--allow-oos 단독 또는 Stage 1 통과 이력 없는 --stage2 실행은 차단된다."""
    paths = _write_env(tmp_path, start="2023-10-02", warmup_end="2023-09-29", eval_bars=120)
    with pytest.raises(SystemExit, match="stage2"):
        main(
            [
                "--stocks-dir",
                str(paths["stocks"]),
                "--pit-file",
                str(paths["pit"]),
                "--bench-file",
                str(paths["bench"]),
                "--start",
                "2023-10-02",
                "--end",
                str(paths["end"]),
                "--out",
                str(paths["out"]),
                "--json-out",
                str(paths["json"]),
                "--ledger",
                str(paths["ledger"]),
                "--allow-oos",
            ]
        )
    with pytest.raises(SystemExit, match="Stage 1"):
        main(
            [
                "--stocks-dir",
                str(paths["stocks"]),
                "--pit-file",
                str(paths["pit"]),
                "--bench-file",
                str(paths["bench"]),
                "--start",
                "2023-10-02",
                "--end",
                str(paths["end"]),
                "--out",
                str(paths["out"]),
                "--json-out",
                str(paths["json"]),
                "--ledger",
                str(paths["ledger"]),
                "--allow-oos",
                "--stage2",
            ]
        )


def test_stage2_records_oos_holdout_and_mode(tmp_path: Path) -> None:
    """선행 Stage 1 통과 원장이 있으면 --stage2가 oos_holdout 및 holdout_summary를 기록한다."""
    paths = _write_env(tmp_path, start="2023-10-02", warmup_end="2023-09-29", eval_bars=120)
    ledger_path = Path(paths["ledger"])
    ledger_path.write_text(
        json.dumps(
            {
                "hypothesis_id": "H-014",
                "stage1_passed": True,
                "strategy_fingerprint": _strategy_fingerprint(H014Config()),
            }
        )
        + "\n",
        encoding="utf-8",
    )
    main(
        [
            "--stocks-dir",
            str(paths["stocks"]),
            "--pit-file",
            str(paths["pit"]),
            "--bench-file",
            str(paths["bench"]),
            "--start",
            "2023-10-02",
            "--end",
            str(paths["end"]),
            "--out",
            str(paths["out"]),
            "--json-out",
            str(paths["json"]),
            "--ledger",
            str(ledger_path),
            "--allow-oos",
            "--stage2",
        ]
    )
    lines = ledger_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == SHARPE_TWO
    rec = json.loads(lines[-1])
    assert rec["mode"] == "oos_holdout"
    assert rec["holdout_summary"] is not None
    assert "oos_not_evaluated" not in rec["not_tested"]
    assert "long_history_missing" in rec["not_tested"]
    assert "## Stage 2 홀드아웃 (OOS 단독)" in Path(paths["out"]).read_text(encoding="utf-8")


def test_prefix_invariance_with_short_week() -> None:
    """수요일·금요일·단축 주 절단점에서도 가격 신호가 비트 일치한다."""
    base_idx = pd.bdate_range(end="2016-06-30", periods=320)
    short_week_days = [
        d for d in base_idx if pd.Timestamp("2016-03-10") <= d <= pd.Timestamp("2016-03-11")
    ]
    idx = base_idx.difference(pd.DatetimeIndex(short_week_days))
    frame = _prices(idx, STOCK_SEED, STOCK_VOL, BASE_PRICE)
    short_end = pd.Timestamp("2016-03-09")
    cut_short = int(idx.get_loc(short_end)) + 1
    cut_wed = next(
        i + 1 for i in range(len(idx) // 2, len(idx) - 1) if idx[i].day_of_week == DOW_WEDNESDAY
    )
    cut_fri = next(
        i + 1 for i in range(len(idx) // 2, len(idx) - 1) if idx[i].day_of_week == DOW_FRIDAY
    )
    ok, reason = prefix_invariance_ok(_price_signal, frame, sorted({cut_short, cut_wed, cut_fri}))
    assert ok, reason


def test_g0_cuts_include_exact_wed_and_fri_bars() -> None:
    """_g0_cuts의 수·금 절단점은 iloc[:cut] 마지막 봉이 실제로 수요일·금요일이다."""
    idx = pd.bdate_range("2016-01-04", periods=150)
    cuts = _g0_cuts(idx)
    last_dows = {idx[cut - 1].day_of_week for cut in cuts}
    assert DOW_WEDNESDAY in last_dows
    assert DOW_FRIDAY in last_dows


def test_g0_prefix_failure_aborts_before_scan(tmp_path: Path) -> None:
    """prefix_invariance_ok 실패 시 _scan_events를 호출하지 않고 즉시 중단한다."""
    paths = _write_env(tmp_path)
    with (
        patch.object(
            run_h014_mod,
            "_g0_checks",
            return_value=({"prefix_invariance_ok": (False, "forced_fail")}, []),
        ),
        patch.object(
            run_h014_mod,
            "_scan_events",
            side_effect=AssertionError("_scan_events must not run after G0 failure"),
        ),
        pytest.raises(SystemExit, match="G0 failed"),
    ):
        main(
            [
                "--stocks-dir",
                str(paths["stocks"]),
                "--pit-file",
                str(paths["pit"]),
                "--bench-file",
                str(paths["bench"]),
                "--start",
                START,
                "--end",
                str(paths["end"]),
                "--out",
                str(paths["out"]),
                "--json-out",
                str(paths["json"]),
                "--ledger",
                str(paths["ledger"]),
            ]
        )


def test_group_signals_applies_threshold() -> None:
    """주간 레짐 임계값이 후보 목록을 정확히 거른다."""
    day = pd.Timestamp("2020-01-02")
    events = [
        _SignalEvent(day, "000010", 1.0, 1.0, 1.0, -10.0),
        _SignalEvent(day, "000020", 1.0, 1.0, 1.0, 5.0),
        _SignalEvent(day, "000030", 1.0, 1.0, 1.0, 25.0),
    ]
    assert {row[0] for row in _group_signals(events, 0.0)[day]} == {"000020", "000030"}
    assert len(_group_signals(events, -20.0)[day]) == EXPECTED_ALL_EVENTS
    assert {row[0] for row in _group_signals(events, 20.0)[day]} == {"000030"}


def test_size_position_caps() -> None:
    """1% 리스크·15% 종목 상한·1% 참여율 상한이 적용된다."""
    qty = _size_position(
        equity_now=float(CAPITAL),
        close_d=BASE_PRICE,
        atr=300.0,
        adtv=10_000_000_000.0,
        open_px=BASE_PRICE,
        cfg=H014Config(),
    )
    ref = BASE_PRICE * 1.03
    assert qty > 0
    assert qty <= int(POS_CAP * CAPITAL // ref)
    assert qty <= int(PARTICIPATION_CAP * 10_000_000_000.0 // BASE_PRICE)


def test_same_day_multi_entry_equity_includes_prior_fill(tmp_path: Path) -> None:
    """동일 일자 2종목 진입 시 두 번째 종목의 equity_now가 첫 번째 포지션 가치를 포함한다."""
    paths = _write_env(tmp_path)
    idx = pd.bdate_range(end=WARMUP_END, periods=WARMUP_BARS).append(
        pd.bdate_range(START, periods=EVAL_BARS)
    )
    days = [day for day in idx if pd.Timestamp(START) <= day]
    sig_day = days[5]
    signals = {
        sig_day: [
            ("000010", 50_000_000_000.0, 300.0, BASE_PRICE),
            ("000020", 40_000_000_000.0, 300.0, BASE_PRICE),
        ]
    }
    observed_equities: list[float] = []
    orig_size = run_h014_mod._size_position  # noqa: SLF001

    def spy_size(  # noqa: PLR0913, PLR0917
        equity_now: float,
        close_d: float,
        atr: float,
        adtv: float,
        open_px: float,
        cfg: H014Config,
    ) -> int:
        observed_equities.append(equity_now)
        return orig_size(equity_now, close_d, atr, adtv, open_px, cfg)

    with patch.object(run_h014_mod, "_size_position", side_effect=spy_size):
        run_h014(
            str(paths["stocks"]),
            days[:10],
            signals,
            H014Cost(),
            H014Config(),
            str(paths["end"]),
        )
    assert len(observed_equities) == SHARPE_TWO
    assert observed_equities[0] == float(CAPITAL)
    # 첫 진입 비용 차감분(~0.215% of <=15%)만 줄어야 하며 원금이 누락되면 안 된다
    assert observed_equities[1] > float(CAPITAL) * 0.99


def test_time_stop_age_is_signal_day_based(tmp_path: Path) -> None:
    """R2: 첫 청산 판정(진입 다음 날) 보유일수는 신호일 기준 0이다 (체결일 기준 1 아님)."""
    paths = _write_env(tmp_path)
    idx = pd.bdate_range(end=WARMUP_END, periods=WARMUP_BARS).append(
        pd.bdate_range(START, periods=EVAL_BARS)
    )
    days = [day for day in idx if pd.Timestamp(START) <= day]
    signals = {days[5]: [("000010", 50_000_000_000.0, 300.0, BASE_PRICE)]}
    ages: list[int] = []
    orig = run_h014_mod._exit_due  # noqa: SLF001

    def spy(  # noqa: PLR0913, PLR0917
        close: float,
        ma20: float,
        atr: float,
        slot: object,
        age_days: int,
        cfg: H014Config,
    ) -> object:
        ages.append(age_days)
        return orig(close, ma20, atr, slot, age_days, cfg)

    with patch.object(run_h014_mod, "_exit_due", side_effect=spy):
        run_h014(
            str(paths["stocks"]),
            days[:12],
            signals,
            H014Cost(),
            H014Config(),
            str(paths["end"]),
        )
    assert ages[0] == 0


def test_pit_coverage_guard_blocks_stale_pit(tmp_path: Path) -> None:
    """R1: PIT 마지막 공시가 --end보다 신선도 한도 이상 앞서면 즉시 중단한다."""
    paths = _write_env(tmp_path)
    pit_path = Path(paths["pit"])
    rows = json.loads(pit_path.read_text(encoding="utf-8"))
    for row in rows:
        row["available_date"] = "2010-01-04"
    pit_path.write_text(json.dumps(rows), encoding="utf-8")
    with pytest.raises(SystemExit, match="PIT coverage"):
        main(
            [
                "--stocks-dir",
                str(paths["stocks"]),
                "--pit-file",
                str(pit_path),
                "--bench-file",
                str(paths["bench"]),
                "--start",
                START,
                "--end",
                str(paths["end"]),
                "--out",
                str(paths["out"]),
                "--json-out",
                str(paths["json"]),
                "--ledger",
                str(paths["ledger"]),
            ]
        )


def test_stage2_blocked_on_fingerprint_mismatch(tmp_path: Path) -> None:
    """R5: Stage 1 행과 strategy_fingerprint가 다르면 Stage 2를 차단한다."""
    paths = _write_env(tmp_path, start="2023-10-02", warmup_end="2023-09-29", eval_bars=120)
    ledger_path = Path(paths["ledger"])
    ledger_path.write_text(
        json.dumps({"hypothesis_id": "H-014", "stage1_passed": True, "strategy_fingerprint": "bad"})
        + "\n",
        encoding="utf-8",
    )
    with pytest.raises(SystemExit, match="fingerprint"):
        main(
            [
                "--stocks-dir",
                str(paths["stocks"]),
                "--pit-file",
                str(paths["pit"]),
                "--bench-file",
                str(paths["bench"]),
                "--start",
                "2023-10-02",
                "--end",
                str(paths["end"]),
                "--out",
                str(paths["out"]),
                "--json-out",
                str(paths["json"]),
                "--ledger",
                str(ledger_path),
                "--allow-oos",
                "--stage2",
            ]
        )


def test_cash_shortage_skips_without_partial_fill(tmp_path: Path) -> None:
    """현금 초과 시 부분 진입 없이 skipped['cash']로 전량 스킵된다."""
    paths = _write_env(tmp_path)
    idx = pd.bdate_range(end=WARMUP_END, periods=WARMUP_BARS).append(
        pd.bdate_range(START, periods=EVAL_BARS)
    )
    days = [day for day in idx if pd.Timestamp(START) <= day]
    signals = {days[5]: [("000010", 50_000_000_000.0, 300.0, BASE_PRICE)]}
    with patch.object(run_h014_mod, "_size_position", return_value=10_000):
        output, entries, diags, _trace = run_h014(
            str(paths["stocks"]),
            days[:10],
            signals,
            H014Cost(),
            H014Config(),
            str(paths["end"]),
        )
    assert diags["cash"] == 1
    assert not entries
    assert output.summary.total_trades == 0


def test_cost_tracker_catches_double_or_missing_cost() -> None:
    """비용 호출 합계가 완결·보유 슬롯 수와 불일치하면 cost_double_count_ok가 실패한다."""
    bad_trace = _Trace(
        cash=[float(CAPITAL)],
        invested=[0.0],
        exit_positions={},
        entry_positions={},
        cost_counts=[(1, 1)],
        open_buy_calls=0,
        open_sell_calls=0,
        total_buy_calls=2,
        total_sell_calls=1,
    )
    g0 = _verify_g0(bad_trace)
    assert g0["cost_double_count_ok"][0] is False
    assert "cost_call_mismatch" in g0["cost_double_count_ok"][1]


def test_scan_events_are_causal_and_liquid(tmp_path: Path) -> None:
    """스캔 이벤트는 ADTV 하한·양수 ATR·CCI 상향돌파 조건을 만족한다."""
    paths = _write_env(tmp_path)
    idx = pd.bdate_range(end=WARMUP_END, periods=WARMUP_BARS).append(
        pd.bdate_range(START, periods=EVAL_BARS)
    )
    days = [day for day in idx if pd.Timestamp(START) <= day]
    events, corrupt, readable = _scan_events(
        list(CODES), str(paths["stocks"]), days, _pit_by_code(paths["pit"]), str(paths["end"])
    )
    assert readable == EXPECTED_CODES_COUNT
    assert not corrupt
    assert events
    for event in events:
        assert event.adtv20 >= ADTV_MIN
        assert event.atr14 > 0.0
        assert event.close > 0.0
        assert math.isfinite(event.weekly_cci)


def test_scan_events_28_week_stock_matches_week_count(tmp_path: Path) -> None:
    """28주 히스토리 종목(mapped 일수 < 15일이나 주봉 >= 15주)도 제외되지 않고 스캔된다."""
    idx = pd.bdate_range("2020-01-06", periods=140, freq="B")
    frame = _prices(idx, STOCK_SEED, 0.005, BASE_PRICE)
    # 처음 27주는 상승해 주간 CCI(14) > 0, 마지막 주 직전 하락 후 마지막 날 반등(-100 돌파) 유도
    close = np.linspace(10_000.0, 14_000.0, len(idx))
    close[-5:-1] = [13_200.0, 12_600.0, 12_000.0, 11_400.0]
    close[-1] = 13_600.0
    frame["close"] = close
    frame["open"] = np.concatenate([[10_000.0], close[:-1]])
    frame["high"] = np.maximum(frame["open"], frame["close"]) * 1.01
    frame["low"] = np.minimum(frame["open"], frame["close"]) * 0.99
    stocks = tmp_path / "stocks"
    stocks.mkdir()
    frame.to_pickle(stocks / "000010.pkl")
    pit = {
        "000010": [
            {
                "code": "000010",
                "available_date": str(idx[-10].date()),
                "operating_income": SYNTHETIC_PIT_OP,
                "debt_ratio": SYNTHETIC_DEBT,
            }
        ]
    }
    events, _corrupt, readable = _scan_events(
        ["000010"], str(stocks), list(idx[-10:]), pit, str(idx[-1].date())
    )
    assert readable == 1
    assert any(ev.day == idx[-1] for ev in events)


def test_corrupt_pickle_skipped_with_diagnostics(tmp_path: Path) -> None:
    """손상된 피클 1개가 있어도 정상 종목 스캔을 완료하고 diagnostics에 기록한다."""
    paths = _write_env(tmp_path)
    (Path(paths["stocks"]) / "000030.pkl").write_bytes(b"not-a-valid-pickle")
    main(
        [
            "--stocks-dir",
            str(paths["stocks"]),
            "--pit-file",
            str(paths["pit"]),
            "--bench-file",
            str(paths["bench"]),
            "--start",
            START,
            "--end",
            str(paths["end"]),
            "--out",
            str(paths["out"]),
            "--json-out",
            str(paths["json"]),
            "--ledger",
            str(paths["ledger"]),
        ]
    )
    payload = json.loads(Path(paths["json"]).read_text(encoding="utf-8"))
    assert payload["diagnostics"]["corrupt_files"] == 1
    assert payload["data_manifest"]["corrupt_files"][0]["code"] == "000030"


def test_run_h014_state_integrity_and_costs(tmp_path: Path) -> None:
    """실행 엔진이 음수 현금·비용 이중계상·재진입 간격 위반을 만들지 않는다."""
    paths = _write_env(tmp_path)
    idx = pd.bdate_range(end=WARMUP_END, periods=WARMUP_BARS).append(
        pd.bdate_range(START, periods=EVAL_BARS)
    )
    days = [day for day in idx if pd.Timestamp(START) <= day]
    events, _corrupt, _readable = _scan_events(
        list(CODES),
        str(paths["stocks"]),
        days,
        _pit_by_code(paths["pit"]),
        str(paths["end"]),
    )
    signals = _group_signals(events, 0.0)
    output, entries, _diags, trace = run_h014(
        str(paths["stocks"]), days, signals, H014Cost(), H014Config(), str(paths["end"])
    )
    g0 = _verify_g0(trace)
    assert g0["state_integrity_ok"][0], g0["state_integrity_ok"][1]
    assert g0["cost_double_count_ok"][0], g0["cost_double_count_ok"][1]
    assert g0["reentry_gap_ok"][0], g0["reentry_gap_ok"][1]
    assert len(trace.cash) == len(days)
    assert output.summary.total_trades == len(trace.cost_counts)
    assert entries or output.summary.total_trades == 0


def test_fixed_horizon_diag_structure(tmp_path: Path) -> None:
    """고정호라이즌 진단이 t+h 수익률 평균·중앙값·표본 수를 돌려준다."""
    paths = _write_env(tmp_path)
    idx = pd.bdate_range(end=WARMUP_END, periods=WARMUP_BARS).append(
        pd.bdate_range(START, periods=EVAL_BARS)
    )
    day = idx[WARMUP_BARS]
    diag = _fixed_horizon_diag(
        [(str(day.date()), CODES[0])], str(paths["stocks"]), str(paths["end"])
    )
    assert set(diag) == {1, 3, 5, 10, 20}
    assert diag[1]["n"] >= 1
    assert math.isfinite(float(diag[1]["mean"]))


def test_g1_execution_aligned_and_g5_unrounded_sharpe(tmp_path: Path) -> None:
    """G1은 D->D+1 갭을 제외하고 D+1 시가 기준이며 G5는 미반올림 Sharpe로 비교한다."""
    idx = pd.bdate_range("2020-01-02", periods=20, freq="B")
    # D=idx[2] 종가 10000 -> D+1=idx[3] 시가 12000 (갭 +20%), 이후 idx[8] 종가 12000 (실현 0%)
    stock = pd.DataFrame(
        {
            "open": [10_000.0] * 3 + [12_000.0] * 17,
            "high": [10_000.0] * 3 + [12_000.0] * 17,
            "low": [10_000.0] * 3 + [12_000.0] * 17,
            "close": [10_000.0] * 3 + [12_000.0] * 17,
            "volume": [1_000_000.0] * 20,
        },
        index=idx,
    )
    bench = pd.DataFrame(
        {
            "open": [30_000.0] * 20,
            "high": [30_000.0] * 20,
            "low": [30_000.0] * 20,
            "close": [30_000.0] * 20,
            "volume": [1_000_000.0] * 20,
        },
        index=idx,
    )
    stocks = tmp_path / "stocks"
    stocks.mkdir()
    stock.to_pickle(stocks / "000010.pkl")
    run_h014_mod._indicators.cache_clear()  # noqa: SLF001
    spread, n_sig = _forward_spread(
        [(str(idx[2].date()), "000010")],
        str(stocks),
        str(idx[-1].date()),
        bench,
        list(idx),
        horizon=5,
    )
    assert n_sig == 1
    assert spread == pytest.approx(0.0)

    summary = BacktestSummary(
        net_return_pct=10.0,
        cagr_pct=5.0,
        max_drawdown_pct=-5.0,
        sharpe_ratio=0.50,
        hit_ratio_pct=50.0,
        total_trades=40,
        total_profit_krw=100,
        total_fees_krw=10,
        avg_hold_days=5.0,
    )
    gates, _failures = _gates(
        summary,
        raw_sharpe=0.504,
        spread=0.01,
        stressed_ret=5.0,
        jitter_rets=[5.0],
        jitter_sharpes=[0.3],
        placebo_max=0.501,
        attribution={"alpha_annualized": 0.05, "alpha_t_stat": 2.5},
        wfo_ratio=0.6,
    )
    assert gates["g5_placebo"] is True


def test_main_end_to_end_one_ledger_row_and_manifest(tmp_path: Path) -> None:
    """Stage 1 CLI가 G0·data_manifest·전체 지문·동적 리포트 제목과 원장 1행을 남긴다."""
    paths = _write_env(tmp_path)
    main(
        [
            "--stocks-dir",
            str(paths["stocks"]),
            "--pit-file",
            str(paths["pit"]),
            "--bench-file",
            str(paths["bench"]),
            "--start",
            START,
            "--end",
            str(paths["end"]),
            "--out",
            str(paths["out"]),
            "--json-out",
            str(paths["json"]),
            "--ledger",
            str(paths["ledger"]),
        ]
    )
    lines = Path(paths["ledger"]).read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    record = json.loads(lines[0])
    assert record["hypothesis_id"] == "H-014"
    assert record["mode"] == "is_only"
    assert record["not_tested"] == ["oos_not_evaluated"]
    assert record["holdout_summary"] is None
    assert record["n_trials"] == 1
    assert record["stage2_passed"] is False
    assert record["data_manifest"]["stocks_dir"]["file_count"] == EXPECTED_CODES_COUNT
    assert len(record["data_manifest"]["pit_file"]["sha256"]) == 64  # noqa: PLR2004
    assert len(record["data_manifest"]["bench_file"]["sha256"]) == 64  # noqa: PLR2004
    assert len(record["strategy_fingerprint"]) == 64  # noqa: PLR2004
    assert "cci_entry" in record["config"]
    assert "signal_days" in record["signal_diagnostics"]
    assert "stale" in record["diagnostics"]
    for key in (
        "prefix_invariance_ok",
        "state_integrity_ok",
        "cost_double_count_ok",
        "reentry_gap_ok",
    ):
        assert record["g0"][key]["passed"] is True, record["g0"][key]
    payload_text = Path(paths["json"]).read_text(encoding="utf-8")
    payload = json.loads(payload_text, parse_constant=_reject_constant)
    assert payload["hypothesis_id"] == "H-014"
    assert payload["ledger_rows"] == 1
    report_text = Path(paths["out"]).read_text(encoding="utf-8")
    assert f"({START} ~ {paths['end']})" in report_text

    # 동결 상수(CCI_ENTRY) 변경 시 strategy_fingerprint가 변함을 검증
    with patch.object(run_h014_mod, "CCI_ENTRY", -95.0):
        out2 = tmp_path / "r2.md"
        json2 = tmp_path / "r2.json"
        main(
            [
                "--stocks-dir",
                str(paths["stocks"]),
                "--pit-file",
                str(paths["pit"]),
                "--bench-file",
                str(paths["bench"]),
                "--start",
                START,
                "--end",
                str(paths["end"]),
                "--out",
                str(out2),
                "--json-out",
                str(json2),
                "--ledger",
                str(paths["ledger"]),
            ]
        )
    rec2 = json.loads(Path(paths["ledger"]).read_text(encoding="utf-8").splitlines()[-1])
    assert rec2["strategy_fingerprint"] != record["strategy_fingerprint"]
    assert rec2["config_fingerprint"] != record["config_fingerprint"]


def test_placebo_reuses_engine_deterministically(tmp_path: Path) -> None:
    """동일 시드는 동일 플라시보 샤프를 재현한다."""
    paths = _write_env(tmp_path)
    idx = pd.bdate_range(end=WARMUP_END, periods=WARMUP_BARS).append(
        pd.bdate_range(START, periods=EVAL_BARS)
    )
    days = [day for day in idx if pd.Timestamp(START) <= day]
    events, _corrupt, _readable = _scan_events(
        list(CODES),
        str(paths["stocks"]),
        days,
        _pit_by_code(paths["pit"]),
        str(paths["end"]),
    )
    signals = _group_signals(events, 0.0)
    pool = [(str(day.date()), row[0]) for day, rows in sorted(signals.items()) for row in rows]
    first = _placebo_sharpe(
        str(paths["stocks"]), days, pool, H014Cost(), H014Config(), 7, str(paths["end"])
    )
    second = _placebo_sharpe(
        str(paths["stocks"]), days, pool, H014Cost(), H014Config(), 7, str(paths["end"])
    )
    assert first == second


def test_pit_manifest_mismatch_raises(tmp_path: Path) -> None:
    """형제 PIT manifest의 sha256이 불일치하면 즉시 중단한다."""
    paths = _write_env(tmp_path)
    pit_path = Path(paths["pit"])
    pit_path.with_suffix(".manifest.json").write_text(
        json.dumps({"sha256": "0" * 64}), encoding="utf-8"
    )
    with pytest.raises(SystemExit, match="PIT manifest sha256 mismatch"):
        main(
            [
                "--stocks-dir",
                str(paths["stocks"]),
                "--pit-file",
                str(paths["pit"]),
                "--bench-file",
                str(paths["bench"]),
                "--start",
                START,
                "--end",
                str(paths["end"]),
                "--out",
                str(paths["out"]),
                "--json-out",
                str(paths["json"]),
                "--ledger",
                str(paths["ledger"]),
            ]
        )


def test_safe_load_frame_rejects_non_dataframe(tmp_path: Path) -> None:
    """DataFrame이 아니거나 OHLCV 컬럼이 누락된 피클은 스킵 사유를 기록한다."""
    bad = tmp_path / "bad.pkl"
    pd.Series([1, 2, 3]).to_pickle(bad)
    frame, err = run_h014_mod._safe_load_frame(bad, date(2023, 12, 31))  # noqa: SLF001
    assert frame is None
    assert err is not None and "not_dataframe" in err
