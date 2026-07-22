"""Baseline 진단 모듈 — TradeDiagnostic + MFE/MAE + 분류.

BASELINE_DIAGNOSTICS.md §5~§12 근거.
전략을 변경하지 않고 관찰만 수행한다.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal


@dataclass
class TradeDiagnostic:
    """단일 거래 진단 데이터 (BASELINE_DIAGNOSTICS §5)."""

    trade_id: str
    symbol: str

    entry_date: date
    exit_date: date

    entry_price: float
    exit_price: float

    quantity: int
    holding_days: int

    entry_reason: str = ""
    exit_reason: str = ""

    entry_rsi: float | None = None
    entry_cci: float | None = None

    gross_return_pct: float = 0.0
    net_return_pct: float = 0.0
    gross_pnl: float = 0.0
    net_pnl: float = 0.0
    total_cost: float = 0.0

    mfe_1d: float | None = None
    mfe_3d: float | None = None
    mfe_5d: float | None = None
    mfe_10d: float | None = None
    mfe_total: float = 0.0

    mae_1d: float | None = None
    mae_3d: float | None = None
    mae_5d: float | None = None
    mae_10d: float | None = None
    mae_total: float = 0.0

    mfe_capture_pct: float | None = None
    loss_type: str = ""

    @property
    def is_winner(self) -> bool:
        return self.net_pnl > 0


def compute_mfe_mae(
    prices: list[float],
    entry_price: float,
    is_long: bool = True,
) -> tuple[float, float, dict[str, float | None], dict[str, float | None]]:
    """MFE/MAE 계산 (BASELINE_DIAGNOSTICS §6).

    Returns: (mfe_total_pct, mae_total_pct, {1d/3d/5d/10d: mfe}, {1d/3d/5d/10d: mae})
    """
    if not prices or entry_price == 0:
        return 0.0, 0.0, {}, {}

    windows = {"1d": 1, "3d": 3, "5d": 5, "10d": 10}
    mfe_windows: dict[str, float | None] = {}
    mae_windows: dict[str, float | None] = {}

    for label, n in windows.items():
        if n <= len(prices):
            subset = prices[:n]
            best = max(subset)
            worst = min(subset)
            mfe_windows[label] = (best - entry_price) / entry_price * 100
            mae_windows[label] = (worst - entry_price) / entry_price * 100
        else:
            mfe_windows[label] = None
            mae_windows[label] = None

    best_price = max(prices)
    worst_price = min(prices)
    mfe_total = (best_price - entry_price) / entry_price * 100
    mae_total = (worst_price - entry_price) / entry_price * 100

    return mfe_total, mae_total, mfe_windows, mae_windows


def classify_loss(trade: TradeDiagnostic) -> str:
    """손실 유형 분류 (BASELINE_DIAGNOSTICS §12).

    Type 1: Immediate Failure (MFE very low, immediate loss)
    Type 2: Delayed Recovery (early loss → recovery → final loss/small win)
    Type 3: Winner → Reversal (high MFE → loss)
    Type 4: Winner Captured (high MFE, positive net)
    Type 5: Other
    """
    if trade.is_winner:
        if trade.mfe_total > 5.0:
            return "WINNER_CAPTURED"
        return "WINNER_SMALL"

    if trade.mfe_total <= 1.0 and trade.mae_total <= -3.0:
        return "IMMEDIATE_FAILURE"

    if trade.mfe_total >= 5.0:
        return "WINNER_REVERSAL"

    if trade.mae_total <= -5.0:
        return "DELAYED_RECOVERY"

    return "OTHER"
