"""TEST-AM-001~013 — 애프터마켓 관측 계층 테스트.

전략·공식 원장과 분리된 관측 모듈만 검증한다.
주문 TR 부재, 실패 격리, 수수료 계산, 유동성 상한을 고정한다.
"""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from aftermarket_snapshot import (
    FEE_SCHEDULE,
    SYMBOLS,
    atomic_write_json,
    build_shadow,
    build_snapshot,
    compute_shadow,
    is_trading_day,
    load_env_file,
    load_recorded_closes,
    main,
    merge_stability,
    trading_days,
)

SYMBOL = "000660"
TARGET = date(2026, 10, 20)
TARGET_STR = "2026-10-20"

KRX_CLOSE = 1_223_000
NXT_CLOSE = 1_190_000
UN_CLOSE = 1_190_000
KRX_VOLUME = 3_464_412
NXT_VOLUME = 1_735_976
UN_VOLUME = KRX_VOLUME + NXT_VOLUME

SCENARIO_NAMES = {"regular_close", "after_hours_close", "nxt_after", "unified_after"}


def bar(close: int, volume: int, day: str = TARGET_STR) -> dict[str, Any]:
    return {
        "stck_bsop_date": day,
        "stck_clpr": str(close),
        "acml_vol": str(volume),
    }


class FakeSource:
    """시세 조회 대체 구현. 지정한 시장만 실패시킬 수 있다."""

    def __init__(self, fail: set[str] | None = None) -> None:
        self.fail = fail or set()
        self.bars = {
            "J": bar(KRX_CLOSE, KRX_VOLUME),
            "NX": bar(NXT_CLOSE, NXT_VOLUME),
            "UN": bar(UN_CLOSE, UN_VOLUME),
        }

    def daily_bar(self, _symbol: str, market: str, _start: str, _end: str) -> dict[str, Any]:
        if market in self.fail:
            raise RuntimeError(f"injected failure: {market}")
        return self.bars[market]


def record_for_shadow(nxt_volume: int = NXT_VOLUME) -> dict[str, Any]:
    source = FakeSource()
    source.bars["NX"] = bar(NXT_CLOSE, nxt_volume)
    source.bars["UN"] = bar(UN_CLOSE, nxt_volume + KRX_VOLUME)
    return build_snapshot(source, TARGET, [SYMBOL])


def write_trades(tmp_path: Path, record: dict[str, Any], quantity: int) -> Path:
    path = tmp_path / "trades.json"
    atomic_write_json(
        path,
        {
            "trades": [
                {
                    "symbol": SYMBOL,
                    "quantity": quantity,
                    "actual_entry_price": 1_000_000.0,
                    "exit_date": record["date"],
                }
            ]
        },
    )
    return path


# ── 스냅샷 ─────────────────────────────────────────────────


def test_snapshot_records_venues() -> None:
    record = build_snapshot(FakeSource(), TARGET, [SYMBOL])
    snap = record["symbols"][SYMBOL]

    assert snap["prices"] == {
        "krx_close": KRX_CLOSE,
        "nxt_close": NXT_CLOSE,
        "unified_close": UN_CLOSE,
    }
    assert snap["volumes"]["unified_close"] == UN_VOLUME
    assert snap["eligibility"]["nxt_after"] is True
    assert snap["eligibility"]["krx_after"] is True
    assert snap["volume_consistent"] is True
    assert record["errors"] == []


def test_volume_inconsistency_flagged() -> None:
    source = FakeSource()
    source.bars["UN"] = bar(UN_CLOSE, UN_VOLUME + 1)

    record = build_snapshot(source, TARGET, [SYMBOL])

    assert record["symbols"][SYMBOL]["volume_consistent"] is False


def test_regular_close_match() -> None:
    record = build_snapshot(FakeSource(), TARGET, [SYMBOL], signals={SYMBOL: float(KRX_CLOSE)})
    assert record["symbols"][SYMBOL]["regular_close_match"] is True

    mismatched = build_snapshot(FakeSource(), TARGET, [SYMBOL], signals={SYMBOL: 1.0})
    assert mismatched["symbols"][SYMBOL]["regular_close_match"] is False


def test_symbol_failure_is_isolated() -> None:
    record = build_snapshot(FakeSource(fail={"NX"}), TARGET, [SYMBOL])
    snap = record["symbols"][SYMBOL]

    assert [error["market"] for error in record["errors"]] == ["NX"]
    assert snap["eligibility"]["nxt_after"] is False
    assert "nxt_close" not in snap["prices"]
    assert snap["volume_consistent"] is None


def test_total_failure_does_not_raise() -> None:
    record = build_snapshot(FakeSource(fail={"J", "NX", "UN"}), TARGET, [SYMBOL])

    assert record["symbols"] == {}
    assert len(record["errors"]) == 3


# ── 수수료·가상 손익 ────────────────────────────────────────


def test_compute_shadow_krx_fee_math() -> None:
    result = compute_shadow(1_000_000.0, 1_100_000.0, 10, float(FEE_SCHEDULE["krx_rate"]))

    assert result["buy_amount"] == 10_000_000.0
    assert result["sell_amount"] == 11_000_000.0
    assert result["buy_fee"] == 1_769.23
    assert result["sell_fee"] == 1_946.15
    assert result["tax"] == 19_800.0
    assert result["total_cost"] == 23_515.38
    assert result["gross_pnl"] == 1_000_000.0
    assert result["net_pnl"] == 976_484.62


def test_compute_shadow_nxt_fee_is_lower() -> None:
    krx = compute_shadow(1_000_000.0, 1_100_000.0, 10, float(FEE_SCHEDULE["krx_rate"]))
    nxt = compute_shadow(1_000_000.0, 1_100_000.0, 10, float(FEE_SCHEDULE["nxt_rate"]))

    assert nxt["sell_fee"] == 1_785.96
    assert nxt["buy_fee"] == krx["buy_fee"]
    assert nxt["total_cost"] < krx["total_cost"]
    assert nxt["net_pnl"] > krx["net_pnl"]


def test_shadow_scenarios_and_blocks(tmp_path: Path) -> None:
    record = record_for_shadow()
    trades_path = write_trades(tmp_path, record, quantity=10)

    results = build_shadow(record, trades_path)
    by_name = {item["scenario"]: item for item in results}

    assert set(by_name) == SCENARIO_NAMES
    assert by_name["regular_close"]["executable"] is True
    assert by_name["nxt_after"]["executable"] is True
    assert by_name["nxt_after"]["venue"] == "NXT"
    assert by_name["after_hours_close"]["executable"] is False
    assert by_name["after_hours_close"]["reason"] == "counterparty_unknown"
    assert by_name["regular_close"]["not_for_performance"] is True


def test_shadow_liquidity_cap(tmp_path: Path) -> None:
    record = record_for_shadow()
    quantity = int(NXT_VOLUME * 0.01) + 1
    trades_path = write_trades(tmp_path, record, quantity=quantity)

    results = build_shadow(record, trades_path)
    nxt = next(item for item in results if item["scenario"] == "nxt_after")

    assert nxt["executable"] is False
    assert nxt["reason"] == "liquidity_cap_exceeded"
    assert "net_pnl" not in nxt


def test_shadow_skips_not_eligible_venue(tmp_path: Path) -> None:
    record = record_for_shadow(nxt_volume=0)
    trades_path = write_trades(tmp_path, record, quantity=10)

    results = build_shadow(record, trades_path)
    nxt = next(item for item in results if item["scenario"] == "nxt_after")

    assert nxt["executable"] is False
    assert nxt["reason"] == "not_eligible"


# ── 안전 경계 ──────────────────────────────────────────────


def test_module_has_no_order_tr() -> None:
    path = Path(__file__).resolve().parents[1] / "scripts" / "aftermarket_snapshot.py"
    source = path.read_text(encoding="utf-8")
    forbidden = (
        "TTTC0802U",
        "TTTC0801U",
        "VTTC0802U",
        "VTTC0801U",
        "order-cash",
        "/trading/order",
    )

    for token in forbidden:
        assert token not in source


def test_main_exits_zero_when_disabled(tmp_path: Path) -> None:
    (tmp_path / "DISABLED").write_text("", encoding="utf-8")

    assert main(["--out-dir", str(tmp_path), "--force"]) == 0
    assert not list(tmp_path.glob("*.json"))


# ── 유틸 ───────────────────────────────────────────────────


def test_trading_days_skip_weekend() -> None:
    days = trading_days(date(2026, 10, 17), date(2026, 10, 21))

    assert [day.isoformat() for day in days] == ["2026-10-19", "2026-10-20", "2026-10-21"]


def test_excluded_holiday_is_trading_day() -> None:
    assert is_trading_day(date(2026, 9, 28)) is True
    assert is_trading_day(date(2026, 9, 25)) is False


def stability_record(collected_at: str, price: int) -> dict[str, Any]:
    return {
        "date": TARGET_STR,
        "collected_at": collected_at,
        "symbols": {"A": {"prices": {"x": price}}},
    }


def test_merge_stability_detects_change(tmp_path: Path) -> None:
    path = tmp_path / "stability.json"
    atomic_write_json(path, stability_record("2026-10-20T20:05:00", 1))

    same = merge_stability(path, stability_record("2026-10-20T21:00:00", 1))
    assert same["stable"] is True

    changed = merge_stability(path, stability_record("2026-10-20T21:00:00", 2))
    assert changed["stable"] is False
    assert changed["previous_prices"] == {"A": {"x": 1}}


def test_load_env_file(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text("# comment\nKIS_APP_KEY=abc\nQUOTED=\"value\"\nEMPTY=\n", encoding="utf-8")

    parsed = load_env_file(env)

    assert parsed["KIS_APP_KEY"] == "abc"
    assert parsed["QUOTED"] == "value"
    assert parsed["EMPTY"] == ""


def test_load_recorded_closes(tmp_path: Path) -> None:
    path = tmp_path / "signals.json"
    atomic_write_json(
        path,
        [
            {
                "date": TARGET_STR,
                "signals": [
                    {"symbol": SYMBOL, "signal_date": TARGET_STR, "signal_close": KRX_CLOSE},
                    {"symbol": "005930", "signal_date": "2026-10-19", "signal_close": 1},
                ],
            }
        ],
    )

    closes = load_recorded_closes(path, TARGET)

    assert closes == {SYMBOL: float(KRX_CLOSE)}


def test_main_exits_zero_without_env(tmp_path: Path) -> None:
    missing = tmp_path / "missing.env"

    assert main(["--out-dir", str(tmp_path), "--force", "--env-file", str(missing)]) == 0


def test_symbol_universe_is_five() -> None:
    assert len(SYMBOLS) == 5


@pytest.mark.parametrize("symbol", SYMBOLS)
def test_symbol_is_six_digits(symbol: str) -> None:
    assert len(symbol) == 6
    assert symbol.isdigit()
