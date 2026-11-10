"""TEST-PT-001~017 — Paper Position Tracking Layer 테스트.

S-003 전략 조건 변경 없음 확인 포함 (compute_signals 금지 — tracker만 검증).
"""

from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from position_tracker import (
    FEE_RATE,
    SLIPPAGE_RATE,
    STOP_LOSS_PCT,
    TAX_RATE,
    PositionTracker,
    compute_exit_date,
    compute_fill,
    compute_pnl,
    hit_stop_loss,
    next_trading_day,
)


# ── Mock KRX 캘린더 (주말 + 공휴일 제외) ─────────────────────

def make_calendar(holidays: set[str] | None = None):
    """다음 거래일 반환 mock. 2026-08 기준."""
    holidays = holidays or set()

    def ntd(d: str) -> str:
        dt = date.fromisoformat(d)
        while True:
            dt += timedelta(days=1)
            if dt.weekday() >= 5:
                continue
            if dt.isoformat() in holidays:
                continue
            return dt.isoformat()

    return ntd


NEXT_DAY = make_calendar()


def make_signal(symbol="005930", signal_date="2026-08-24", expected_price=270000.0, exit_date="2026-09-22"):
    return {
        "strategy_id": "S-003",
        "strategy_version": "1.0",
        "symbol": symbol,
        "signal_date": signal_date,
        "signal_close": expected_price,
        "signal": "ENTRY",
        "expected_entry_price": expected_price,
        "execution_date": "2026-08-25",
        "expected_exit_date": exit_date,
    }


def make_tracker(tmp_path: Path) -> PositionTracker:
    return PositionTracker(str(tmp_path / "positions.json"), str(tmp_path / "trades.json"))


# ── TEST-PT-001 ENTRY 생성 ───────────────────────────────────

class TestPT001EntryCreation:
    def test_pending_created(self, tmp_path):
        t = make_tracker(tmp_path)
        pos = t.create_entry(make_signal(), "2026-08-25")
        assert pos is not None
        assert pos["status"] == "PENDING"
        assert pos["symbol"] == "005930"
        assert pos["signal_date"] == "2026-08-25".replace("2026-08-25", "2026-08-24")
        assert pos["entry_date"] == "2026-08-25"
        assert pos["expected_exit_date"] == "2026-09-22"
        assert pos["actual_entry_price"] is None


# ── TEST-PT-002 Expected/Actual 가격 분리 ────────────────────

class TestPT002PriceSeparation:
    def test_three_prices_distinct(self, tmp_path):
        t = make_tracker(tmp_path)
        t.create_entry(make_signal(expected_price=270000.0), "2026-08-25")
        t.fill_pending("005930", 271000.0, "2026-08-25")
        pos = t.positions[0]
        assert pos["expected_entry_price"] == 270000.0
        assert pos["market_open_price"] == 271000.0
        assert pos["actual_entry_price"] == round(271000.0 * (1 + SLIPPAGE_RATE), 2)
        # expected ≠ actual 필수
        assert pos["expected_entry_price"] != pos["actual_entry_price"]


# ── TEST-PT-003 Slippage 계산 ────────────────────────────────

class TestPT003Slippage:
    def test_buy_slippage(self):
        actual, _, slip = compute_fill(270000.0, 10)
        assert actual == 270135.0
        assert slip == 1350.0  # (270135 - 270000) × 10주

    def test_sell_slippage_via_close(self, tmp_path):
        t = make_tracker(tmp_path)
        t.create_entry(make_signal(), "2026-08-25")
        t.fill_pending("005930", 270000.0, "2026-08-25")
        t.close_position("005930", 280000.0, "2026-09-22")
        pos = t.positions[0]
        assert pos["exit_price"] == round(280000.0 * (1 - SLIPPAGE_RATE), 2)
        assert pos["sell_slippage_cost"] == round((280000.0 - pos["exit_price"]) * 10, 2)


# ── TEST-PT-004 Fee 계산 ─────────────────────────────────────
# FEE_RATE는 RT-12에서 KRX 합산율 0.000176923으로 변경 (ADR-032 §(c)).
# 아래 기대값은 상수를 그대로 참조하므로 신율로 자동 검증된다.

class TestPT004Fee:
    def test_buy_fee(self):
        _, fee, _ = compute_fill(270000.0, 10)
        assert fee == round(270135.0 * 10 * FEE_RATE, 2)

    def test_sell_fee(self, tmp_path):
        t = make_tracker(tmp_path)
        t.create_entry(make_signal(), "2026-08-25")
        t.fill_pending("005930", 270000.0, "2026-08-25")
        t.close_position("005930", 280000.0, "2026-09-22")
        pos = t.positions[0]
        assert pos["sell_fee"] == round(pos["exit_price"] * 10 * FEE_RATE, 2)


# ── TEST-PT-005 20 Trading Day 계산 ──────────────────────────

class TestPT005TradingDays:
    def test_d20_weekends_only(self):
        # 2026-08-25(화) D0 → 20번째 거래일 = 09-22(화)
        assert compute_exit_date("2026-08-25", NEXT_DAY) == "2026-09-22"

    def test_d20_not_weekend(self):
        exit_d = compute_exit_date("2026-08-25", NEXT_DAY)
        assert date.fromisoformat(exit_d).weekday() < 5


# ── TEST-PT-006 MTM ──────────────────────────────────────────

class TestPT006MarkToMarket:
    def test_unrealized_pnl(self, tmp_path):
        t = make_tracker(tmp_path)
        t.create_entry(make_signal(), "2026-08-25")
        t.fill_pending("005930", 270000.0, "2026-08-25")
        t.mark_to_market("005930", 275000.0)
        pos = t.positions[0]
        assert pos["current_price"] == 275000.0
        assert pos["unrealized_pnl"] == round((275000.0 - pos["actual_entry_price"]) * 10, 2)


# ── TEST-PT-007 EXIT ─────────────────────────────────────────

class TestPT007Exit:
    def test_closed_and_trade_recorded(self, tmp_path):
        t = make_tracker(tmp_path)
        t.create_entry(make_signal(), "2026-08-25")
        t.fill_pending("005930", 270000.0, "2026-08-25")
        t.close_position("005930", 280000.0, "2026-09-22")
        pos = t.positions[0]
        assert pos["status"] == "CLOSED"
        assert pos["exit_date"] == "2026-09-22"
        assert len(t.trades) == 1
        assert t.trades[0]["symbol"] == "005930"


# ── TEST-PT-008 Tax 계산 ─────────────────────────────────────

class TestPT008Tax:
    def test_tax_on_sell(self, tmp_path):
        t = make_tracker(tmp_path)
        t.create_entry(make_signal(), "2026-08-25")
        t.fill_pending("005930", 270000.0, "2026-08-25")
        t.close_position("005930", 280000.0, "2026-09-22")
        pos = t.positions[0]
        assert pos["tax"] == round(pos["exit_price"] * 10 * TAX_RATE, 2)


# ── TEST-PT-009 Net P&L (슬리피지 이중 차감 없음) ────────────

class TestPT009NetPnl:
    def test_pnl_formula(self):
        # gross는 actual 기준 (슬리피지 포함), total_cost = fee+tax만
        pnl = compute_pnl(270135.0, 279860.0, 10, 40.52, 41.98, 503.75)
        gross = round((279860.0 - 270135.0) * 10, 2)
        total = round(40.52 + 41.98 + 503.75, 2)
        assert pnl["gross_pnl"] == gross
        assert pnl["total_cost"] == total
        assert pnl["net_pnl"] == round(gross - total, 2)

    def test_no_double_slippage(self, tmp_path):
        """슬리피지가 total_cost에 포함되지 않아야 함."""
        t = make_tracker(tmp_path)
        t.create_entry(make_signal(), "2026-08-25")
        t.fill_pending("005930", 270000.0, "2026-08-25")
        t.close_position("005930", 280000.0, "2026-09-22")
        pos = t.positions[0]
        expected_total = round(pos["buy_fee"] + pos["sell_fee"] + pos["tax"], 2)
        assert pos["total_cost"] == expected_total
        # buy_slippage_cost는 정보용 필드로만 존재
        assert pos["buy_slippage_cost"] > 0
        assert pos["total_cost"] != pos["buy_fee"] + pos["sell_fee"] + pos["tax"] + pos["buy_slippage_cost"]


# ── TEST-PT-010 2종목 동시 ENTRY ─────────────────────────────

class TestPT010MultiSymbol:
    def test_two_symbols_independent(self, tmp_path):
        t = make_tracker(tmp_path)
        t.create_entry(make_signal("005930"), "2026-08-25")
        t.create_entry(make_signal("005380"), "2026-08-25")
        assert len(t.positions) == 2
        t.fill_pending("005930", 270000.0, "2026-08-25")
        t.fill_pending("005380", 400000.0, "2026-08-25")
        assert t.positions[0]["status"] == "OPEN"
        assert t.positions[1]["status"] == "OPEN"
        t.close_position("005930", 280000.0, "2026-09-22")
        assert t.positions[0]["status"] == "CLOSED"
        assert t.positions[1]["status"] == "OPEN"  # 독립


# ── TEST-PT-011 재시작 복구 ──────────────────────────────────

class TestPT011RestartRecovery:
    def test_load_restores_state(self, tmp_path):
        t = make_tracker(tmp_path)
        t.create_entry(make_signal(), "2026-08-25")
        t.fill_pending("005930", 270000.0, "2026-08-25")
        t.save()
        t2 = PositionTracker(str(tmp_path / "positions.json"), str(tmp_path / "trades.json"))
        assert len(t2.positions) == 1
        assert t2.positions[0]["status"] == "OPEN"

    def test_closed_without_trade_reconciled(self, tmp_path):
        """CLOSED인데 trades.json에 없는 레코드 → 재기록 (크래시 복구)."""
        t = make_tracker(tmp_path)
        t.create_entry(make_signal(), "2026-08-25")
        t.fill_pending("005930", 270000.0, "2026-08-25")
        t.close_position("005930", 280000.0, "2026-09-22")
        t.save()  # trades.json 실제 생성
        # trades.json만 삭제해 CLOSED/trades 불일치 재현
        (tmp_path / "trades.json").unlink()
        t2 = PositionTracker(str(tmp_path / "positions.json"), str(tmp_path / "trades.json"))
        assert len(t2.trades) == 1
        assert t2.trades[0]["symbol"] == "005930"


# ── TEST-PT-012 중복 ENTRY 방지 (idempotency) ───────────────

class TestPT012DuplicateEntry:
    def test_same_signal_twice(self, tmp_path):
        t = make_tracker(tmp_path)
        sig = make_signal()
        assert t.create_entry(sig, "2026-08-25") is not None
        assert t.create_entry(sig, "2026-08-25") is None  # (symbol, signal_date) 중복
        assert len(t.positions) == 1


# ── TEST-PT-013 OPEN 종목 재진입 방지 ────────────────────────

class TestPT013ReentryBlocked:
    def test_new_signal_while_open(self, tmp_path):
        t = make_tracker(tmp_path)
        t.create_entry(make_signal(), "2026-08-25")
        t.fill_pending("005930", 270000.0, "2026-08-25")
        # 다음날 새 신호 (signal_date 다름) → is_open이 차단
        sig2 = make_signal(signal_date="2026-08-25", exit_date="2026-09-23")
        assert t.create_entry(sig2, "2026-08-26") is None
        assert len(t.positions) == 1


# ── TEST-PT-014 휴장일 처리 ──────────────────────────────────

class TestPT014Holidays:
    def test_holiday_skipped(self):
        cal = make_calendar({"2026-09-08"})  # 09-08(화) 임시 휴장
        exit_d = compute_exit_date("2026-08-25", cal)
        assert exit_d == "2026-09-23"  # 09-22 대신 하루 밀림
        assert "2026-09-08" not in cal("2026-09-07")

    def test_real_calendar_chuseok(self):
        # 09-23(수) → 09-24·25 추석 휴장 건너뜀. 09-28은 정상 개장 (대체공휴일 아님)
        assert next_trading_day("2026-09-23") == "2026-09-28"
        assert next_trading_day("2026-09-28") == "2026-09-29"

    def test_real_calendar_hangul_day(self):
        # 10-08(목) → 10-09 한글날 건너뜀
        assert next_trading_day("2026-10-08") == "2026-10-12"

    def test_real_calendar_weekend(self):
        assert next_trading_day("2026-08-28") == "2026-08-31"

    def test_exit_d20_with_real_calendar(self):
        # 08-25(화) 진입 → 20 거래일 = 09-22 (추석 이전, 휴장일 없음)
        assert compute_exit_date("2026-08-25", next_trading_day) == "2026-09-22"
        # 09-15(화) 진입 → 20 거래일 = 10-19 (09-28 정상 개장 반영)
        assert compute_exit_date("2026-09-15", next_trading_day) == "2026-10-19"


# ── TEST-PT-015 PENDING 지연 fill ────────────────────────────

class TestPT015DelayedFill:
    def test_one_day_late_filled(self, tmp_path):
        t = make_tracker(tmp_path)
        t.create_entry(make_signal(), "2026-08-25")
        # 하루 늦게 (08-26) fill — 허용 (entry_date + 1 거래일 이내)
        pos = t.fill_pending("005930", 271000.0, "2026-08-26", NEXT_DAY)
        assert pos["status"] == "OPEN"

    def test_exit_date_shifted_on_delayed_fill(self, tmp_path):
        t = make_tracker(tmp_path)
        t.create_entry(make_signal(), "2026-08-25")
        pos = t.fill_pending("005930", 271000.0, "2026-08-26", NEXT_DAY)
        # D0 = 실제 fill일(08-26) → D20 = 09-23 (09-22 아님)
        assert pos["expected_exit_date"] == "2026-09-23"


# ── TEST-PT-016 PENDING EXPIRED ──────────────────────────────

class TestPT016Expired:
    def test_two_days_late_expired(self, tmp_path):
        t = make_tracker(tmp_path)
        t.create_entry(make_signal(), "2026-08-25")
        # 이틀 늦게 (08-27) fill → EXPIRED
        pos = t.fill_pending("005930", 271000.0, "2026-08-27", NEXT_DAY)
        assert pos["status"] == "EXPIRED"

    def test_zero_open_expired(self, tmp_path):
        t = make_tracker(tmp_path)
        t.create_entry(make_signal(), "2026-08-25")
        pos = t.fill_pending("005930", 0.0, "2026-08-25", NEXT_DAY)
        assert pos["status"] == "EXPIRED"


# ── TEST-PT-017 --execute 모드 (전체 수명주기) ───────────────

class TestPT017ExecuteCycle:
    def test_full_lifecycle(self, tmp_path):
        """PENDING → fill → MTM → exit → P&L → trades 기록."""
        t = make_tracker(tmp_path)
        t.create_entry(make_signal(), "2026-08-25")
        t.fill_pending("005930", 270000.0, "2026-08-25", NEXT_DAY)
        t.mark_to_market("005930", 275000.0)
        t.close_position("005930", 280000.0, "2026-09-22")
        t.save()

        # 저장 후 재로드 검증
        t2 = PositionTracker(str(tmp_path / "positions.json"), str(tmp_path / "trades.json"))
        pos = t2.positions[0]
        assert pos["status"] == "CLOSED"
        assert pos["gross_pnl"] == round((pos["exit_price"] - pos["actual_entry_price"]) * 10, 2)
        assert pos["net_pnl"] == round(pos["gross_pnl"] - pos["total_cost"], 2)
        assert len(t2.trades) == 1
        assert t2.trades[0]["net_pnl"] == pos["net_pnl"]


# ── TEST-PT-018 조기 fill 방지 ──────────────────────────────

class TestPT018EarlyFillBlocked:
    def test_fill_before_entry_date_rejected(self, tmp_path):
        """entry_date(08-25) 전날(08-24) fill 시도 → 거부, PENDING 유지."""
        t = make_tracker(tmp_path)
        t.create_entry(make_signal(), "2026-08-25")
        pos = t.fill_pending("005930", 270000.0, "2026-08-24", NEXT_DAY)
        assert pos is None
        assert t.positions[0]["status"] == "PENDING"
        assert t.positions[0]["actual_entry_price"] is None


# ── TEST-PT-019 RT-12 KRX 비용율 (ADR-032 §(c)) ──────────────

class TestPT019KrxFeeRate:
    """FEE_RATE는 KRX Taker 합산율 0.0140527% + 0.0036396% = 0.000176923.

    ADR-032 §(c), 2026-10-23 검증 확정값. Paper fill은 정규장 시가 체결이므로
    KRX율이 적용된다 (Task 12). SLIPPAGE_RATE·TAX_RATE는 변경 없음.
    """

    def test_fee_rate_value(self) -> None:
        assert FEE_RATE == 0.000176923

    def test_buy_fee_krx_rate(self) -> None:
        actual, fee, _ = compute_fill(270000.0, 10)
        assert actual == 270135.0  # 슬리피지만 반영 (fee 변경과 무관)
        assert fee == 477.93  # round(270135.0 * 10 * 0.000176923, 2). 구율(0.00015)이면 405.20.

    def test_sell_fee_krx_rate(self, tmp_path: Path) -> None:
        t = make_tracker(tmp_path)
        t.create_entry(make_signal(), "2026-08-25")
        t.fill_pending("005930", 270000.0, "2026-08-25")
        t.close_position("005930", 280000.0, "2026-09-22")
        pos = t.positions[0]
        assert pos["sell_fee"] == round(pos["exit_price"] * 10 * 0.000176923, 2)


# ── TEST-PT-020 RT-12 7% 손절 경계 ───────────────────────────

class TestPT020StopLossBoundary:
    """hit_stop_loss는 종가 기준 순수 함수. -7.00%에서 발동, -6.99%에서 유지."""

    def test_stop_constant(self) -> None:
        # 사용자 승인값 (2026-11-10). 종가 기준, 익일 시가 집행 가정.
        assert STOP_LOSS_PCT == 0.07

    def test_exact_minus_7pct_triggers(self) -> None:
        assert hit_stop_loss(100000.0, 93000.0) is True  # 정확히 -7.00%

    def test_minus_699pct_holds(self) -> None:
        assert hit_stop_loss(100000.0, 93010.0) is False  # -6.99%

    def test_above_entry_holds(self) -> None:
        assert hit_stop_loss(100000.0, 100000.0) is False
        assert hit_stop_loss(100000.0, 110000.0) is False

    def test_deeper_loss_triggers(self) -> None:
        assert hit_stop_loss(100000.0, 90000.0) is True  # -10%

    def test_zero_entry_price_no_decision(self) -> None:
        # 손상 입력(0/무효 진입가)에는 발동하지 않음 — D20이 백스톱.
        assert hit_stop_loss(0.0, 250000.0) is False
        assert hit_stop_loss(0, 0) is False


# ── TEST-PT-021 RT-12 청산 사유 기록 ─────────────────────────

class TestPT021ExitReason:
    """close_position 기본 사유는 D20, 손절 분기는 STOP. trades.json에 한 컬럼 추가."""

    def test_default_reason_d20(self, tmp_path: Path) -> None:
        t = make_tracker(tmp_path)
        t.create_entry(make_signal(), "2026-08-25")
        t.fill_pending("005930", 270000.0, "2026-08-25")
        t.close_position("005930", 280000.0, "2026-09-22")
        assert t.positions[0]["exit_reason"] == "D20"
        assert t.trades[0]["exit_reason"] == "D20"

    def test_stop_reason(self, tmp_path: Path) -> None:
        t = make_tracker(tmp_path)
        t.create_entry(make_signal(), "2026-08-25")
        t.fill_pending("005930", 270000.0, "2026-08-25")
        t.close_position("005930", 240000.0, "2026-09-01", reason="STOP")
        assert t.positions[0]["exit_reason"] == "STOP"
        assert t.trades[0]["exit_reason"] == "STOP"
