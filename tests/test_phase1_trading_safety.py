"""Phase 1 자동 트레이딩 안전화 단위 테스트 (호가단위, KIS 동기화/게이트, 영속/실패 가드)."""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from src.broker.base import Balance, Order, OrderResult, OrderSide, OrderStatusKind, Position
from src.broker.kis.broker import KISBroker, _parse_daily_order
from src.broker.kis.client import KISApiError, KISClient
from src.broker.kis.factory import create_kis_broker
from src.broker.krx_tick import krx_tick_size, round_krx_tick
from src.collector.kis_gate import KisCallGate
from src.executor.circuit_breaker import AccountState, BrokerHealth, CircuitBreaker, HaltingReason
from src.executor.idempotency import IdempotencyGuard
from src.executor.scheduler import ExecutionScheduler, Signal
from src.portfolio.manager import PortfolioManager

_EXPECTED_ORDERABLE_CASH = 4_500_000


@pytest.mark.parametrize(
    ("price", "is_etf", "expected"),
    [
        (1_500, False, 1),
        (2_000, False, 5),
        (5_000, False, 10),
        (20_000, False, 50),
        (50_000, False, 100),
        (200_000, False, 500),
        (500_000, False, 1_000),
        (1_500, True, 1),
        (35_120, True, 5),
    ],
)
def test_krx_tick_2023_unified_brackets(price: int, is_etf: bool, expected: int) -> None:
    assert krx_tick_size(price, is_etf=is_etf) == expected


@pytest.mark.parametrize(
    ("price", "side", "is_etf", "expected"),
    [
        (51_250, OrderSide.BUY, False, 51_200),
        (51_250, OrderSide.SELL, False, 51_300),
        (12_343, OrderSide.BUY, True, 12_340),
        (12_343, OrderSide.SELL, True, 12_345),
    ],
)
def test_round_krx_tick_conservative_direction(
    price: int, side: OrderSide, is_etf: bool, expected: int
) -> None:
    assert round_krx_tick(price, side, is_etf=is_etf) == expected


@pytest.mark.parametrize("price", [0, -1])
def test_krx_tick_rejects_non_positive_price(price: int) -> None:
    with pytest.raises(ValueError):
        krx_tick_size(price)


@pytest.mark.parametrize("price", [0, -1])
@pytest.mark.parametrize("side", [OrderSide.BUY, OrderSide.SELL])
def test_round_krx_tick_rejects_non_positive_price(price: int, side: OrderSide) -> None:
    with pytest.raises(ValueError):
        round_krx_tick(price, side)


@pytest.mark.parametrize(
    ("price", "is_etf"),
    [
        (1, False),
        (1_999, False),
        (2_000, False),
        (4_999, False),
        (5_000, False),
        (19_999, False),
        (20_000, False),
        (49_999, False),
        (50_000, False),
        (199_999, False),
        (200_000, False),
        (499_999, False),
        (500_000, False),
        (500_001, False),
        (1_500, True),
        (1_999, True),
        (2_000, True),
        (35_120, True),
    ],
)
def test_broker_krx_tick_size_matches_cost_model_ssot(price: int, is_etf: bool) -> None:
    """브로커 호가단위는 cost_model(2023+) 정본표와 경계 구간 전부에서 일치해야 한다."""
    cost_model = pytest.importorskip("trading_engine.execution.cost_model")
    assert krx_tick_size(price, is_etf=is_etf) == cost_model.krx_tick_size(
        price, year=2023, is_etf=is_etf
    )


@pytest.mark.asyncio
async def test_kis_client_token_cache_and_call_gate(tmp_path: Path) -> None:
    calls = 0

    def fake_clock() -> float:
        return 100.0

    gate = KisCallGate(
        state_path=tmp_path / "exec_gate.json",
        min_interval=0.0,
        jitter=0.0,
        clock=fake_clock,
    )
    token_cache = tmp_path / "token.json"

    async def mock_post(*_args: object, **_kwargs: object) -> AsyncMock:
        nonlocal calls
        calls += 1
        resp = AsyncMock()
        resp.is_success = True
        resp.status_code = 200
        resp.json = lambda: {"access_token": "tok-abc", "expires_in": 3600}
        return resp

    c1 = KISClient("k", "s", "paper", gate=gate, token_cache_path=token_cache)
    with patch.object(httpx.AsyncClient, "post", side_effect=mock_post):
        t1 = await c1.ensure_token()
        t2 = await c1.ensure_token()
    assert t1 == t2 == "tok-abc"
    assert calls == 1

    # 재시작 후 캐시된 토큰 재사용으로 재발급(EGW00133) 방지
    c2 = KISClient("k", "s", "paper", gate=gate, token_cache_path=token_cache)
    with patch.object(httpx.AsyncClient, "post", side_effect=mock_post):
        assert await c2.ensure_token() == "tok-abc"
    assert calls == 1


@pytest.mark.asyncio
async def test_kis_broker_sync_partial_cancel_and_orderable_cash() -> None:
    broker = KISBroker("k", "s", "1234567801", "paper")
    daily_orders_payload = {
        "rt_cd": "0",
        "output1": [
            {
                "odno": "0007777",
                "pdno": "005930",
                "sll_buy_dvsn_cd": "02",
                "ord_qty": "10",
                "tot_ccld_qty": "4",
                "ord_unpr": "70000",
                "ord_gno_brno": "00950",
                "cncl_yn": "N",
            }
        ],
    }
    psbl_payload = {"rt_cd": "0", "output": {"ord_psbl_cash": str(_EXPECTED_ORDERABLE_CASH)}}
    cancel_payload = {"rt_cd": "0", "output": {"ODNO": "0007778"}}

    def _ok(payload: Mapping[str, object]) -> AsyncMock:
        r = AsyncMock()
        r.is_success = True
        r.status_code = 200
        r.json = lambda: payload
        return r

    with (
        patch("src.broker.kis.client.KISClient.ensure_token", new=AsyncMock(return_value="tok")),
        patch.object(
            httpx.AsyncClient,
            "get",
            new=AsyncMock(side_effect=[_ok(psbl_payload), _ok(daily_orders_payload)]),
        ),
        patch.object(
            httpx.AsyncClient,
            "post",
            new=AsyncMock(return_value=_ok(cancel_payload)),
        ) as mock_post,
    ):
        assert await broker.get_orderable_cash("005930", 70000) == _EXPECTED_ORDERABLE_CASH
        # 재시작 직후 self._orders가 비어 있어도 API 조회로 PARTIAL 주문을 찾아 잔량(6주) 취소
        assert await broker.cancel_order("0007777") is True
    assert mock_post.call_args.kwargs["json"]["ORD_QTY"] == "6"
    assert mock_post.call_args.kwargs["json"]["KRX_FWDG_ORD_ORGNO"] == "00950"


@pytest.mark.asyncio
async def test_idempotency_fail_closed_and_portfolio_size_sector_safety(tmp_path: Path) -> None:
    guard = IdempotencyGuard(db_path=tmp_path / "idem.sqlite", fail_closed=True)
    key = guard.make_key(date(2026, 12, 21), "005930", OrderSide.BUY)
    with patch.object(guard, "_connect", side_effect=sqlite3.OperationalError("locked")):
        assert guard.is_duplicate(key) is True

    class _MockBroker:
        is_paper = True

        async def get_balance(self) -> Balance:
            return Balance(total_krw=100_000, available_krw=50_000, total_value_krw=100_000)

        async def get_positions(self) -> list[Position]:
            return []

        async def place_buy_order(
            self, code: str, qty: int, price: int | None = None
        ) -> OrderResult:
            return OrderResult("", code, OrderSide.BUY, qty, price, OrderStatusKind.REJECTED, "rej")

        async def place_sell_order(
            self, code: str, qty: int, price: int | None = None
        ) -> OrderResult:
            return OrderResult(
                "", code, OrderSide.SELL, qty, price, OrderStatusKind.REJECTED, "rej"
            )

        async def cancel_order(self, _order_id: str) -> bool:
            return False

        async def get_order_status(self, _order_id: str) -> OrderStatusKind:
            return OrderStatusKind.REJECTED

        async def get_today_orders(self) -> list[Order]:
            return []

    pm = PortfolioManager(_MockBroker(), max_positions=5, position_size_pct=0.2)
    # 예산 20,000원 < 주가 70,000원이므로 1주 강제 매수 금지(0 반환)
    assert await pm.calculate_size(70_000, 65_000) == 0

    # 주문 REJECTED 시 섹터 노출 오염 금지
    pm_rich = PortfolioManager(_MockBroker(), max_positions=5, position_size_pct=1.0)
    res = await pm_rich.enter("005930", "IT", 10_000, 9_500)
    assert res is not None and res.status == OrderStatusKind.REJECTED
    allowed, _ = await pm_rich.can_enter("005930", "IT")
    assert allowed is True

    # ExecutionScheduler: CircuitBreaker check/trip 호출 및 REJECTED 분리 기록
    cb = CircuitBreaker()
    sched = ExecutionScheduler(pm_rich, _MockBroker(), breaker=cb)
    sched.queue.add(Signal("005930", OrderSide.BUY, 10_000, sector="IT", stop_loss=9_500))
    acct = AccountState(
        date=date(2026, 12, 21),
        capital=1_000_000,
        daily_pnl=-100_000,
        total_realized_loss=0,
    )
    executed = await sched.execute_queued(account_state=acct, broker_health=BrokerHealth())
    assert executed == []
    assert cb.triggered is True
    assert cb.last_reason == HaltingReason.DAILY_LOSS_LIMIT
    assert len(sched.queue) == 0

    # REJECTED 주문은 execution_log가 아니라 rejected_log에 기록
    cb2 = CircuitBreaker()
    sched2 = ExecutionScheduler(pm_rich, _MockBroker(), breaker=cb2)
    sched2.queue.add(Signal("005930", OrderSide.BUY, 10_000, sector="IT", stop_loss=9_500))
    exec2 = await sched2.execute_queued()
    assert exec2 == []
    assert len(sched2.execution_log) == 0
    assert len(sched2.rejected_log) == 1
    assert len(sched2.queue) == 0


@pytest.mark.asyncio
async def test_gate_review_regressions_phase1(tmp_path: Path) -> None:
    # 1. available_krw == 0이면 total_krw가 양수여도 수량 0을 반환해야 한다.
    class _ZeroAvailBroker:
        is_paper = True

        async def get_balance(self) -> Balance:
            return Balance(total_krw=10_000_000, available_krw=0, total_value_krw=10_000_000)

        async def get_positions(self) -> list[Position]:
            return []

        async def place_buy_order(
            self, code: str, qty: int, price: int | None = None
        ) -> OrderResult:
            return OrderResult("", code, OrderSide.BUY, qty, price, OrderStatusKind.REJECTED, "rej")

        async def place_sell_order(
            self, code: str, qty: int, price: int | None = None
        ) -> OrderResult:
            return OrderResult(
                "", code, OrderSide.SELL, qty, price, OrderStatusKind.REJECTED, "rej"
            )

        async def cancel_order(self, _order_id: str) -> bool:
            return False

        async def get_order_status(self, _order_id: str) -> OrderStatusKind:
            return OrderStatusKind.REJECTED

        async def get_today_orders(self) -> list[Order]:
            return []

    pm_zero = PortfolioManager(_ZeroAvailBroker(), max_positions=5, position_size_pct=0.2)
    assert await pm_zero.calculate_size(50_000, 47_000) == 0

    # 2. IdempotencyGuard(fail_closed=True): init/record 실패 시 예외 발생 및 메모리 오염 방지
    with (
        patch.object(
            IdempotencyGuard, "_init_db", side_effect=sqlite3.OperationalError("init fail")
        ),
        pytest.raises(sqlite3.OperationalError),
    ):
        IdempotencyGuard(db_path=tmp_path / "bad.sqlite", fail_closed=True)

    guard = IdempotencyGuard(db_path=tmp_path / "idem2.sqlite", fail_closed=True)
    key = guard.make_key(date(2026, 12, 21), "005930", OrderSide.BUY)
    with (
        patch.object(guard, "_connect", side_effect=sqlite3.OperationalError("write fail")),
        pytest.raises(sqlite3.OperationalError),
    ):
        guard.record(key, "ord-fail")
    assert not guard.is_duplicate(key)
    assert not guard.is_order_duplicate("ord-fail")

    # 3. ExecutionScheduler: 반복 None 반환 시 max_attempts 도달 후 신호 제거
    sched = ExecutionScheduler(pm_zero, _ZeroAvailBroker())
    sched.queue.add(Signal("005930", OrderSide.BUY, 50_000, sector="IT", stop_loss=47_000))
    await sched.execute_queued(max_attempts=2)
    assert len(sched.queue) == 1
    await sched.execute_queued(max_attempts=2)
    assert len(sched.queue) == 0

    # 4. KISClient: 빈 access_token 거부 + HTTP 2xx 비JSON 거부 + 게이트 오류 기록
    gate = KisCallGate(
        state_path=tmp_path / "gate_err.json",
        min_interval=0.0,
        jitter=0.0,
        clock=lambda: 100.0,
    )
    client = KISClient("k", "s", "paper", gate=gate)
    empty_tok_resp = AsyncMock()
    empty_tok_resp.is_success = True
    empty_tok_resp.status_code = 200
    empty_tok_resp.json = lambda: {"rt_cd": "0", "access_token": ""}
    with (
        patch.object(httpx.AsyncClient, "post", new=AsyncMock(return_value=empty_tok_resp)),
        pytest.raises(KISApiError, match="missing access_token"),
    ):
        await client.ensure_token()

    bad_json_resp = AsyncMock()
    bad_json_resp.is_success = True
    bad_json_resp.status_code = 200
    bad_json_resp.json = lambda: (_ for _ in ()).throw(ValueError("bad json"))
    with (
        patch.object(httpx.AsyncClient, "get", new=AsyncMock(return_value=bad_json_resp)),
        pytest.raises(KISApiError, match="invalid JSON"),
    ):
        await client.get_balance("1234567801", "tok")

    throttle_resp = AsyncMock()
    throttle_resp.is_success = False
    throttle_resp.status_code = 429
    throttle_resp.content = b'{"msg_cd":"EGW00201","msg1":"too many"}'
    throttle_resp.json = lambda: {"msg_cd": "EGW00201", "msg1": "too many"}
    with (
        patch.object(httpx.AsyncClient, "get", new=AsyncMock(return_value=throttle_resp)),
        patch.object(gate, "record_throttle") as mock_throttle,
        pytest.raises(KISApiError),
    ):
        await client.get_balance("1234567801", "tok")
    mock_throttle.assert_called_once()

    block_resp = AsyncMock()
    block_resp.is_success = True
    block_resp.status_code = 200
    block_resp.json = lambda: {"rt_cd": "1", "msg_cd": "EGW00133", "msg1": "token limit"}
    with (
        patch.object(httpx.AsyncClient, "post", new=AsyncMock(return_value=block_resp)),
        patch.object(gate, "record_block") as mock_block,
        pytest.raises(KISApiError),
    ):
        await client.ensure_token()
    mock_block.assert_called_once()

    # 5. _parse_daily_order: 부분 체결 후 취소 확인(cncl_cfrm_qty > 0, rmn_qty == 0) → CANCELLED
    cancelled_partial = _parse_daily_order(
        {
            "odno": "0008888",
            "pdno": "005930",
            "sll_buy_dvsn_cd": "02",
            "ord_qty": "10",
            "tot_ccld_qty": "4",
            "cncl_cfrm_qty": "6",
            "rmn_qty": "0",
            "cncl_yn": "N",
        }
    )
    assert cancelled_partial.status == OrderStatusKind.CANCELLED


@pytest.mark.asyncio
async def test_phase1_low_fixes_non_dict_json_and_factory_passthrough(tmp_path: Path) -> None:
    # 1. 비-dict 캐시 파일(null)은 무시하고 정상 재발급하며, 비-dict 토큰 응답은 KISApiError 발생
    token_cache = tmp_path / "null_token.json"
    token_cache.write_text("null", encoding="utf-8")
    gate = KisCallGate(
        state_path=tmp_path / "factory_gate.json",
        min_interval=0.0,
        jitter=0.0,
        clock=lambda: 100.0,
    )
    client = KISClient("k", "s", "paper", gate=gate, token_cache_path=token_cache)
    list_resp = AsyncMock()
    list_resp.is_success = True
    list_resp.status_code = 200
    list_resp.json = lambda: []
    with (
        patch.object(httpx.AsyncClient, "post", new=AsyncMock(return_value=list_resp)),
        pytest.raises(KISApiError, match="JSON object"),
    ):
        await client.ensure_token()

    # 2. create_kis_broker()가 gate와 token_cache_path를 KISBroker로 그대로 전달해야 한다.
    fake_settings = SimpleNamespace(
        kis_app_key="k",
        kis_app_secret="s",
        kis_account_number="1234567801",
        kis_account_type="paper",
    )
    with (
        patch("src.broker.kis.factory.get_settings", return_value=fake_settings),
        patch("src.broker.kis.factory.KISBroker", wraps=KISBroker) as spy_broker,
    ):
        broker = create_kis_broker(gate=gate, token_cache_path=token_cache)
    assert broker.is_paper is True
    assert spy_broker.call_args.kwargs["gate"] is gate
    assert spy_broker.call_args.kwargs["token_cache_path"] == token_cache
