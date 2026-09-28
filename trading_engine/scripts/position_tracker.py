"""Position Tracker — S-003 Paper Trading 포지션 수명주기 관리.

PENDING → OPEN → CLOSED / EXPIRED
- 순수 로직 (pykrx 의존 없음) — 거래일 함수는 주입.
- 원자적 쓰기 (.tmp → os.replace)
- 재시작 복구 (CLOSED/trades 불일치 스캔)

S-003 전략 조건은 이 모듈에서 변경하지 않는다. 관찰/기록 계층만 담당.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Optional

import holidays as py_holidays

QUANTITY = 10  # ponytail: 고정 10주. 자본 기반 사이징은 별도 작업.
FEE_RATE = 0.00015  # 0.015%
TAX_RATE = 0.0018  # 0.18% (매도만)
SLIPPAGE_RATE = 0.0005  # 0.05%
HOLD_DAYS = 20  # S-003 Hold 20 Trading Days

# holidays 라이브러리 누락분 수동 보정용. 2026-09-28은 대체공휴일로 오기재되어 제거됨
# (당일 정상 개장 확인 — 09-28 로그 신규 종가로 입증). 향후 임시공휴일 발생 시 추가.
KRX_HOLIDAYS_EXTRA: set[str] = set()
_KOREAN_HOLIDAYS = py_holidays.KR(years=range(2026, 2030))

NextTradingDayFn = Callable[[str], str]


def next_trading_day(date_str: str) -> str:
    d = datetime.strptime(date_str, "%Y-%m-%d").date()
    for _ in range(30):
        d += timedelta(days=1)
        if d.weekday() >= 5 or d.isoformat() in _KOREAN_HOLIDAYS or d.isoformat() in KRX_HOLIDAYS_EXTRA:
            continue
        return d.isoformat()
    raise RuntimeError(f"no next trading day from {date_str}")


def compute_exit_date(entry_date: str, next_trading_day: NextTradingDayFn) -> str:
    """D0 = entry_date, D20 = 20번째 거래일 (KRX 캘린더)."""
    d = entry_date
    for _ in range(HOLD_DAYS):
        d = next_trading_day(d)
    return d


def compute_fill(market_open: float, qty: int = QUANTITY) -> tuple[float, float, float]:
    """Paper Fill: actual_entry_price, buy_fee, buy_slippage_cost."""
    actual = round(market_open * (1 + SLIPPAGE_RATE), 2)
    buy_fee = round(actual * qty * FEE_RATE, 2)
    buy_slippage = round((actual - market_open) * qty, 2)
    return actual, buy_fee, buy_slippage


def compute_pnl(
    actual_entry: float,
    actual_exit: float,
    qty: int,
    buy_fee: float,
    sell_fee: float,
    tax: float,
) -> dict:
    """gross = actual 기준 (양방향 슬리피지 이미 반영). total_cost = fee + tax만."""
    gross = round((actual_exit - actual_entry) * qty, 2)
    total_cost = round(buy_fee + sell_fee + tax, 2)
    return {"gross_pnl": gross, "total_cost": total_cost, "net_pnl": round(gross - total_cost, 2)}


def _position_to_trade(pos: dict) -> dict:
    keys = [
        "signal_date", "symbol", "expected_entry_price", "entry_date",
        "market_open_price", "actual_entry_price", "quantity", "expected_exit_date",
        "exit_date", "exit_price", "gross_pnl", "buy_slippage_cost",
        "sell_slippage_cost", "buy_fee", "sell_fee", "tax", "total_cost", "net_pnl",
    ]
    return {k: pos.get(k) for k in keys}


class PositionTracker:
    """포지션 상태 파일 관리. 상태는 positions.json, 완료 거래는 trades.json."""

    def __init__(self, positions_path: str, trades_path: str) -> None:
        self.positions_path = Path(positions_path)
        self.trades_path = Path(trades_path)
        self.positions: list[dict] = []
        self.trades: list[dict] = []
        self.load()

    # ── 영속성 ──────────────────────────────────────────────

    def load(self) -> None:
        """재시작 복구: 상태 파일 로드 + 불일치 스캔."""
        if self.positions_path.exists():
            self.positions = json.loads(self.positions_path.read_text(encoding="utf-8")).get("positions", [])
        if self.trades_path.exists():
            self.trades = json.loads(self.trades_path.read_text(encoding="utf-8")).get("trades", [])
        self._reconcile()

    def _reconcile(self) -> None:
        """CLOSED인데 trades.json에 없는 레코드 재기록 (청산 직전 크래시 복구)."""
        trade_keys = {(t["symbol"], t["signal_date"]) for t in self.trades}
        for p in self.positions:
            if p["status"] == "CLOSED" and (p["symbol"], p["signal_date"]) not in trade_keys:
                self.trades.append(_position_to_trade(p))

    def save(self) -> None:
        """원자적 쓰기: .tmp 작성 후 os.replace."""
        self._atomic_write(self.positions_path, {"positions": self.positions})
        self._atomic_write(self.trades_path, {"trades": self.trades})

    def _atomic_write(self, path: Path, data: dict) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)

    # ── 중복 방지 ───────────────────────────────────────────

    def has_signal(self, symbol: str, signal_date: str) -> bool:
        """같은 (symbol, signal_date) 신호가 이미 처리됐는지."""
        return any(
            p["symbol"] == symbol and p["signal_date"] == signal_date
            for p in self.positions
        )

    def is_open(self, symbol: str) -> bool:
        """PENDING/OPEN 상태 존재 여부 — 재진입 차단."""
        return any(
            p["symbol"] == symbol and p["status"] in ("PENDING", "OPEN")
            for p in self.positions
        )

    # ── 수명주기 ────────────────────────────────────────────

    def create_entry(self, signal: dict, entry_date: str) -> Optional[dict]:
        """ENTRY 신호 → PENDING 등록. 중복 신호/재진입 시 None."""
        symbol = signal["symbol"]
        signal_date = signal["signal_date"]
        if self.has_signal(symbol, signal_date) or self.is_open(symbol):
            return None
        pos = {
            "signal_date": signal_date,
            "symbol": symbol,
            "expected_entry_price": signal.get("expected_entry_price"),
            "entry_date": entry_date,
            "market_open_price": None,
            "actual_entry_price": None,
            "quantity": QUANTITY,
            "expected_exit_date": signal.get("expected_exit_date"),
            "status": "PENDING",
            "exit_date": None,
            "exit_price": None,
            "gross_pnl": None,
            "buy_slippage_cost": None,
            "sell_slippage_cost": None,
            "buy_fee": None,
            "sell_fee": None,
            "tax": None,
            "total_cost": None,
            "net_pnl": None,
            "current_price": None,
            "unrealized_pnl": None,
        }
        self.positions.append(pos)
        return pos

    def fill_pending(
        self,
        symbol: str,
        market_open: Optional[float],
        trade_date: str,
        next_trading_day: Optional[NextTradingDayFn] = None,
    ) -> Optional[dict]:
        """PENDING → OPEN (paper fill). 시가 0/N/A → EXPIRED. 지연 규칙 적용."""
        pos = next(
            (p for p in self.positions if p["symbol"] == symbol and p["status"] == "PENDING"),
            None,
        )
        if pos is None:
            return None

        # 조기 fill 방지: entry_date 이전에 fill 시도 → 거부
        if trade_date < pos["entry_date"]:
            return None

        # 거래정지/시가 누락 → 즉시 EXPIRED
        if market_open is None or market_open <= 0:
            pos["status"] = "EXPIRED"
            pos["exit_date"] = trade_date
            return pos

        # 지연 fill: entry_date 경과 시 +1 거래일 이내만 허용
        if pos["entry_date"] < trade_date:
            limit = next_trading_day(pos["entry_date"]) if next_trading_day else pos["entry_date"]
            if trade_date > limit:
                pos["status"] = "EXPIRED"
                pos["exit_date"] = trade_date
                return pos
            print(f"  [WARN] delayed fill {symbol}: entry={pos['entry_date']} filled={trade_date}")

        actual, buy_fee, buy_slippage = compute_fill(market_open, pos["quantity"])
        pos["market_open_price"] = market_open
        pos["actual_entry_price"] = actual
        pos["buy_fee"] = buy_fee
        pos["buy_slippage_cost"] = buy_slippage
        pos["status"] = "OPEN"
        pos["current_price"] = market_open
        pos["unrealized_pnl"] = round((market_open - actual) * pos["quantity"], 2)
        if next_trading_day is not None:
            pos["expected_exit_date"] = compute_exit_date(trade_date, next_trading_day)
        return pos

    def mark_to_market(self, symbol: str, price: float) -> Optional[dict]:
        """OPEN 포지션 종가 기준 MTM."""
        pos = next(
            (p for p in self.positions if p["symbol"] == symbol and p["status"] == "OPEN"),
            None,
        )
        if pos is None:
            return None
        pos["current_price"] = price
        pos["unrealized_pnl"] = round((price - pos["actual_entry_price"]) * pos["quantity"], 2)
        return pos

    def close_position(self, symbol: str, market_close: float, trade_date: str) -> Optional[dict]:
        """OPEN → CLOSED: D20 종가 청산 + P&L 계산 + trades.json 기록."""
        pos = next(
            (p for p in self.positions if p["symbol"] == symbol and p["status"] == "OPEN"),
            None,
        )
        if pos is None:
            return None

        actual_exit = round(market_close * (1 - SLIPPAGE_RATE), 2)
        sell_fee = round(actual_exit * pos["quantity"] * FEE_RATE, 2)
        tax = round(actual_exit * pos["quantity"] * TAX_RATE, 2)
        sell_slippage = round((market_close - actual_exit) * pos["quantity"], 2)
        pnl = compute_pnl(
            pos["actual_entry_price"], actual_exit, pos["quantity"],
            pos["buy_fee"], sell_fee, tax,
        )

        pos["status"] = "CLOSED"
        pos["exit_date"] = trade_date
        pos["exit_price"] = actual_exit
        pos["sell_fee"] = sell_fee
        pos["tax"] = tax
        pos["sell_slippage_cost"] = sell_slippage
        pos["gross_pnl"] = pnl["gross_pnl"]
        pos["total_cost"] = pnl["total_cost"]
        pos["net_pnl"] = pnl["net_pnl"]
        pos["current_price"] = market_close
        pos["unrealized_pnl"] = pnl["net_pnl"]
        self.trades.append(_position_to_trade(pos))
        return pos