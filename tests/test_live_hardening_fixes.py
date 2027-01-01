"""실거래 전환 리뷰(F1~F6, A1~A6) 수정사항 회귀 테스트."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from trading_engine.common import Side
from trading_engine.execution.execution_models import OrderIntent
from trading_engine.execution.live_bridge import LiveExecutionBridge, LiveOrderStatus
from trading_engine.strategy.models import MarketState, SignalAction
from trading_engine.strategy_def.loader import (
    load_strategy_definition,
    strategy_definition_from_dict,
    validate_strategy_definition,
)
from trading_engine.strategy_def.schemas import StrategyDefinition

from src.broker.base import (
    Balance,
    Order,
    OrderResult,
    OrderSide,
    OrderStatusKind,
    Position,
    Quote,
)
from src.broker.kis.broker import KISBroker, _parse_daily_order
from src.executor.adapter_types import AdapterDecision
from src.executor.circuit_breaker import AccountState, BrokerHealth, CircuitBreaker, HaltingReason
from src.executor.idempotency import IdempotencyGuard
from src.executor.kill_switch import KillSwitch
from src.executor.live_runner import LiveDailyRunner, LiveRunnerConfig
from src.executor.market_data_feed import LocalCacheMarketDataFeed
from src.executor.order_store import (
    OrderStore,
    PositionMeta,
    StoredOrderState,
    StoredV2Decision,
)
from src.executor.reconciler import Reconciler
from src.executor.v2_strategy_adapter import V2StrategyAdapter

_KST = timezone(timedelta(hours=9))
_REPO_ROOT = Path(__file__).resolve().parents[1]


def _record_note(notes: list[str], msg: str) -> bool:
    notes.append(msg)
    return True


def _make_test_defn() -> StrategyDefinition:
    return strategy_definition_from_dict(
        {
            "strategy_id": "hardening_test_strat",
            "strategy_kind": "breakout",
            "universe": {
                "mode": "fixed",
                "symbols": ["005930", "000660"],
                "min_history_bars": 20,
            },
            "breakout": {
                "lookback_bars": 20,
                "min_rvol_med20": 0.5,
                "min_close_position": 0.5,
                "require_bullish_bar": False,
            },
            "exit": {
                "use_trend_exit": True,
                "atr_stop_mult": 2.5,
            },
            "sizing": {
                "mode": "atr_risk_budget",
                "risk_per_trade_pct": 0.02,
                "min_stop_pct": 0.02,
                "cost_buffer_pct": 0.003,
                "max_position_pct": 0.40,
                "max_total_invested_pct": 0.80,
                "min_cash_pct": 0.10,
                "max_daily_new_positions": 2,
                "max_open_gap_pct": 0.05,
                "gap_emergency_stop_pct": 0.08,
                "fail_closed_on_missing_adtv": False,
            },
            "execution": {
                "block_limit_down_sell": True,
                "block_zero_volume": True,
                "round_to_krx_tick": True,
                "slippage_cap_pct": 0.005,
            },
        }
    )


def test_f1_state_dir_isolation_fingerprint_and_global_kill_switch(tmp_path: Path) -> None:
    """F1: 계좌별 상태 폴더 분리, 지문 불일치 fail-closed, 전역 .halt_trading 감지."""
    from scripts.run_live_trading import _resolve_account_state_dir  # noqa: PLC0415

    p_dir, p_fp = _resolve_account_state_dir(tmp_path, "paper", "50000000-01")
    r_dir, r_fp = _resolve_account_state_dir(tmp_path, "real", "50000000-01")
    assert p_dir != r_dir
    assert p_fp != r_fp
    assert "50000000" not in str(p_dir)

    store = OrderStore(p_dir / "orders.db")
    store.verify_or_bind_account_fingerprint(p_fp)
    store.verify_or_bind_account_fingerprint(p_fp)  # 동일 지문 OK
    with pytest.raises(RuntimeError, match="ACCOUNT_FINGERPRINT_MISMATCH"):
        store.verify_or_bind_account_fingerprint(r_fp)

    # 지문 없는 기존 오염 DB 차단
    legacy_db = tmp_path / "legacy" / "orders.db"
    legacy_store = OrderStore(legacy_db)
    legacy_store.set_runtime_state("initial_capital", "10000000")
    with pytest.raises(RuntimeError, match="ACCOUNT_FINGERPRINT_MISSING"):
        legacy_store.verify_or_bind_account_fingerprint(r_fp)

    # 계좌별 KillSwitch가 상위 전역 .halt_trading 파일도 감지해야 함
    global_halt = tmp_path / ".halt_trading"
    ks = KillSwitch(flag_path=r_dir / ".halt_trading", extra_flag_paths=(global_halt,))
    assert ks.is_active()[0] is False
    global_halt.write_text("emergency", encoding="utf-8")
    assert ks.is_active()[0] is True


@pytest.mark.asyncio
async def test_f2_queue_ttl_uses_krx_trading_days_and_close_clears_on_stale(
    tmp_path: Path,
) -> None:
    """F2: 주말(금→월=1거래일) 유지, 2거래일 경과 폐기, 마감 stale 시 기존 큐 폐기."""
    defn = _make_test_defn()
    store = OrderStore(tmp_path / "f2.db")
    broker = AsyncMock()
    broker.is_paper = True
    broker.get_balance = AsyncMock(return_value=Balance(1_000_000, 1_000_000, 1_000_000))
    broker.get_positions = AsyncMock(return_value=[])
    broker.get_today_orders = AsyncMock(return_value=[])
    adapter = V2StrategyAdapter(
        defn,
        order_store=store,
        bridge=LiveExecutionBridge.from_definition(broker, defn),
        broker=broker,
        account_type_override="paper",
    )
    notes: list[str] = []
    runner = LiveDailyRunner(
        definition=defn,
        adapter=adapter,
        broker=broker,
        order_store=store,
        data_feed=LocalCacheMarketDataFeed(cache_dir=tmp_path / "empty", symbols=[]),
        reconciler=Reconciler(broker, store),
        kill_switch=KillSwitch(flag_path=tmp_path / ".halt"),
        breaker=CircuitBreaker(),
        notifier=lambda m: _record_note(notes, m),
    )

    # 금요일(2023-05-12) 생성 -> 월요일(2023-05-15) 개장: 1거래일 -> 유지
    store.upsert_v2_decision(
        StoredV2Decision(
            intent_order_id="b-fri",
            symbol="005930",
            as_of=date(2023, 5, 12),
            side=OrderSide.BUY,
            quantity=1,
            reference_price=70_000,
            reason="entry",
            market_state="TREND_UP",
            created_at=datetime(2023, 5, 12, 15, 45, tzinfo=_KST),
        )
    )
    _, buys_mon = runner._load_fresh_queued_decisions(date(2023, 5, 15))  # noqa: SLF001
    assert [b.symbol for b in buys_mon] == ["005930"]

    # 화요일(2023-05-16) 개장: 2거래일 경과 -> 폐기 + 경보
    _, buys_tue = runner._load_fresh_queued_decisions(date(2023, 5, 16))  # noqa: SLF001
    assert buys_tue == []
    assert store.list_v2_decisions() == []
    assert any("폐기" in n for n in notes)

    # 마감 stale 실패 시 기존 대기 큐 전체 폐기
    store.upsert_v2_decision(
        StoredV2Decision(
            intent_order_id="s-old",
            symbol="000660",
            as_of=date(2023, 5, 15),
            side=OrderSide.SELL,
            quantity=2,
            reference_price=90_000,
            reason="exit",
            market_state="TREND_UP",
            created_at=datetime(2023, 5, 15, 15, 45, tzinfo=_KST),
        )
    )
    rep = await runner.run_close_phase(date(2023, 5, 16))
    assert rep.status == "HALTED_STALE_DATA"
    assert store.list_v2_decisions() == []


def test_f3_real_fill_price_and_realized_pnl_ledger(tmp_path: Path) -> None:
    """F3: KIS 체결평균가 파싱 및 매도 실현손익/비용 원장 기록."""
    parsed = _parse_daily_order(
        {
            "odno": "000111",
            "pdno": "005930",
            "sll_buy_dvsn_cd": "01",
            "ord_qty": "10",
            "tot_ccld_qty": "10",
            "ord_unpr": "70000",
            "avg_prvs": "71200",
            "tot_ccld_amt": "712000",
            "cncl_yn": "N",
        }
    )
    assert parsed.price == 70_000  # noqa: PLR2004
    assert parsed.avg_fill_price == 71_200  # noqa: PLR2004
    assert parsed.filled_amount == 712_000  # noqa: PLR2004

    # avg_prvs 미제공 시 tot_ccld_amt // tot_ccld_qty 폴백
    parsed_fb = _parse_daily_order(
        {
            "odno": "000112",
            "pdno": "005930",
            "sll_buy_dvsn_cd": "01",
            "ord_qty": "4",
            "tot_ccld_qty": "4",
            "ord_unpr": "70000",
            "tot_ccld_amt": "282000",
        }
    )
    assert parsed_fb.avg_fill_price == 70_500  # noqa: PLR2004

    store = OrderStore(tmp_path / "f3.db")
    store.record_buy_fill("005930", entry_date=date(2023, 5, 2), fill_qty=10, fill_price=70_000)
    store.record_sell_fill(
        "005930",
        filled_qty=10,
        fill_price=71_200,
        order_id="S-1",
        fee=100,
        tax=1_400,
    )
    assert store.get_total_realized_pnl() == (71_200 - 70_000) * 10 - 100 - 1_400


@pytest.mark.asyncio
async def test_f4_f5_a4_missed_window_alert_heartbeat_and_daemon_exception_guard(
    tmp_path: Path,
) -> None:
    """F4/F5/A4: missed 경보(1회), heartbeat.json 원자 갱신, 데몬 루프 예외 격리."""
    from scripts.run_live_trading import KST, _daemon_tick  # noqa: PLC0415

    store = OrderStore(tmp_path / "f4.db")
    runner = AsyncMock()
    notes: list[str] = []
    hb_path = tmp_path / "heartbeat.json"

    after_open = datetime(2023, 5, 2, 9, 15, tzinfo=KST)
    await _daemon_tick(
        runner, store, lambda m: _record_note(notes, m), after_open, heartbeat_path=hb_path
    )
    await _daemon_tick(
        runner, store, lambda m: _record_note(notes, m), after_open, heartbeat_path=hb_path
    )
    assert sum("open missed" in n for n in notes) == 1
    hb = json.loads(hb_path.read_text(encoding="utf-8"))
    assert hb["ts"] == after_open.isoformat()

    after_close = datetime(2023, 5, 2, 16, 55, tzinfo=KST)
    await _daemon_tick(
        runner, store, lambda m: _record_note(notes, m), after_close, heartbeat_path=hb_path
    )
    assert sum("close missed" in n for n in notes) == 1


def test_f6_strict_live_guards_reject_legacy_presets_and_accept_paper_vts_v2() -> None:
    """F6: paper_vts_v2는 통과하고 레거시 프리셋 5종은 strict_live_guards=True에서 차단."""
    cfg_dir = _REPO_ROOT / "trading_engine" / "configs" / "strategies"
    ok_def = load_strategy_definition(cfg_dir / "paper_vts_v2.json")
    validate_strategy_definition(ok_def, strict_live_guards=True)

    for legacy_name in (
        "cci_tuned_balanced_10b.json",
        "cci_tuned_fr_b60_defensive.json",
        "cci_tuned_fr_b60_tp1_trail.json",
        "cci_tuned_inst_20b.json",
        "cci_tuned_retail_5b.json",
    ):
        legacy_def = load_strategy_definition(cfg_dir / legacy_name)
        with pytest.raises(ValueError):
            validate_strategy_definition(legacy_def, strict_live_guards=True)


@pytest.mark.asyncio
async def test_a1_a3_timeout_returns_unknown_preserves_pending_and_clears_empty_orders(
    tmp_path: Path,
) -> None:
    """A1/A3: 주문 타임아웃은 UNKNOWN 반환·PENDING 유지·매수 보류, 실전 빈 응답은 캐시 초기화."""
    broker = KISBroker("k", "s", "1234567801", "paper", preserve_memory_on_empty=False)
    with (
        patch("src.broker.kis.client.KISClient.ensure_token", new=AsyncMock(return_value="tok")),
        patch.object(
            httpx.AsyncClient,
            "post",
            new=AsyncMock(side_effect=httpx.ReadTimeout("timeout")),
        ),
    ):
        res = await broker.place_buy_order("005930", 5, 70_000)
    assert res.status == OrderStatusKind.UNKNOWN

    # 실전 옵션(preserve_memory_on_empty=False): 빈 output1 수신 시 메모리 주문 목록 비움
    broker._orders.append(  # noqa: SLF001
        Order("old-1", "005930", OrderSide.BUY, 5, 70_000, 0, OrderStatusKind.PENDING)
    )
    empty_resp = AsyncMock()
    empty_resp.is_success = True
    empty_resp.status_code = 200
    empty_resp.headers = {}
    empty_resp.json = lambda: {"rt_cd": "0", "output1": []}
    with (
        patch("src.broker.kis.client.KISClient.ensure_token", new=AsyncMock(return_value="tok")),
        patch.object(httpx.AsyncClient, "get", new=AsyncMock(return_value=empty_resp)),
    ):
        assert await broker.get_today_orders() == []

    # submit_decision UNKNOWN -> PENDING 유지 + ambiguous=True + 멱등키 기록 + sync로 유일 복구
    defn = _make_test_defn()
    store = OrderStore(tmp_path / "a1.db")
    idem = IdempotencyGuard(db_path=tmp_path / "idem.db", fail_closed=True)
    mock_broker = AsyncMock()
    mock_broker.is_paper = True
    mock_broker.place_buy_order = AsyncMock(
        return_value=OrderResult("", "005930", OrderSide.BUY, 2, 70_000, OrderStatusKind.UNKNOWN)
    )
    mock_broker.get_today_orders = AsyncMock(
        return_value=[
            Order(
                "B-RECOV-1",
                "005930",
                OrderSide.BUY,
                2,
                70_000,
                2,
                OrderStatusKind.FILLED,
                avg_fill_price=69_800,
            )
        ]
    )
    adapter = V2StrategyAdapter(
        defn,
        order_store=store,
        bridge=LiveExecutionBridge.from_definition(mock_broker, defn),
        broker=mock_broker,
        account_type_override="paper",
        idempotency=idem,
    )
    dec = AdapterDecision(
        symbol="005930",
        as_of=date(2023, 5, 2),
        action=SignalAction.BUY,
        reason="entry",
        market_state=MarketState.TREND_UP,
        intent=OrderIntent("int-amb-1", "005930", Side.BUY, Decimal("2")),
        reference_price=Decimal("70000"),
    )
    out = await adapter.submit_decision(dec, ts=datetime(2023, 5, 2, 9, 0, tzinfo=_KST))
    assert out is not None and out.status == LiveOrderStatus.UNKNOWN
    stored = store.get_order("int-amb-1")
    assert stored is not None and stored.state == StoredOrderState.PENDING
    assert stored.meta.get("ambiguous") is True

    # 사후 sync에서 유일 후보로 매칭되어 실체결가(69,800)로 반영
    updated = await adapter.sync_open_orders(as_of=date(2023, 5, 2))
    assert updated >= 1
    meta = store.get_position_meta("005930")
    assert meta is not None and meta.avg_price == 69_800  # noqa: PLR2004


def test_a2_circuit_breaker_uses_total_capital_and_ignores_unrealized_for_tier3(
    tmp_path: Path,
) -> None:
    """A2: Tier 3는 total_capital 분모 및 실현손익 기준(기본)으로 미실현 하락 오발동을 방지."""
    cb = CircuitBreaker()
    acct = AccountState(
        date=date(2023, 5, 2),
        capital=500_000,
        daily_pnl=0,
        total_realized_loss=-40_000,
        total_capital=1_000_000,
    )
    # 50만 기준 -8%지만 total_capital(100만) 기준 -4% -> 미발동
    assert cb.check(acct, BrokerHealth()) == HaltingReason.NONE

    defn = _make_test_defn()
    store = OrderStore(tmp_path / "a2.db")
    store.set_runtime_state("initial_capital", "1000000")
    store.set_runtime_state("daily_start_date", "2023-05-02")
    store.set_runtime_state("daily_start_capital", "920000")
    broker = AsyncMock()
    broker.is_paper = True
    adapter = V2StrategyAdapter(
        defn,
        order_store=store,
        bridge=LiveExecutionBridge.from_definition(broker, defn),
        broker=broker,
        account_type_override="paper",
    )
    runner = LiveDailyRunner(
        definition=defn,
        adapter=adapter,
        broker=broker,
        order_store=store,
        data_feed=LocalCacheMarketDataFeed(cache_dir=tmp_path / "empty", symbols=[]),
        reconciler=Reconciler(broker, store),
        kill_switch=KillSwitch(flag_path=tmp_path / ".halt"),
        breaker=cb,
    )
    # 평가액만 900,000원(초기자본 대비 -10%)이고 실현손익은 0원 -> Tier 3 미발동
    runner._evaluate_circuit_breaker(day=date(2023, 5, 2), total_value_krw=900_000)  # noqa: SLF001
    assert cb.triggered is False


@pytest.mark.asyncio
async def test_a5_a6_rejected_sell_keeps_queue_and_kst_expiry(tmp_path: Path) -> None:
    """A5/A6: REJECTED 매도 큐 유지, KST 시각 기준 만료 판정(UTC 전날 생성 방어)."""
    defn = _make_test_defn()
    store = OrderStore(tmp_path / "a5.db")
    broker = AsyncMock()
    broker.is_paper = True
    broker.get_balance = AsyncMock(return_value=Balance(1_000_000, 1_000_000, 1_000_000))
    broker.get_positions = AsyncMock(
        return_value=[Position("005930", "삼성전자", 5, 70_000, 70_000)]
    )
    broker.get_today_orders = AsyncMock(return_value=[])
    broker.place_sell_order = AsyncMock(
        return_value=OrderResult(
            "", "005930", OrderSide.SELL, 5, 70_000, OrderStatusKind.REJECTED, "err"
        )
    )
    broker.get_quote = AsyncMock(
        return_value=Quote("005930", 70_000, 70_000, 70_000, 91_000, 49_000, 100)
    )
    store.set_position_meta(PositionMeta("005930", date(2023, 5, 1), "IT", 70_000, 5))
    store.upsert_v2_decision(
        StoredV2Decision(
            intent_order_id="s-rej-1",
            symbol="005930",
            as_of=date(2023, 5, 2),
            side=OrderSide.SELL,
            quantity=5,
            reference_price=70_000,
            reason="exit",
            market_state="TREND_UP",
            created_at=datetime(2023, 5, 2, 15, 45, tzinfo=_KST),
        )
    )
    adapter = V2StrategyAdapter(
        defn,
        order_store=store,
        bridge=LiveExecutionBridge.from_definition(broker, defn),
        broker=broker,
        account_type_override="paper",
    )
    runner = LiveDailyRunner(
        definition=defn,
        adapter=adapter,
        broker=broker,
        order_store=store,
        data_feed=LocalCacheMarketDataFeed(cache_dir=tmp_path / "empty", symbols=[]),
        reconciler=Reconciler(broker, store),
        kill_switch=KillSwitch(flag_path=tmp_path / ".halt"),
        breaker=CircuitBreaker(),
        config=LiveRunnerConfig(poll_attempts=1, enable_stop_reprice=False),
    )
    rep = await runner.run_open_phase(date(2023, 5, 3))
    assert rep.status == "OK"
    assert rep.submitted_sells == 0
    # REJECTED 매도는 큐에서 사라지지 않고 유지되어야 함
    assert [d.intent_order_id for d in store.list_v2_decisions()] == ["s-rej-1"]

    # A6: UTC 전일 23:30(=KST 당일 08:30) 생성 주문은 당일(KST) 만료 처리되면 안 됨
    store.create_order(
        order_id="kst-ord",
        code="000660",
        side=OrderSide.BUY,
        quantity=1,
        price=80_000,
        state=StoredOrderState.SUBMITTED,
    )
    with store._connection() as conn:  # noqa: SLF001
        conn.execute(
            "UPDATE orders SET updated_at = ? WHERE order_id = ?",
            (datetime(2023, 5, 2, 23, 30, tzinfo=UTC).isoformat(), "kst-ord"),
        )
    await adapter.sync_open_orders(as_of=date(2023, 5, 3))
    still_open = store.get_order("kst-ord")
    assert still_open is not None and still_open.state == StoredOrderState.SUBMITTED


@pytest.mark.asyncio
async def test_p1_refresh_locked_true_but_stale_does_not_mark_done(tmp_path: Path) -> None:
    """P1: refresh_fn이 True(예: SKIPPED_LOCKED)를 반환해도 캐시가 stale이면 완료 마킹 금지."""
    from scripts.run_live_trading import (  # noqa: PLC0415
        KST,
        _maybe_refresh_ohlcv,
        _verify_refresh_outcome,
    )

    store = OrderStore(tmp_path / "p1.db")
    notes: list[str] = []
    now = datetime(2023, 5, 2, 16, 28, tzinfo=KST)

    async def _locked_true(_day: date) -> bool:
        return True

    async def _verified_refresh(day: date) -> bool:
        return await _verify_refresh_outcome(_locked_true, lambda _d: False, day)

    await _maybe_refresh_ohlcv(
        _verified_refresh,
        store,
        lambda m: _record_note(notes, m),
        now,
        freshness_check=lambda _d: False,
    )
    assert store.get_runtime_state("daemon_last_refresh_date") is None
    assert any("갱신 실패" in n for n in notes)

    # 반대로 실제 캐시가 fresh 해졌다면 True 반환 -> 정상 완료 마킹
    async def _fresh_refresh(day: date) -> bool:
        return await _verify_refresh_outcome(_locked_true, lambda _d: True, day)

    await _maybe_refresh_ohlcv(
        _fresh_refresh,
        store,
        lambda m: _record_note(notes, m),
        now + timedelta(minutes=6),
        freshness_check=lambda _d: False,
    )
    assert store.get_runtime_state("daemon_last_refresh_date") == "2023-05-02"


@pytest.mark.asyncio
async def test_p2_gates_reload_after_sleep_and_preserve_longer_block(tmp_path: Path) -> None:
    """P2: sleep 중 기록된 쿨다운 덮어쓰기 방지 및 KrxCallGate.record_block 단축 금지."""
    from src.collector.kis_gate import KisBlockedError, KisCallGate  # noqa: PLC0415
    from src.collector.krx_gate import KrxBlockedError, KrxCallGate  # noqa: PLC0415

    now = [0.0]

    async def _kis_sleeper(delay: float) -> None:
        now[0] += delay
        kis_gate.record_block(seconds=60.0)

    kis_gate = KisCallGate(
        state_path=tmp_path / "kis_gate.json",
        min_interval=1.0,
        jitter=0.0,
        clock=lambda: now[0],
        sleeper=_kis_sleeper,
    )
    await kis_gate.acquire()
    with pytest.raises(KisBlockedError):
        await kis_gate.acquire()

    now_krx = [0.0]

    async def _krx_sleeper(delay: float) -> None:
        now_krx[0] += delay
        krx_gate.record_block(seconds=100.0)

    krx_gate = KrxCallGate(
        state_path=tmp_path / "krx_gate.json",
        min_interval=1.0,
        jitter=0.0,
        clock=lambda: now_krx[0],
        sleeper=_krx_sleeper,
    )
    await krx_gate.acquire()
    with pytest.raises(KrxBlockedError):
        await krx_gate.acquire()

    # 긴 차단(100s) 후 짧은 차단(10s) 호출 시 blocked_until 단축 금지
    krx_gate.record_block(seconds=10.0)
    saved = json.loads((tmp_path / "krx_gate.json").read_text(encoding="utf-8"))
    assert saved["blocked_until"] >= 101.0  # noqa: PLR2004


@pytest.mark.asyncio
async def test_p3_p5_p6_fast_reclaim_flag_notifier_warn_and_factory_override(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """P3 CLI 플래그, P5 자격증명 누락 1회 경고·비동기 전송, P6 factory 계좌유형 override."""
    import logging  # noqa: PLC0415
    from types import SimpleNamespace  # noqa: PLC0415

    from scripts.run_live_trading import build_parser  # noqa: PLC0415
    from src.broker.kis.factory import KISRealTradingBlockedError, create_kis_broker  # noqa: PLC0415
    from src.executor.notifier import TelegramNotifier  # noqa: PLC0415

    assert build_parser().parse_args(["--phase", "daemon"]).fast_reclaim is True
    assert (
        build_parser().parse_args(["--phase", "daemon", "--no-fast-reclaim"]).fast_reclaim
        is False
    )

    notifier = TelegramNotifier(env={})
    with caplog.at_level(logging.WARNING, logger="autoresearchstock.executor.notifier"):
        assert notifier("m1") is False
        assert await notifier.send_async("m2") is False
    assert sum("credentials missing" in r.message for r in caplog.records) == 1

    fake_settings = SimpleNamespace(
        kis_app_key="k",
        kis_app_secret="s",
        kis_account_number="1234567801",
        kis_account_type="paper",
    )
    with (
        patch("src.broker.kis.factory.get_settings", return_value=fake_settings),
        pytest.raises(KISRealTradingBlockedError),
    ):
        create_kis_broker(require_confirm=True, account_type_override="real")
