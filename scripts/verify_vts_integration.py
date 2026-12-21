"""KIS 모의투자(VTS) 통합 검증 스크립트 (Stage 1 조회 전용 / Stage 2 1주 왕복).

주의 (ADR-038 / P0-A):
- KIS_ACCOUNT_TYPE == "paper" 가 아닌 경우 즉시 중단(fail-closed).
- 모든 REST 호출은 전용 KisCallGate(data/state/kis_vts_exec_gate.json)를 경유한다.
- 토큰·API 키·계좌번호 앞자리는 절대 출력하지 않는다.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
import tempfile
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Protocol

import dotenv

_ROOT = Path(__file__).resolve().parent.parent
_TE_SRC = _ROOT / "trading_engine" / "src"
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
if str(_TE_SRC) not in sys.path:
    sys.path.insert(0, str(_TE_SRC))

from trading_engine.common import Side  # noqa: E402
from trading_engine.execution.execution_models import OrderIntent  # noqa: E402
from trading_engine.execution.live_bridge import (  # noqa: E402
    LiveExecutionBridge,
    LiveOrderStatus,
)

from src.broker.base import Balance, Order, OrderResult, OrderSide, OrderStatusKind, Position  # noqa: E402
from src.broker.kis.factory import create_kis_broker  # noqa: E402
from src.broker.krx_tick import round_krx_tick  # noqa: E402
from src.collector.kis_gate import KisCallGate  # noqa: E402
from src.executor.kill_switch import KillSwitch  # noqa: E402
from src.executor.order_store import OrderStore, StoredOrderState  # noqa: E402
from src.executor.reconciler import Reconciler  # noqa: E402

logger = logging.getLogger("verify_vts")

_DEFAULT_GATE_PATH = _ROOT / "data" / "state" / "kis_vts_exec_gate.json"
_DEFAULT_TOKEN_CACHE = _ROOT / "data" / "state" / "kis_vts_token.json"
_DEFAULT_SYMBOL = "005930"
_DEFAULT_SAFE_PRICE = 50_000


class VtsBrokerProtocol(Protocol):
    """VTS 검증 스크립트에서 사용하는 브로커 최소 인터페이스."""

    @property
    def is_paper(self) -> bool: ...

    async def get_balance(self) -> Balance: ...

    async def get_positions(self) -> list[Position]: ...

    async def get_orderable_cash(self, code: str, price: int) -> int: ...

    async def get_today_orders(self) -> list[Order]: ...

    async def place_buy_order(
        self, code: str, qty: int, price: int | None = None
    ) -> OrderResult: ...

    async def place_sell_order(
        self, code: str, qty: int, price: int | None = None
    ) -> OrderResult: ...

    async def cancel_order(self, order_id: str) -> bool: ...

    async def get_order_status(self, order_id: str) -> OrderStatusKind: ...

    async def close(self) -> None: ...


def _ensure_paper_env() -> None:
    dotenv.load_dotenv(_ROOT / ".env")
    account_type = os.getenv("KIS_ACCOUNT_TYPE", "").strip().lower()
    if account_type != "paper":
        raise RuntimeError(
            f"VTS integration test blocked: KIS_ACCOUNT_TYPE must be 'paper' (got {account_type!r})"
        )


def _krx_tick_adapter(price: int, side: Side) -> int:
    broker_side = OrderSide.BUY if side == Side.BUY else OrderSide.SELL
    return round_krx_tick(price, broker_side)


async def run_stage1_read_only(
    broker: VtsBrokerProtocol,
    *,
    symbol: str,
    probe_price: int,
    store_path: Path,
) -> dict[str, object]:
    """Stage 1: 조회 전용 통합 검증 (주문 0건)."""
    if not broker.is_paper:
        raise RuntimeError("VTS integration test blocked: broker.is_paper is False")

    balance = await broker.get_balance()
    positions = await broker.get_positions()
    orderable_cash = await broker.get_orderable_cash(symbol, probe_price)
    today_orders = await broker.get_today_orders()

    store = OrderStore(store_path)
    recon = Reconciler(broker, store)
    report = await recon.reconcile(orderable_cash_krw=orderable_cash)
    ks_active, ks_reason = KillSwitch(flag_path=store_path.with_suffix(".halt")).is_active()

    return {
        "stage": "read-only",
        "is_paper": broker.is_paper,
        "total_krw": balance.total_krw,
        "available_krw": balance.available_krw,
        "total_value_krw": balance.total_value_krw,
        "orderable_cash_krw": orderable_cash,
        "position_count": len(positions),
        "today_order_count": len(today_orders),
        "open_order_count": report.open_order_count,
        "reconcile_allow_new_buy": report.allow_new_buy,
        "reconcile_issue_count": len(report.issues),
        "kill_switch_active": ks_active,
        "kill_switch_reason": ks_reason,
    }


async def run_stage2_round_trip(
    broker: VtsBrokerProtocol,
    *,
    symbol: str,
    limit_price: int,
    store_path: Path,
) -> dict[str, object]:
    """Stage 2: 1주 저가 지정가 매수 → 상태 확인 → 즉시 취소 왕복 검증."""
    if not broker.is_paper:
        raise RuntimeError("VTS integration test blocked: broker.is_paper is False")

    rounded_price = round_krx_tick(limit_price, OrderSide.BUY)
    store = OrderStore(store_path)
    bridge = LiveExecutionBridge(
        broker,
        slippage_cap_pct=Decimal("0"),
        tick_rounder=_krx_tick_adapter,
    )

    intent_id = f"vts-{datetime.now(UTC).date().strftime('%Y%m%d')}-probe"
    intent = OrderIntent(
        order_id=intent_id,
        symbol=symbol,
        side=Side.BUY,
        quantity=Decimal("1"),
        created_at=datetime.now(UTC),
    )
    outcome = await bridge.submit_intent(intent, Decimal(rounded_price))
    summary: dict[str, object] = {
        "stage": "round-trip",
        "symbol": symbol,
        "submitted_qty": outcome.submitted_qty,
        "limit_price": outcome.limit_price,
        "submit_status": outcome.status.value,
        "has_broker_order_id": bool(outcome.broker_order_id),
        "submit_message": outcome.message,
    }
    if outcome.status == LiveOrderStatus.REJECTED or not outcome.broker_order_id:
        return summary

    store.create_order(
        order_id=outcome.broker_order_id,
        code=symbol,
        side=OrderSide.BUY,
        quantity=1,
        price=outcome.limit_price,
    )
    store.transition_order(outcome.broker_order_id, StoredOrderState.SUBMITTED)

    synced_status, _fill = await bridge.sync_order_fill(
        intent_order_id=intent_id,
        broker_order_id=outcome.broker_order_id,
        side=Side.BUY,
        fallback_price=Decimal(rounded_price),
    )
    summary["synced_status_before_cancel"] = synced_status.value

    canceled = await broker.cancel_order(outcome.broker_order_id)
    summary["cancel_ok"] = canceled

    if canceled:
        store.transition_order(outcome.broker_order_id, StoredOrderState.CANCELLED)

    final_status = await broker.get_order_status(outcome.broker_order_id)
    summary["final_status"] = final_status.value
    summary["local_open_order_count"] = len(store.list_open_orders())
    return summary


async def _main_async(args: argparse.Namespace) -> int:
    _ensure_paper_env()
    if args.stage == "round-trip" and not args.confirm_round_trip:
        logger.error("round-trip stage requires --confirm-round-trip flag")
        return 2

    gate = KisCallGate(
        state_path=Path(args.gate_path),
        min_interval=0.35,
        jitter=0.05,
        daily_cap=20_000,
    )
    token_cache = Path(args.token_cache)
    broker = create_kis_broker(
        require_confirm=True,
        gate=gate,
        token_cache_path=token_cache,
    )
    try:
        with tempfile.TemporaryDirectory(prefix="ars_vts_") as tmpdir:
            store_path = Path(tmpdir) / "vts_orders.sqlite"
            stage1 = await run_stage1_read_only(
                broker,
                symbol=args.symbol,
                probe_price=args.price,
                store_path=store_path,
            )
            logger.info("STAGE1=%s", stage1)

            if args.stage == "round-trip":
                stage2 = await run_stage2_round_trip(
                    broker,
                    symbol=args.symbol,
                    limit_price=args.price,
                    store_path=store_path,
                )
                logger.info("STAGE2=%s", stage2)
    finally:
        await broker.close()
    return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="KIS VTS paper integration verifier")
    parser.add_argument(
        "--stage",
        choices=("read-only", "round-trip"),
        default="read-only",
        help="Execution stage (default: read-only)",
    )
    parser.add_argument(
        "--confirm-round-trip",
        action="store_true",
        help="Required explicit confirmation for 1-share order round-trip",
    )
    parser.add_argument("--symbol", default=_DEFAULT_SYMBOL, help="KRX stock code")
    parser.add_argument(
        "--price",
        type=int,
        default=_DEFAULT_SAFE_PRICE,
        help="Safe low limit price for probe/round-trip",
    )
    parser.add_argument("--gate-path", default=str(_DEFAULT_GATE_PATH))
    parser.add_argument("--token-cache", default=str(_DEFAULT_TOKEN_CACHE))
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    # P0-A: httpx URL INFO 로그에 CANO(계좌번호) 쿼리스트링이 노출되지 않도록 WARNING 이상만 기록한다.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    args = parse_args(argv)
    return asyncio.run(_main_async(args))


if __name__ == "__main__":
    sys.exit(main())
