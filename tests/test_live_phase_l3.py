"""Phase L3 실전 투입 통합 테스트 (Notifier/Feed/배치예약/갭·현금/Runner/Compose)."""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from unittest.mock import AsyncMock

import numpy as np
import pandas as pd
import pytest
import yaml
from trading_engine.common import Side
from trading_engine.execution.execution_models import OrderIntent
from trading_engine.execution.live_bridge import LiveExecutionBridge, LiveOrderStatus
from trading_engine.strategy.models import MarketState, SignalAction
from trading_engine.strategy_def.loader import strategy_definition_from_dict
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
from src.executor.circuit_breaker import CircuitBreaker, HaltingReason
from src.executor.kill_switch import KillSwitch
from src.executor.order_store import (
    OrderStore,
    PositionMeta,
    StoredOrderState,
    StoredV2Decision,
)
from src.executor.reconciler import Reconciler
from src.executor.v2_strategy_adapter import AdapterDecision, V2StrategyAdapter

_REPO_ROOT = Path(__file__).resolve().parents[1]
_HTTP_OK = 200
_HTTP_FAIL = 500
_EXPECTED_MIN_BARS = 120


def _make_ohlcv(
    symbol: str,
    dates: pd.DatetimeIndex,
    *,
    base: float = 10_000.0,
    drift: float = 0.002,
    use_index: bool = False,
) -> pd.DataFrame:
    n = len(dates)
    close = np.array([base * ((1.0 + drift) ** i) for i in range(n)], dtype=float)
    df = pd.DataFrame(
        {
            "open": close * 0.995,
            "high": close * 1.01,
            "low": close * 0.99,
            "close": close,
            "volume": np.full(n, 200_000.0),
        }
    )
    if use_index:
        df.index = dates
        return df
    df.insert(0, "timestamp", dates)
    df.insert(1, "symbol", symbol)
    return df


def _make_defn(
    *, gap_stop: float | None = 0.08, max_gap: float | None = 0.05
) -> StrategyDefinition:
    return strategy_definition_from_dict(
        {
            "strategy_id": "phase_l3_test_strat",
            "strategy_kind": "breakout",
            "universe": {
                "mode": "fixed",
                "symbols": ["005930", "000660", "035420"],
                "min_history_bars": 20,
                "exclude_etf": False,
                "exclude_preferred": False,
                "exclude_managed": False,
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
                "tp1_sell_ratio": 0.5,
                "tp1_trigger_pct": 0.08,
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
                "max_open_gap_pct": max_gap,
                "gap_emergency_stop_pct": gap_stop,
                "max_sector_pct": 0.50,
                "max_sector_positions": 1,
                "fail_closed_on_missing_adtv": False,
            },
            "execution": {
                "round_to_krx_tick": True,
                "slippage_cap_pct": 0.005,
                "etf_symbols": ["102110"],
            },
        }
    )


def _breakout_features() -> dict[str, object]:
    return {
        "close": 10_000.0,
        "prev_high_20": 9_900.0,
        "rvol_med_20": 1.5,
        "close_position": 0.8,
        "body_pct": 0.02,
        "atr_14": 300.0,
        "atr_pct": 0.03,
        "hl2": 9_950.0,
        "prev_low_10": 9_500.0,
        "prev_low_15": 9_400.0,
    }


def test_telegram_notifier_sends_and_never_leaks_token_on_error(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """정상 전송·자격증명 누락·예외 시 토큰 미노출을 검증한다."""
    from src.executor.notifier import TelegramNotifier  # noqa: PLC0415

    secret_token = "SECRET_BOT_TOKEN_123456"
    sent_calls: list[tuple[str, dict[str, object]]] = []

    def _ok_post(url: str, payload: dict[str, object], timeout: float) -> int:
        assert timeout > 0
        sent_calls.append((url, payload))
        return _HTTP_OK

    notifier = TelegramNotifier(
        env={
            "TELEGRAM_BOT_TOKEN": secret_token,
            "TELEGRAM_CHAT_ID": "100",
            "TELEGRAM_CHAT_ID_CHECKER": "200",
        },
        post_fn=_ok_post,
    )
    assert notifier("x" * 5000) is True
    assert len(sent_calls) == 1
    assert sent_calls[0][1]["chat_id"] == "200"
    assert len(str(sent_calls[0][1]["text"])) == 4000  # noqa: PLR2004

    empty_calls: list[str] = []
    missing_env = TelegramNotifier(
        env={},
        post_fn=lambda url, _p, _t: empty_calls.append(url) or _HTTP_OK,
    )
    assert missing_env("hello") is False
    assert empty_calls == []

    def _boom_post(_url: str, _payload: dict[str, object], _timeout: float) -> int:
        raise RuntimeError(f"failed with {secret_token}")

    def _fail_status(_url: str, _payload: dict[str, object], _timeout: float) -> int:
        return _HTTP_FAIL

    with caplog.at_level(logging.WARNING):
        err_notifier = TelegramNotifier(
            env={"TELEGRAM_BOT_TOKEN": secret_token, "TELEGRAM_CHAT_ID": "100"},
            post_fn=_boom_post,
        )
        assert err_notifier("alert") is False
        st_notifier = TelegramNotifier(
            env={"TELEGRAM_BOT_TOKEN": secret_token, "TELEGRAM_CHAT_ID": "100"},
            post_fn=_fail_status,
        )
        assert st_notifier("alert") is False

    assert secret_token not in caplog.text


def test_local_cache_market_data_feed_pit_causal_and_freshness(tmp_path: Path) -> None:
    """미래 봉 절단, DatetimeIndex/timestamp 정규화, 거래정지 제외, freshness 감지를 검증한다."""
    from src.executor.market_data_feed import LocalCacheMarketDataFeed  # noqa: PLC0415

    dates = pd.bdate_range("2023-01-02", periods=135)
    as_of = dates[125].date()

    # DatetimeIndex 형식 정상 종목
    _make_ohlcv("005930", dates, use_index=True).to_pickle(tmp_path / "005930.pkl")
    # timestamp 컬럼 형식 정상 종목
    _make_ohlcv("000660", dates, use_index=False).to_pickle(tmp_path / "000660.pkl")
    # 최근 구간 거래정지(0원) 종목 -> 제외되어야 함
    halted_df = _make_ohlcv("035420", dates, use_index=False)
    halted_df.loc[124, "open"] = 0.0
    halted_df.to_pickle(tmp_path / "035420.pkl")
    # 벤치마크 종목 (as_of 포함)
    bench_dir = tmp_path / "bench"
    bench_dir.mkdir()
    _make_ohlcv("102110", dates, use_index=True).to_pickle(bench_dir / "102110.pkl")

    feed = LocalCacheMarketDataFeed(
        cache_dir=tmp_path,
        benchmark_dir=bench_dir,
        symbols=["005930", "000660", "035420"],
        stale_check_bars=10,
    )
    bars = feed.load_daily_bars(as_of=as_of, warmup_bars=_EXPECTED_MIN_BARS)
    bench = feed.load_benchmark_bars(as_of=as_of, symbol="102110")

    assert sorted(bars) == ["000660", "005930"]
    for sym, frame in bars.items():
        assert pd.Timestamp(frame["timestamp"].max()).date() <= as_of
        assert {"timestamp", "symbol", "open", "high", "low", "close", "volume"}.issubset(
            frame.columns
        )
        assert (frame["symbol"] == sym).all()
    assert pd.Timestamp(bench["timestamp"].max()).date() == as_of

    ok, stale = feed.verify_freshness(
        bars, bench, as_of=as_of, required_symbols=["005930", "000660"]
    )
    assert ok is True
    assert stale == []

    # 미래 날짜로 freshness 검사 시 stale 감지(fail-closed)
    future_as_of = dates[130].date()
    ok_stale, stale_syms = feed.verify_freshness(
        bars, bench, as_of=future_as_of, required_symbols=["005930"]
    )
    assert ok_stale is False
    assert "102110" in stale_syms
    assert "005930" in stale_syms


def test_order_store_v2_pending_decisions_roundtrip_and_sell_first(tmp_path: Path) -> None:
    """v2_pending_decisions 영속 저장, SELL 우선 정렬, 재오픈 및 삭제를 검증한다."""
    db = tmp_path / "orders.db"
    store = OrderStore(db)
    t0 = datetime(2023, 5, 2, 15, 45, tzinfo=UTC)
    store.upsert_v2_decision(
        StoredV2Decision(
            intent_order_id="b-000660",
            symbol="000660",
            as_of=date(2023, 5, 2),
            side=OrderSide.BUY,
            quantity=10,
            reference_price=20_000,
            reason="breakout_entry",
            market_state="TREND_UP",
            sector="IT",
            entry_atr_pct=0.03,
            created_at=t0,
        )
    )
    store.upsert_v2_decision(
        StoredV2Decision(
            intent_order_id="s-005930",
            symbol="005930",
            as_of=date(2023, 5, 2),
            side=OrderSide.SELL,
            quantity=5,
            reference_price=70_000,
            reason="atr_stop",
            market_state="TREND_UP",
            triggers_stop_lockout=True,
            created_at=t0,
        )
    )

    reopened = OrderStore(db)
    listed = reopened.list_v2_decisions()
    assert [(d.symbol, d.side) for d in listed] == [
        ("005930", OrderSide.SELL),
        ("000660", OrderSide.BUY),
    ]
    assert listed[0].triggers_stop_lockout is True
    assert listed[1].sector == "IT"
    assert listed[1].entry_atr_pct == pytest.approx(0.03)

    reopened.remove_v2_decision("005930", OrderSide.SELL)
    assert [d.symbol for d in reopened.list_v2_decisions()] == ["000660"]
    reopened.clear_v2_decisions()
    assert reopened.list_v2_decisions() == []


def test_adapter_evaluate_batch_reserves_cash_exposure_sector_and_daily_cap(
    tmp_path: Path,
) -> None:
    """evaluate_batch는 현금·총노출·섹터·일일신규한도를 순차 예약하고 SELL을 우선 반환한다."""
    from src.executor.v2_strategy_adapter import (  # noqa: PLC0415
        BatchEvalRequest,
        SymbolEvalInput,
    )

    defn = _make_defn()
    store = OrderStore(tmp_path / "batch.db")
    broker = AsyncMock()
    broker.is_paper = True
    adapter = V2StrategyAdapter(
        defn,
        order_store=store,
        bridge=LiveExecutionBridge.from_definition(broker, defn),
        broker=broker,
        account_type_override="paper",
    )
    ts = datetime(2023, 5, 2, 15, 45, tzinfo=UTC)
    store.set_position_meta(PositionMeta("999999", date(2023, 4, 20), "FIN", 10_000, 10))
    feats = _breakout_features()
    stop_feats = dict(feats, close=8_000.0, prev_low_10=9_500.0, hl2=8_100.0)
    req = BatchEvalRequest(
        ts=ts,
        market_state=MarketState.TREND_UP,
        forced_reduce_pct=0.0,
        exposure_scale=0.80,
        equity=Decimal("1000000"),
        cash=Decimal("600000"),
        current_total_exposure=Decimal("400000"),
        ranked_symbols=["005930", "000660", "035420"],
        items={
            "999999": SymbolEvalInput(
                symbol="999999",
                features=stop_feats,
                current_price=8_000.0,
                position_qty=Decimal("10"),
                entry_price=10_000.0,
                bars_since_entry=5,
                sector="FIN",
            ),
            "005930": SymbolEvalInput(
                symbol="005930",
                features=feats,
                current_price=10_000.0,
                atr_pct=0.03,
                adtv_20=5_000_000_000.0,
                sector="IT",
            ),
            # 동일 섹터(IT) & max_sector_positions=1 -> 예약 차단되어야 함
            "000660": SymbolEvalInput(
                symbol="000660",
                features=feats,
                current_price=10_000.0,
                atr_pct=0.03,
                adtv_20=5_000_000_000.0,
                sector="IT",
            ),
            # 다른 섹터(BIO) -> 잔여 현금/노출 한도 내 신규 진입 허용
            "035420": SymbolEvalInput(
                symbol="035420",
                features=feats,
                current_price=10_000.0,
                atr_pct=0.03,
                adtv_20=5_000_000_000.0,
                sector="BIO",
            ),
        },
        sector_counts={"FIN": 1},
        sector_exposures={"FIN": Decimal("80000")},
    )
    decisions = adapter.evaluate_batch(req)
    assert decisions[0].action == SignalAction.SELL
    assert decisions[0].symbol == "999999"
    buy_syms = [d.symbol for d in decisions if d.action == SignalAction.BUY]
    assert "005930" in buy_syms
    assert "000660" not in buy_syms
    assert len(buy_syms) <= 2  # noqa: PLR2004


def test_adapter_open_phase_gap_emergency_stop_and_buy_gap_cash_guards(tmp_path: Path) -> None:
    """09:00 갭 비상손절(전일 진입만), BUY 상한가/갭과열 차단, 예산·현금 재계산 및 ETF 5원 호가."""
    defn = _make_defn(gap_stop=0.08, max_gap=0.05)
    store = OrderStore(tmp_path / "open_guard.db")
    broker = AsyncMock()
    broker.is_paper = True
    bridge = LiveExecutionBridge.from_definition(broker, defn)
    adapter = V2StrategyAdapter(
        defn,
        order_store=store,
        bridge=bridge,
        broker=broker,
        account_type_override="paper",
    )

    # 전일 진입 보유분(-10% 갭하락 -> 비상손절) vs 당일 진입(미발동)
    store.set_position_meta(PositionMeta("005930", date(2023, 5, 2), "IT", 10_000, 10))
    store.set_position_meta(PositionMeta("000660", date(2023, 5, 3), "IT", 10_000, 10))
    positions = [
        Position("005930", "삼성전자", 10, 10_000, 9_000),
        Position("000660", "SK하이닉스", 10, 10_000, 8_500),
    ]
    quotes = {
        "005930": Quote("005930", 9_000, 9_000, 10_000, 13_000, 7_000, 100),
        "000660": Quote("000660", 8_500, 8_500, 10_000, 13_000, 7_000, 100),
    }
    em_sells = adapter.build_gap_emergency_sell_decisions(
        trade_date=date(2023, 5, 3),
        positions=positions,
        quotes=quotes,
        market_state=MarketState.TREND_UP,
    )
    assert [d.symbol for d in em_sells] == ["005930"]
    assert em_sells[0].triggers_stop_lockout is True

    # 상한가 / 갭과열 BUY 차단
    buy_dec = AdapterDecision(
        symbol="035420",
        as_of=date(2023, 5, 2),
        action=SignalAction.BUY,
        reason="entry",
        market_state=MarketState.TREND_UP,
        intent=OrderIntent("b-1", "035420", Side.BUY, Decimal("10")),
        reference_price=Decimal("10000"),
    )
    adj_lu, r_lu = adapter.adjust_decision_for_open_quote(
        buy_dec, Quote("035420", 13_000, 13_000, 10_000, 13_000, 7_000, 100)
    )
    assert adj_lu is None and r_lu == "limit_up_blocked"

    adj_gap, r_gap = adapter.adjust_decision_for_open_quote(
        buy_dec, Quote("035420", 10_600, 10_600, 10_000, 13_000, 7_000, 100)
    )
    assert adj_gap is None and r_gap is not None and r_gap.startswith("open_gap_blocked")

    # 허용 갭상승(+3%) + 주문가능현금 제약 -> 원 예산(100,000)과 현금(55,000) 동시 반영
    adj_ok, r_ok = adapter.adjust_decision_for_open_quote(
        buy_dec,
        Quote("035420", 10_300, 10_300, 10_000, 13_000, 7_000, 100),
        available_orderable_cash=55_000,
    )
    assert adj_ok is not None and r_ok is None and adj_ok.intent is not None
    # 지정가: 10,300 * 1.005 = 10,351 -> 10원 호가 내림 = 10,350; floor(55,000/(10,350*1.003))=5
    assert int(adj_ok.intent.quantity) == 5  # noqa: PLR2004
    assert bridge.compute_limit_price_for_symbol("102110", Decimal("10000"), Side.BUY) == 10_050  # noqa: PLR2004


def _build_runner_env(
    tmp_path: Path, close_day: date
) -> tuple[object, OrderStore, CircuitBreaker, list[str], list[str]]:
    from src.executor.live_runner import LiveDailyRunner, LiveRunnerConfig  # noqa: PLC0415
    from src.executor.market_data_feed import LocalCacheMarketDataFeed  # noqa: PLC0415

    defn = _make_defn(gap_stop=0.08, max_gap=0.05)
    store = OrderStore(tmp_path / "runner.db")
    cb = CircuitBreaker()
    ks = KillSwitch(flag_path=tmp_path / ".halt_trading")
    notes: list[str] = []
    call_log: list[str] = []
    dates = pd.bdate_range("2022-11-01", periods=135)
    filtered_dates = dates[dates.date <= close_day]

    cache_dir = tmp_path / "cache"
    bench_dir = tmp_path / "bench"
    cache_dir.mkdir()
    bench_dir.mkdir()
    for sym in ("005930", "000660", "035420"):
        _make_ohlcv(sym, filtered_dates, drift=0.004, use_index=False).to_pickle(
            cache_dir / f"{sym}.pkl"
        )
    _make_ohlcv("102110", filtered_dates, drift=0.003, use_index=True).to_pickle(
        bench_dir / "102110.pkl"
    )
    feed = LocalCacheMarketDataFeed(
        cache_dir=cache_dir, benchmark_dir=bench_dir, symbols=["005930", "000660", "035420"]
    )
    store.set_position_meta(PositionMeta("005930", date(2023, 4, 20), "IT", 10_000, 10))
    broker = AsyncMock()
    broker.is_paper = True
    broker.get_balance = AsyncMock(
        return_value=Balance(total_krw=1_000_000, available_krw=500_000, total_value_krw=1_100_000)
    )
    broker.get_positions = AsyncMock(
        return_value=[Position("005930", "삼성전자", 10, 10_000, 9_000)]
    )
    broker.get_today_orders = AsyncMock(return_value=[])

    sell_seq = 0
    buy_seq = 0

    async def _sell(code: str, qty: int, price: int | None = None) -> OrderResult:
        nonlocal sell_seq
        sell_seq += 1
        oid = f"S{sell_seq}"
        call_log.append(f"SELL:{code}:{qty}")
        broker.get_today_orders = AsyncMock(
            return_value=[
                Order(oid, code, OrderSide.SELL, qty, price, qty, OrderStatusKind.FILLED)
            ]
        )
        return OrderResult(oid, code, OrderSide.SELL, qty, price, OrderStatusKind.FILLED)

    async def _buy(code: str, qty: int, price: int | None = None) -> OrderResult:
        nonlocal buy_seq
        buy_seq += 1
        oid = f"B{buy_seq}"
        call_log.append(f"BUY:{code}:{qty}")
        return OrderResult(oid, code, OrderSide.BUY, qty, price, OrderStatusKind.FILLED)

    broker.place_sell_order = AsyncMock(side_effect=_sell)
    broker.place_buy_order = AsyncMock(side_effect=_buy)
    broker.get_orderable_cash = AsyncMock(return_value=500_000)
    broker.get_quote = AsyncMock(
        side_effect=lambda code: (
            Quote(code, 9_000, 9_000, 10_000, 13_000, 7_000, 100)
            if code == "005930"
            else Quote(code, 10_100, 10_100, 10_000, 13_000, 7_000, 100)
        )
    )
    adapter = V2StrategyAdapter(
        defn,
        order_store=store,
        bridge=LiveExecutionBridge.from_definition(broker, defn),
        broker=broker,
        account_type_override="paper",
        kill_switch=ks,
        breaker=cb,
    )
    reconciler = Reconciler(broker, store, breaker=cb, notifier=lambda m: notes.append(m) or True)
    runner = LiveDailyRunner(
        definition=defn,
        adapter=adapter,
        broker=broker,
        order_store=store,
        data_feed=feed,
        reconciler=reconciler,
        kill_switch=ks,
        breaker=cb,
        notifier=lambda m: notes.append(m) or True,
        config=LiveRunnerConfig(poll_attempts=1, enable_stop_reprice=False),
    )
    return runner, store, cb, call_log, notes


@pytest.mark.asyncio
async def test_live_daily_runner_close_and_open_phases_end_to_end(tmp_path: Path) -> None:
    """장마감 평가->영속적재(stale fail-closed)->공휴일 스킵->09:00 매도우선/현금차감/차단 검증."""
    from src.executor.live_runner import LiveDailyRunner  # noqa: PLC0415

    close_day = date(2023, 5, 2)
    open_day = date(2023, 5, 3)
    holiday = date(2023, 5, 5)
    runner_obj, store, cb, call_log, notes = _build_runner_env(tmp_path, close_day)
    assert isinstance(runner_obj, LiveDailyRunner)
    runner = runner_obj

    # 1. 공휴일 스킵
    hol_rep = await runner.run_close_phase(holiday)
    assert hol_rep.status == "SKIPPED_HOLIDAY"

    # 2. stale 데이터 fail-closed (벤치마크보다 하루 앞선 날짜 요청)
    stale_rep = await runner.run_close_phase(open_day)
    assert stale_rep.status == "HALTED_STALE_DATA"
    assert store.list_v2_decisions() == []

    # 3. 정상 장마감 -> 수동 대기 BUY 적재 확인 후 09:00 시가 집행
    ok_rep = await runner.run_close_phase(close_day)
    assert ok_rep.status == "OK"
    store.upsert_v2_decision(
        StoredV2Decision(
            intent_order_id="q-buy-000660",
            symbol="000660",
            as_of=close_day,
            side=OrderSide.BUY,
            quantity=10,
            reference_price=10_000,
            reason="entry",
            market_state="TREND_UP",
            sector="IT",
            entry_atr_pct=0.03,
            created_at=datetime(2023, 5, 2, 15, 45, tzinfo=UTC),
        )
    )
    open_rep = await runner.run_open_phase(open_day)
    assert open_rep.status == "OK"
    assert open_rep.emergency_stop_count == 1
    assert call_log[0].startswith("SELL:005930:")
    assert any(c.startswith("BUY:000660:") for c in call_log)
    assert store.list_v2_decisions() == []
    assert notes

    # 4. 서킷브레이커 발동 시 BUY 차단, SELL 진행 확인
    call_log.clear()
    cb.trip(HaltingReason.DAILY_LOSS_LIMIT, on_date=open_day)
    store.set_position_meta(PositionMeta("005930", date(2023, 4, 20), "IT", 10_000, 10))
    store.upsert_v2_decision(
        StoredV2Decision(
            intent_order_id="q-buy-035420",
            symbol="035420",
            as_of=close_day,
            side=OrderSide.BUY,
            quantity=10,
            reference_price=10_000,
            reason="entry",
            market_state="TREND_UP",
            created_at=datetime(2023, 5, 2, 15, 45, tzinfo=UTC),
        )
    )
    halted_buy_rep = await runner.run_open_phase(open_day)
    assert halted_buy_rep.status == "OK"
    assert any(c.startswith("SELL:005930:") for c in call_log)
    assert not any(c.startswith("BUY:") for c in call_log)


def test_docker_compose_live_yml_schema_and_fail_closed_defaults() -> None:
    """docker-compose.live.yml의 fail-closed 기본값과 DB_URL·healthcheck를 검증한다."""
    compose_path = _REPO_ROOT / "docker-compose.live.yml"
    assert compose_path.exists()
    raw_text = compose_path.read_text(encoding="utf-8")
    data = yaml.safe_load(raw_text)
    worker = data["services"]["live-worker"]
    env = worker["environment"]
    env_map = (
        env
        if isinstance(env, dict)
        else dict(item.split("=", 1) for item in env if "=" in item)
    )
    assert env_map["KIS_ACCOUNT_TYPE"] == "${KIS_ACCOUNT_TYPE:-paper}"
    assert env_map["KILL_SWITCH"] == "${KILL_SWITCH:-0}"
    assert "DB_URL" in env_map
    assert "postgresql" in env_map["DB_URL"]
    assert "healthcheck" in worker
    volumes = worker["volumes"]
    assert any("/app/data/state" in v for v in volumes)
    assert env_map["KIS_APP_KEY"] == "${KIS_APP_KEY}"
    assert env_map["KIS_APP_SECRET"] == "${KIS_APP_SECRET}"
    assert env_map["KIS_ACCOUNT_NUMBER"] == "${KIS_ACCOUNT_NUMBER}"


def _make_simple_broker(
    *,
    total_value: int = 1_000_000,
    available: int = 1_000_000,
    positions: list[Position] | None = None,
    orders: list[Order] | None = None,
) -> AsyncMock:
    broker = AsyncMock()
    broker.is_paper = True
    broker.get_balance = AsyncMock(
        return_value=Balance(
            total_krw=available, available_krw=available, total_value_krw=total_value
        )
    )
    broker.get_positions = AsyncMock(return_value=list(positions or []))
    broker.get_today_orders = AsyncMock(return_value=list(orders or []))
    broker.get_orderable_cash = AsyncMock(return_value=available)
    return broker


@pytest.mark.asyncio
async def test_dynamic_cci_tuned_universe_midnight_ts_features_and_zero_candidate_no_fallback(
    tmp_path: Path,
) -> None:
    """동적 cci_tuned 자정 키 매칭, CCI 피처 생성, 빈 랭킹 미필터 fallback 차단을 검증한다."""
    from src.executor.live_runner import LiveDailyRunner, LiveRunnerConfig  # noqa: PLC0415
    from src.executor.market_data_feed import LocalCacheMarketDataFeed  # noqa: PLC0415

    defn = strategy_definition_from_dict(
        {
            "strategy_id": "dyn_cci_tuned_l35",
            "strategy_kind": "cci_tuned",
            "universe": {
                "mode": "cci_tuned",
                "min_price": 1000.0,
                "min_adtv20": 1000.0,
                "min_history_bars": 20,
                "exclude_etf": False,
                "exclude_preferred": False,
                "exclude_managed": False,
                "cci_oversold_level": -300.0,
            },
            "cci_tuning": {
                "timing_mode": "multi_cci_sync",
                "cci_fast_period": 9,
                "cci_slow_period": 40,
                "cci_entry": -300.0,
                "cci_confirm": -50.0,
                "cci_slow_min": -20.0,
            },
            "sizing": {"fail_closed_on_missing_adtv": False},
        }
    )
    close_day = date(2023, 5, 2)
    dates = pd.bdate_range("2022-11-01", periods=135)
    filtered = dates[dates.date <= close_day]
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    _make_ohlcv("005930", filtered, drift=0.002, use_index=False).to_pickle(
        cache_dir / "005930.pkl"
    )
    _make_ohlcv("102110", filtered, drift=0.002, use_index=True).to_pickle(
        cache_dir / "102110.pkl"
    )
    feed = LocalCacheMarketDataFeed(cache_dir=cache_dir, symbols=["005930"])
    store = OrderStore(tmp_path / "dyn.db")
    broker = _make_simple_broker()
    adapter = V2StrategyAdapter(
        defn,
        order_store=store,
        bridge=LiveExecutionBridge.from_definition(broker, defn),
        broker=broker,
        account_type_override="paper",
    )
    # 15:45 UTC 타임스탬프에서도 자정 키 캐시와 매칭되며 cci_oversold=-300 조건 미충족 시 0종목
    from trading_engine.features.engine import FeatureEngine  # noqa: PLC0415
    from trading_engine.strategy.universe_selector import SelectorPanelCache  # noqa: PLC0415

    bars = feed.load_daily_bars(as_of=close_day, warmup_bars=120)
    feats = {sym: FeatureEngine().compute(df) for sym, df in bars.items()}
    feat_dict = adapter.build_symbol_feature_dict(
        feats["005930"], close_price=float(bars["005930"]["close"].iloc[-1])
    )
    for key in ("cci_fast", "cci_fast_prev", "cci_fast_recent_min", "cci_slow", "cci_9_prev"):
        assert key in feat_dict
    sel = adapter.select_universe(
        datetime(2023, 5, 2, 15, 45, tzinfo=UTC),
        cache=SelectorPanelCache.from_frames(bars, feats),
    )
    assert sel.stage1_symbols == ["005930"]
    assert sel.ranked_symbols == []

    runner = LiveDailyRunner(
        definition=defn,
        adapter=adapter,
        broker=broker,
        order_store=store,
        data_feed=feed,
        reconciler=Reconciler(broker, store),
        kill_switch=KillSwitch(flag_path=tmp_path / ".halt"),
        breaker=CircuitBreaker(),
        config=LiveRunnerConfig(enable_breadth60=False),
    )
    rep = await runner.run_close_phase(close_day)
    assert rep.status == "OK"
    assert rep.queued_buys == 0


@pytest.mark.asyncio
async def test_rebalance_cadence_non_rebalance_exits_stress_block_and_peak_drawdown(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """리밸런싱 주기, 비리밸런싱 청산, STRESS 신규매수 차단, peak_equity/DD 차단을 검증한다."""
    from src.executor.live_runner import LiveDailyRunner, LiveRunnerConfig  # noqa: PLC0415
    from src.executor.market_data_feed import LocalCacheMarketDataFeed  # noqa: PLC0415
    from src.regime.core_regime import EngineRegime, RegimeSnapshot  # noqa: PLC0415

    defn = strategy_definition_from_dict(
        {
            "strategy_id": "reb_cadence_l35",
            "strategy_kind": "quality_uptrend_rebalance",
            "universe": {
                "mode": "fixed",
                "symbols": ["005930"],
                "min_history_bars": 20,
                "exclude_etf": False,
                "exclude_preferred": False,
                "exclude_managed": False,
            },
            "rebalance": {
                "cadence_bars": 20,
                "allow_non_rebalance_exits": True,
            },
            "exit": {"use_trend_exit": True, "atr_stop_mult": 2.0, "max_stop_loss_pct": 0.05},
            "sizing": {
                "mode": "atr_risk_budget",
                "dd_halt_pct": 0.15,
                "fail_closed_on_missing_adtv": False,
            },
        }
    )
    day1 = date(2023, 5, 2)
    day2 = date(2023, 5, 3)
    dates = pd.bdate_range("2022-11-01", periods=140)
    d_cut = dates[dates.date <= day2]
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    df = _make_ohlcv("005930", d_cut, drift=0.002, use_index=False)
    df.loc[len(df) - 1, ["open", "high", "low", "close"]] = 8_000.0
    df.to_pickle(cache_dir / "005930.pkl")
    _make_ohlcv("102110", d_cut, drift=0.002, use_index=True).to_pickle(
        cache_dir / "102110.pkl"
    )
    feed = LocalCacheMarketDataFeed(cache_dir=cache_dir, symbols=["005930"])
    store = OrderStore(tmp_path / "reb.db")
    store.set_position_meta(PositionMeta("005930", date(2023, 4, 20), "IT", 12_000, 10))
    store.set_runtime_state("last_rebalance_date", day1.isoformat())
    store.set_runtime_state("peak_equity", "1200000")
    broker = _make_simple_broker(
        total_value=950_000,
        available=500_000,
        positions=[Position("005930", "삼성전자", 10, 12_000, 8_000)],
    )
    adapter = V2StrategyAdapter(
        defn,
        order_store=store,
        bridge=LiveExecutionBridge.from_definition(broker, defn),
        broker=broker,
        account_type_override="paper",
    )
    stress_snap = RegimeSnapshot(
        asof=day2,
        state=EngineRegime.STRESS,
        vol_scalar=0.8,
        max_gross_exposure=0.4,
        allow_new_entry=False,
        allow_scale_in=False,
        forced_reduce_pct=0.0,
        hv20_ann=0.22,
        hv_ratio=1.35,
        kaufman_er=0.2,
        breadth_60=0.25,
    )
    monkeypatch.setattr(
        adapter, "evaluate_regime_snapshot", lambda *_a, **_kw: stress_snap
    )
    runner = LiveDailyRunner(
        definition=defn,
        adapter=adapter,
        broker=broker,
        order_store=store,
        data_feed=feed,
        reconciler=Reconciler(broker, store),
        kill_switch=KillSwitch(flag_path=tmp_path / ".halt"),
        breaker=CircuitBreaker(),
        config=LiveRunnerConfig(enable_breadth60=False),
    )
    rep = await runner.run_close_phase(day2)
    assert rep.status == "OK"
    assert rep.queued_buys == 0
    assert rep.queued_sells == 1
    assert store.get_runtime_state("last_rebalance_date") == day1.isoformat()


@pytest.mark.asyncio
async def test_delayed_fill_catchup_sync_fill_date_entry_and_clean_reconcile(
    tmp_path: Path,
) -> None:
    """장중 지연 체결 catch-up 동기화, 체결일(D+1) 기록, gap_emergency_stop 락아웃을 검증."""
    from trading_engine.strategy_def.loader import is_stop_lockout_reason  # noqa: PLC0415

    from src.executor.live_runner import LiveDailyRunner, LiveRunnerConfig  # noqa: PLC0415
    from src.executor.market_data_feed import LocalCacheMarketDataFeed  # noqa: PLC0415

    assert is_stop_lockout_reason("gap_emergency_stop: open=9000<=stop=9200.00") is True

    defn = _make_defn(gap_stop=0.08, max_gap=0.05)
    store = OrderStore(tmp_path / "delay.db")
    open_day = date(2023, 5, 3)
    signal_day = date(2023, 5, 2)
    dates = pd.bdate_range("2022-11-01", periods=140)
    d_cut = dates[dates.date <= open_day]
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    _make_ohlcv("005930", d_cut, drift=0.002, use_index=False).to_pickle(cache_dir / "005930.pkl")
    _make_ohlcv("102110", d_cut, drift=0.002, use_index=True).to_pickle(cache_dir / "102110.pkl")
    feed = LocalCacheMarketDataFeed(cache_dir=cache_dir, symbols=["005930"])

    broker = _make_simple_broker(total_value=1_000_000, available=900_000, positions=[])
    broker.place_buy_order = AsyncMock(
        return_value=OrderResult(
            "KIS-DELAY-1", "005930", OrderSide.BUY, 10, 10_050, OrderStatusKind.PENDING
        )
    )
    adapter = V2StrategyAdapter(
        defn,
        order_store=store,
        bridge=LiveExecutionBridge.from_definition(broker, defn),
        broker=broker,
        account_type_override="paper",
    )
    buy_dec = AdapterDecision(
        symbol="005930",
        as_of=signal_day,
        action=SignalAction.BUY,
        reason="entry",
        market_state=MarketState.TREND_UP,
        intent=OrderIntent("int-delay-1", "005930", Side.BUY, Decimal("10")),
        reference_price=Decimal("10000"),
        sector="IT",
        entry_atr_pct=0.03,
    )
    # 09:00 초기 제출 시 PENDING 잔류
    await adapter.submit_decision(
        buy_dec, ts=datetime(2023, 5, 3, 9, 0, tzinfo=UTC), sync_fill=False
    )
    assert store.get_position_meta("005930") is None

    # 장중 체결 완료 반영 -> 15:45 run_close_phase에서 catch-up 후 reconcile clean
    broker.get_today_orders = AsyncMock(
        return_value=[
            Order(
                "KIS-DELAY-1", "005930", OrderSide.BUY, 10, 10_050,
                filled_quantity=10, status=OrderStatusKind.FILLED,
            )
        ]
    )
    broker.get_positions = AsyncMock(
        return_value=[Position("005930", "삼성전자", 10, 10_050, 10_100)]
    )
    runner = LiveDailyRunner(
        definition=defn,
        adapter=adapter,
        broker=broker,
        order_store=store,
        data_feed=feed,
        reconciler=Reconciler(broker, store),
        kill_switch=KillSwitch(flag_path=tmp_path / ".halt"),
        breaker=CircuitBreaker(),
        config=LiveRunnerConfig(enable_breadth60=False),
    )
    rep = await runner.run_close_phase(open_day)
    assert rep.status == "OK"
    assert rep.reconcile_allow_new_buy is True
    meta = store.get_position_meta("005930")
    assert meta is not None
    assert meta.entry_date == open_day
    assert meta.sector == "IT"
    assert meta.entry_atr_pct == pytest.approx(0.03)


@pytest.mark.asyncio
async def test_circuit_breaker_daily_total_trip_rollover_and_tp1_emergency_sell_idempotency(
    tmp_path: Path,
) -> None:
    """CircuitBreaker 자동 발동·익일 롤오버 및 TP1 후 비상 손절 멱등성 면제를 검증한다."""
    from src.executor.idempotency import IdempotencyGuard  # noqa: PLC0415
    from src.executor.live_runner import LiveDailyRunner, LiveRunnerConfig  # noqa: PLC0415
    from src.executor.market_data_feed import LocalCacheMarketDataFeed  # noqa: PLC0415

    defn = _make_defn(gap_stop=0.08, max_gap=0.05)
    store = OrderStore(tmp_path / "cb.db")
    cb = CircuitBreaker(state_path=tmp_path / "cb.json")
    idem = IdempotencyGuard(db_path=tmp_path / "idem.db", fail_closed=True)
    broker = _make_simple_broker(total_value=1_000_000, available=1_000_000)
    sell_seq = 0

    async def _sell(code: str, qty: int, price: int | None = None) -> OrderResult:
        nonlocal sell_seq
        sell_seq += 1
        return OrderResult(f"S{sell_seq}", code, OrderSide.SELL, qty, price, OrderStatusKind.FILLED)

    broker.place_sell_order = AsyncMock(side_effect=_sell)
    adapter = V2StrategyAdapter(
        defn,
        order_store=store,
        bridge=LiveExecutionBridge.from_definition(broker, defn),
        broker=broker,
        account_type_override="paper",
        breaker=cb,
        idempotency=idem,
    )
    feed = LocalCacheMarketDataFeed(cache_dir=tmp_path / "empty", symbols=[])
    runner = LiveDailyRunner(
        definition=defn,
        adapter=adapter,
        broker=broker,
        order_store=store,
        data_feed=feed,
        reconciler=Reconciler(broker, store),
        kill_switch=KillSwitch(flag_path=tmp_path / ".halt"),
        breaker=cb,
        config=LiveRunnerConfig(enable_breadth60=False),
    )

    # 1. 초기 자본 100만원 -> 당일 손실 한도(-5%) 초과 시 DAILY_LOSS_LIMIT 발동
    day1 = date(2023, 5, 2)
    day2 = date(2023, 5, 3)
    await runner.run_open_phase(day1)
    assert cb.triggered is False
    broker.get_balance = AsyncMock(
        return_value=Balance(total_krw=955_000, available_krw=955_000, total_value_krw=955_000)
    )
    store.set_runtime_state("daily_start_capital", "1050000")
    store.set_runtime_state("daily_start_date", day1.isoformat())
    await runner.run_open_phase(day1)
    assert cb.triggered is True
    assert cb.last_reason == HaltingReason.DAILY_LOSS_LIMIT
    # 익일 롤오버 시 Tier 1 자동 해제
    await runner.run_open_phase(day2)
    assert cb.triggered is False

    # 2. 같은 날 TP1 부분 매도 이후 gap_emergency_stop SELL 멱등성 면제 확인
    store.set_position_meta(PositionMeta("005930", date(2023, 4, 20), "IT", 10_000, 10))
    tp1_dec = AdapterDecision(
        symbol="005930",
        as_of=day2,
        action=SignalAction.SELL,
        reason="profit_tp1_partial: pnl=9.0%",
        market_state=MarketState.TREND_UP,
        intent=OrderIntent("tp1-1", "005930", Side.SELL, Decimal("5")),
        sell_ratio=0.5,
        is_tp1_partial=True,
        reference_price=Decimal("10900"),
    )
    em_dec = AdapterDecision(
        symbol="005930",
        as_of=day2,
        action=SignalAction.SELL,
        reason="gap_emergency_stop: open=9000<=stop=9200.00",
        market_state=MarketState.TREND_UP,
        intent=OrderIntent("em-1", "005930", Side.SELL, Decimal("5")),
        triggers_stop_lockout=True,
        reference_price=Decimal("9000"),
    )
    out1 = await adapter.submit_decision(tp1_dec, ts=datetime(2023, 5, 3, 9, 0, tzinfo=UTC))
    out2 = await adapter.submit_decision(em_dec, ts=datetime(2023, 5, 3, 9, 1, tzinfo=UTC))
    assert out1 is not None and out1.status == LiveOrderStatus.FILLED
    assert out2 is not None and out2.status == LiveOrderStatus.FILLED


@pytest.mark.asyncio
async def test_stop_reprice_rejected_marks_cancelled_and_halted_held_does_not_freeze_close(
    tmp_path: Path,
) -> None:
    """재호가 거부 시 원 주문 CANCELLED 확정 및 보유 1종목 거래정지 격리를 검증한다."""
    from src.executor.live_runner import LiveDailyRunner, LiveRunnerConfig  # noqa: PLC0415
    from src.executor.market_data_feed import LocalCacheMarketDataFeed  # noqa: PLC0415
    from src.executor.order_store import StoredOrderState  # noqa: PLC0415

    defn = _make_defn(gap_stop=0.08, max_gap=0.05)
    store = OrderStore(tmp_path / "rej.db")
    store.set_position_meta(PositionMeta("005930", date(2023, 4, 20), "IT", 10_000, 10))
    store.create_order(
        order_id="KIS-SL-REJ",
        code="005930",
        side=OrderSide.SELL,
        quantity=10,
        price=9_500,
        state=StoredOrderState.SUBMITTED,
    )
    broker = _make_simple_broker(
        total_value=1_000_000,
        available=800_000,
        orders=[
            Order(
                "KIS-SL-REJ", "005930", OrderSide.SELL, 10, 9_500,
                filled_quantity=0, status=OrderStatusKind.PENDING,
            )
        ],
    )
    broker.cancel_order = AsyncMock(return_value=True)
    broker.place_sell_order = AsyncMock(
        return_value=OrderResult(
            "", "005930", OrderSide.SELL, 10, 9_450, OrderStatusKind.REJECTED, "rejected"
        )
    )
    adapter = V2StrategyAdapter(
        defn,
        order_store=store,
        bridge=LiveExecutionBridge.from_definition(broker, defn),
        broker=broker,
        account_type_override="paper",
    )
    sl_dec = AdapterDecision(
        symbol="005930",
        as_of=date(2023, 5, 2),
        action=SignalAction.SELL,
        reason="atr_stop: pnl=-6.0%",
        market_state=MarketState.TREND_UP,
        intent=OrderIntent("sl-rej-int", "005930", Side.SELL, Decimal("10")),
        triggers_stop_lockout=True,
        reference_price=Decimal("9500"),
    )
    await adapter.sync_and_finalize_order(
        sl_dec,
        order_id="KIS-SL-REJ",
        submitted_qty=10,
        limit_price=9_500,
        poll_attempts=1,
        enable_stop_reprice=True,
        ts=datetime(2023, 5, 2, 9, 0, tzinfo=UTC),
    )
    orig = store.get_order("KIS-SL-REJ")
    assert orig is not None and orig.state == StoredOrderState.CANCELLED

    # 보유 종목 중 000660이 거래정지(0원 봉)여도 005930 정상 평가 완료
    close_day = date(2023, 5, 2)
    dates = pd.bdate_range("2022-11-01", periods=135)
    filtered = dates[dates.date <= close_day]
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    _make_ohlcv("005930", filtered, drift=0.002, use_index=False).to_pickle(
        cache_dir / "005930.pkl"
    )
    halted_df = _make_ohlcv("000660", filtered, drift=0.002, use_index=False)
    halted_df.loc[len(halted_df) - 1, ["open", "high", "low", "close"]] = 0.0
    halted_df.to_pickle(cache_dir / "000660.pkl")
    _make_ohlcv("102110", filtered, drift=0.002, use_index=True).to_pickle(
        cache_dir / "102110.pkl"
    )
    store.set_position_meta(PositionMeta("000660", date(2023, 4, 20), "IT", 10_000, 5))
    broker.get_positions = AsyncMock(
        return_value=[
            Position("005930", "삼성전자", 10, 10_000, 10_100),
            Position("000660", "SK하이닉스", 5, 10_000, 10_000),
        ]
    )
    store.set_position_meta(PositionMeta("005930", date(2023, 4, 20), "IT", 10_000, 10))
    runner = LiveDailyRunner(
        definition=defn,
        adapter=adapter,
        broker=broker,
        order_store=store,
        data_feed=LocalCacheMarketDataFeed(cache_dir=cache_dir, symbols=["005930", "000660"]),
        reconciler=Reconciler(broker, store),
        kill_switch=KillSwitch(flag_path=tmp_path / ".halt"),
        breaker=CircuitBreaker(),
        config=LiveRunnerConfig(enable_breadth60=False),
    )
    rep = await runner.run_close_phase(close_day)
    assert rep.status == "OK"


@pytest.mark.asyncio
async def test_daemon_step_retries_on_stale_and_survives_exception(tmp_path: Path) -> None:
    """_daemon_tick은 예외 격리·알림, 300초 쿨다운 재시도, OK 시 영속 마킹을 보장한다."""
    from scripts.run_live_trading import KST, _daemon_tick  # noqa: PLC0415
    from src.executor.live_runner import ClosePhaseReport  # noqa: PLC0415

    store = OrderStore(tmp_path / "daemon.db")
    notes: list[str] = []
    close_runner = AsyncMock()
    t1 = datetime(2023, 5, 2, 16, 36, 0, tzinfo=KST)
    t1_cd = datetime(2023, 5, 2, 16, 37, 0, tzinfo=KST)
    t2 = datetime(2023, 5, 2, 16, 41, 5, tzinfo=KST)
    t2_cd = datetime(2023, 5, 2, 16, 42, 5, tzinfo=KST)
    t3 = datetime(2023, 5, 2, 16, 46, 10, tzinfo=KST)
    t3_done = datetime(2023, 5, 2, 16, 47, 10, tzinfo=KST)

    close_runner.run_close_phase = AsyncMock(side_effect=RuntimeError("boom"))
    await _daemon_tick(close_runner, store, lambda m: notes.append(m) or True, t1)
    await _daemon_tick(close_runner, store, lambda m: notes.append(m) or True, t1_cd)
    assert close_runner.run_close_phase.call_count == 1
    assert store.get_runtime_state("daemon_last_close_date") is None
    assert any("DAEMON ERROR" in n for n in notes)

    close_runner.run_close_phase = AsyncMock(
        return_value=ClosePhaseReport(as_of=date(2023, 5, 2), status="HALTED_STALE_DATA")
    )
    await _daemon_tick(close_runner, store, lambda m: notes.append(m) or True, t2)
    await _daemon_tick(close_runner, store, lambda m: notes.append(m) or True, t2_cd)
    assert close_runner.run_close_phase.call_count == 1
    assert store.get_runtime_state("daemon_last_close_date") is None

    close_runner.run_close_phase = AsyncMock(
        return_value=ClosePhaseReport(as_of=date(2023, 5, 2), status="OK")
    )
    await _daemon_tick(close_runner, store, lambda m: notes.append(m) or True, t3)
    assert store.get_runtime_state("daemon_last_close_date") == "2023-05-02"
    call_count_before = close_runner.run_close_phase.call_count
    await _daemon_tick(close_runner, store, lambda m: notes.append(m) or True, t3_done)
    assert close_runner.run_close_phase.call_count == call_count_before


def test_paper_vts_v2_config_and_cli_gate_token_unification(tmp_path: Path) -> None:
    """모의투자 전용 전략 JSON, VTS 게이트/토큰 통일 및 httpx 로그 차단을 검증한다."""
    from trading_engine.strategy_def.loader import load_strategy_definition  # noqa: PLC0415

    from scripts.run_live_trading import (  # noqa: PLC0415
        _configure_logging,
        _resolve_kis_runtime,
    )

    cfg_path = _REPO_ROOT / "trading_engine" / "configs" / "strategies" / "paper_vts_v2.json"
    assert cfg_path.exists()
    defn = load_strategy_definition(cfg_path)
    assert defn.exit.use_trend_exit is True
    assert defn.execution.round_to_krx_tick is True
    assert defn.sizing.gap_emergency_stop_pct is not None
    assert defn.sizing.max_open_gap_pct is not None

    p_gate, p_tok, p_int = _resolve_kis_runtime("paper", tmp_path)
    assert p_gate == tmp_path / "kis_vts_exec_gate.json"
    assert p_tok == tmp_path / "kis_vts_token.json"
    assert p_int >= 1.1  # noqa: PLR2004

    r_gate, r_tok, r_int = _resolve_kis_runtime("real", tmp_path)
    assert r_gate == tmp_path / "kis_exec_gate.json"
    assert r_tok == tmp_path / "kis_token.json"
    assert r_int == 0.35  # noqa: PLR2004

    _configure_logging()
    assert logging.getLogger("httpx").level >= logging.WARNING


@pytest.mark.asyncio
async def test_daemon_tick_runs_intraday_sync_and_throttles(tmp_path: Path) -> None:
    """장중(09:10~15:45) _daemon_tick이 15분 간격으로 sync_intraday_orders를 실행한다."""
    from scripts.run_live_trading import KST, _daemon_tick  # noqa: PLC0415

    store = OrderStore(tmp_path / "intraday.db")
    runner = AsyncMock()
    runner.sync_intraday_orders = AsyncMock(return_value=1)

    t1 = datetime(2023, 5, 2, 10, 0, tzinfo=KST)
    t2 = datetime(2023, 5, 2, 10, 5, tzinfo=KST)
    t3 = datetime(2023, 5, 2, 10, 20, tzinfo=KST)

    await _daemon_tick(runner, store, lambda _m: True, t1)
    assert runner.sync_intraday_orders.call_count == 1

    await _daemon_tick(runner, store, lambda _m: True, t2)
    assert runner.sync_intraday_orders.call_count == 1

    expected_sync_calls = 2
    await _daemon_tick(runner, store, lambda _m: True, t3)
    assert runner.sync_intraday_orders.call_count == expected_sync_calls


def test_breadth60_excludes_benchmark_symbol() -> None:
    """_compute_causal_breadth60는 벤치마크(102110)를 제외해 순수 주식 시장 폭만 계산한다."""
    from src.executor.live_runner import _compute_causal_breadth60  # noqa: PLC0415

    dates = pd.bdate_range("2023-01-02", periods=70)
    stock_df = _make_ohlcv("005930", dates, drift=0.005, use_index=False)
    bench_df = _make_ohlcv("102110", dates, drift=-0.005, use_index=False)
    cal = pd.DatetimeIndex(dates)
    bars = {"005930": stock_df, "102110": bench_df}
    b60 = _compute_causal_breadth60(
        bars, cal, ma_window=60, exclude_symbols={"102110"}
    )
    assert float(b60.iloc[-1]) == pytest.approx(1.0)


def test_refresh_ohlcv_cache_helpers_and_atomic_write(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """직전 거래일 상한, 중복 제거 병합, 원자 저장, 손상 파일 경고 로깅을 검증한다."""
    from scripts.refresh_ohlcv_cache import (  # noqa: PLC0415
        KST,
        _default_end_date,
        _load_existing_and_start,
        _merge_ohlcv,
        _write_frame_atomic,
    )

    # 월요일(2023-05-08) 15:10 KST -> 어린이날(05-05 금) 제외한 직전 거래일 목요일(05-04)
    mon_early = datetime(2023, 5, 8, 15, 10, tzinfo=KST)
    assert _default_end_date(mon_early) == date(2023, 5, 4)
    # 정상 거래일 15:45 KST -> 당일
    tue_late = datetime(2023, 5, 9, 15, 45, tzinfo=KST)
    assert _default_end_date(tue_late) == date(2023, 5, 9)

    d1 = pd.bdate_range("2023-05-01", periods=3)
    d2 = pd.bdate_range("2023-05-02", periods=3)
    f1 = _make_ohlcv("005930", d1, use_index=True)
    f2 = _make_ohlcv("005930", d2, base=11_000.0, use_index=True)
    merged = _merge_ohlcv(f1, f2)
    assert len(merged) == 4  # noqa: PLR2004
    assert float(merged.loc[d2[-1], "close"]) == pytest.approx(float(f2.loc[d2[-1], "close"]))

    out_path = tmp_path / "005930.pkl"
    _write_frame_atomic(merged, out_path)
    assert out_path.exists()
    assert list(tmp_path.glob("*.tmp")) == []

    bad_path = tmp_path / "bad.pkl"
    bad_path.write_bytes(b"corrupt")
    with caplog.at_level(logging.WARNING):
        loaded, _start = _load_existing_and_start(bad_path)
    assert loaded is None
    assert "bad.pkl" in caplog.text


def test_paper_vts_v2_no_dead_defer_tp1_latch() -> None:
    """tp1_sell_ratio 미설정 시 defer_tp1_latch가 False로 정합 유지된다."""
    from trading_engine.strategy_def.loader import load_strategy_definition  # noqa: PLC0415

    cfg_path = _REPO_ROOT / "trading_engine" / "configs" / "strategies" / "paper_vts_v2.json"
    defn = load_strategy_definition(cfg_path)
    assert defn.exit.tp1_sell_ratio is None
    assert defn.exit.defer_tp1_latch is False


@pytest.mark.asyncio
async def test_daemon_tick_skips_intraday_sync_on_weekend_and_runs_auto_refresh(
    tmp_path: Path,
) -> None:
    """주말 장중 sync 생략 및 16:20~16:35 자동 일봉 갱신 훅 동작을 검증한다."""
    from scripts.run_live_trading import KST, _daemon_tick  # noqa: PLC0415

    store = OrderStore(tmp_path / "wknd.db")
    runner = AsyncMock()
    runner.sync_intraday_orders = AsyncMock(return_value=0)
    sat = datetime(2023, 5, 6, 11, 0, tzinfo=KST)
    await _daemon_tick(runner, store, lambda _m: True, sat)
    assert runner.sync_intraday_orders.call_count == 0
    assert store.get_runtime_state("daemon_last_sync_ts") is None

    refresh_calls: list[date] = []

    async def _fake_refresh(d: date) -> bool:
        refresh_calls.append(d)
        return True

    # collector 15:45 KST 이전/수집 중 창(15:50)에는 sync/refresh/close 미실행
    tue_wait = datetime(2023, 5, 9, 15, 50, tzinfo=KST)
    await _daemon_tick(runner, store, lambda _m: True, tue_wait, refresh_fn=_fake_refresh)
    assert runner.sync_intraday_orders.call_count == 0
    assert refresh_calls == []
    assert runner.run_close_phase.call_count == 0

    tue_ref = datetime(2023, 5, 9, 16, 21, tzinfo=KST)
    await _daemon_tick(runner, store, lambda _m: True, tue_ref, refresh_fn=_fake_refresh)
    assert refresh_calls == [date(2023, 5, 9)]
    # 같은 날 중복 호출 방지
    await _daemon_tick(runner, store, lambda _m: True, tue_ref, refresh_fn=_fake_refresh)
    assert refresh_calls == [date(2023, 5, 9)]


def test_market_data_feed_converts_utc_timestamps_to_kst_date() -> None:
    """UTC tz-aware 시각(전일 15:00Z)을 KST 자정 naive 날짜로 변환해야 한다."""
    from src.executor.market_data_feed import _normalize_ohlcv  # noqa: PLC0415

    idx = pd.DatetimeIndex(["2026-12-27 15:00:00+00:00", "2026-12-28 15:00:00+00:00"])
    raw = pd.DataFrame(
        {
            "open": [100.0, 101.0],
            "high": [102.0, 103.0],
            "low": [99.0, 100.0],
            "close": [101.0, 102.0],
            "volume": [1000.0, 1200.0],
        },
        index=idx,
    )
    norm = _normalize_ohlcv(raw, "005930")
    assert [pd.Timestamp(t).date() for t in norm["timestamp"]] == [
        date(2026, 12, 28),
        date(2026, 12, 29),
    ]
    assert norm["timestamp"].dt.tz is None


@pytest.mark.asyncio
async def test_refresh_ohlcv_cache_falls_back_to_ohlcv_db_on_pykrx_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """pykrx 실패 시 fallback_to_ohlcv_db=True면 OHLCV_DB fetcher로 폴백 저장한다."""
    import json  # noqa: PLC0415

    from scripts import refresh_ohlcv_cache as mod  # noqa: PLC0415

    async def _noop_acquire() -> None:
        return None

    def _boom_pykrx(_sym: str, _start: date, _end: date) -> pd.DataFrame:
        raise RuntimeError("pykrx down")

    fallback_df = _make_ohlcv("102110", pd.bdate_range("2026-12-24", periods=3), use_index=True)
    db_calls: list[str] = []

    def _fake_db(sym: str, _start: date, _end: date) -> pd.DataFrame:
        db_calls.append(sym)
        return fallback_df

    monkeypatch.setattr(mod.KRX_GATE, "acquire", _noop_acquire)
    monkeypatch.setattr(mod, "_fetch_pykrx_sync", _boom_pykrx)

    cache_dir = tmp_path / "cache"
    manifest_path = tmp_path / "manifest.json"
    ok = await mod.refresh_ohlcv_cache(
        cache_dir,
        benchmark="102110",
        end_date=date(2026, 12, 28),
        manifest_path=manifest_path,
        fallback_to_ohlcv_db=True,
        db_fetcher=_fake_db,
    )
    assert ok is True
    assert db_calls == ["102110"]
    assert (cache_dir / "102110.pkl").exists()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["fallback_used_count"] == 1
    assert manifest["symbols"]["102110"]["source"] == "ohlcv-db"


@pytest.mark.asyncio
async def test_refresh_ohlcv_cache_ohlcv_db_empty_fallback_still_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """pykrx 실패 후 OHLCV_DB 폴백도 빈 프레임이면 실패(fail-closed) 처리한다."""
    import json  # noqa: PLC0415

    from scripts import refresh_ohlcv_cache as mod  # noqa: PLC0415

    async def _noop_acquire() -> None:
        return None

    def _boom_pykrx(_sym: str, _start: date, _end: date) -> pd.DataFrame:
        raise RuntimeError("pykrx down")

    monkeypatch.setattr(mod.KRX_GATE, "acquire", _noop_acquire)
    monkeypatch.setattr(mod, "_fetch_pykrx_sync", _boom_pykrx)

    manifest_path = tmp_path / "manifest.json"
    ok = await mod.refresh_ohlcv_cache(
        tmp_path / "cache",
        benchmark="102110",
        end_date=date(2026, 12, 28),
        manifest_path=manifest_path,
        fallback_to_ohlcv_db=True,
        db_fetcher=lambda _s, _st, _en: pd.DataFrame(),
    )
    assert ok is False
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["failed_symbols"] == ["102110"]
    assert manifest["fallback_used_count"] == 0


def test_refresh_ohlcv_cache_sql_query_filters_unfinalized_intraday_bars() -> None:
    """finalized_only=True 쿼리는 KST 15:35 이전 장중 미확정 봉을 차단해야 한다."""
    from scripts.refresh_ohlcv_cache import _build_ohlcv_db_query  # noqa: PLC0415

    q_final, params_final = _build_ohlcv_db_query(
        "102110",
        date(2026, 12, 20),
        date(2026, 12, 28),
        finalized_only=True,
    )
    assert "stock:krx:102110@Asia/Seoul" in params_final
    assert "15 hours 35 minutes" in q_final
    assert "fetched_at" in q_final

    q_all, _params_all = _build_ohlcv_db_query(
        "102110",
        date(2026, 12, 20),
        date(2026, 12, 28),
        finalized_only=False,
    )
    assert "15 hours 35 minutes" not in q_all


@pytest.mark.asyncio
async def test_refresh_ohlcv_cache_skips_halted_symbol_without_failing(
    tmp_path: Path,
) -> None:
    """기존 캐시 최신 봉이 거래정지(open=0, volume=0)이고 DB 응답이 비면 실패에서 제외한다."""
    import json  # noqa: PLC0415

    from scripts import refresh_ohlcv_cache as mod  # noqa: PLC0415

    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    halted = pd.DataFrame(
        {
            "open": [1000.0, 0.0],
            "high": [1010.0, 0.0],
            "low": [990.0, 0.0],
            "close": [1000.0, 1000.0],
            "volume": [100.0, 0.0],
        },
        index=pd.DatetimeIndex(["2026-12-11", "2026-12-28"]),
    )
    halted.to_pickle(cache_dir / "020560.pkl")
    bench = _make_ohlcv("102110", pd.bdate_range("2026-12-24", periods=4), use_index=True)

    def _fake_db(sym: str, _st: date, _en: date) -> pd.DataFrame:
        return pd.DataFrame() if sym == "020560" else bench

    manifest_path = tmp_path / "manifest.json"
    ok = await mod.refresh_ohlcv_cache(
        cache_dir,
        benchmark="102110",
        end_date=date(2026, 12, 29),
        manifest_path=manifest_path,
        source="ohlcv-db",
        db_fetcher=_fake_db,
    )
    assert ok is True
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["failed_symbols"] == []
    assert manifest["skipped_halted"] == ["020560"]


@pytest.mark.asyncio
async def test_refresh_ohlcv_cache_skips_explicit_halted_symbols(
    tmp_path: Path,
) -> None:
    """명시적 halted_symbols 지정 시 초기 DB 조회에서도 정체·누락 실패에서 제외한다."""
    import json  # noqa: PLC0415

    from scripts import refresh_ohlcv_cache as mod  # noqa: PLC0415

    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    pd.DataFrame(
        {
            "open": [1000.0],
            "high": [1010.0],
            "low": [990.0],
            "close": [1000.0],
            "volume": [100.0],
        },
        index=pd.DatetimeIndex(["2026-12-11"]),
    ).to_pickle(cache_dir / "020560.pkl")
    bench = _make_ohlcv("102110", pd.bdate_range("2026-12-24", periods=4), use_index=True)

    called: list[str] = []

    def _fake_db(sym: str, _st: date, _en: date) -> pd.DataFrame:
        called.append(sym)
        return bench

    manifest_path = tmp_path / "manifest.json"
    ok = await mod.refresh_ohlcv_cache(
        cache_dir,
        benchmark="102110",
        end_date=date(2026, 12, 29),
        manifest_path=manifest_path,
        source="ohlcv-db",
        halted_symbols=frozenset({"020560"}),
        db_fetcher=_fake_db,
    )
    assert ok is True
    assert "020560" not in called
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["failed_symbols"] == []
    assert manifest["skipped_halted"] == ["020560"]


def test_krx_calendar_ssot_shared_with_v2_adapter_and_handles_sep28() -> None:
    """v2_strategy_adapter와 trading_calendar가 단일 KrxCalendar SSOT(보정 포함)를 공유한다."""
    import sys  # noqa: PLC0415

    from trading_engine.krx_calendar import (  # noqa: PLC0415
        EXTRA_HOLIDAYS,
        TEMP_HOLIDAYS,
    )

    from src.executor.v2_strategy_adapter import (  # noqa: PLC0415
        _add_krx_trading_days,
        is_krx_trading_day,
    )

    scripts_dir = str(_REPO_ROOT / "trading_engine" / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import trading_calendar  # noqa: PLC0415

    assert trading_calendar.TEMP_HOLIDAYS is TEMP_HOLIDAYS
    assert trading_calendar.EXTRA_HOLIDAYS is EXTRA_HOLIDAYS
    assert is_krx_trading_day(date(2026, 9, 28)) is True
    assert trading_calendar.is_trading_day(date(2026, 9, 28)) is True
    assert _add_krx_trading_days(date(2026, 9, 25), 1) == date(2026, 9, 28)
    assert is_krx_trading_day(date(2016, 1, 1)) is False
    assert is_krx_trading_day(date(2035, 1, 2)) is True

    EXTRA_HOLIDAYS.add(date(2026, 9, 28))
    try:
        assert is_krx_trading_day(date(2026, 9, 28)) is False
        assert trading_calendar.is_trading_day(date(2026, 9, 28)) is False
    finally:
        EXTRA_HOLIDAYS.discard(date(2026, 9, 28))
    assert is_krx_trading_day(date(2026, 9, 28)) is True


@pytest.mark.asyncio
async def test_close_phase_reuses_balance_and_positions_in_reconcile(tmp_path: Path) -> None:
    """run_close_phase는 잔고·포지션을 1회만 조회해 reconciler.reconcile에 전달한다."""
    from src.executor.live_runner import LiveDailyRunner  # noqa: PLC0415

    close_day = date(2023, 5, 2)
    runner_obj, _store, _cb, _call_log, _notes = _build_runner_env(tmp_path, close_day)
    assert isinstance(runner_obj, LiveDailyRunner)
    broker = runner_obj._broker  # noqa: SLF001
    rep = await runner_obj.run_close_phase(close_day)
    assert rep.status == "OK"
    assert broker.get_balance.await_count == 1
    assert broker.get_positions.await_count == 1


@pytest.mark.asyncio
async def test_sell_limit_price_clamped_to_lower_limit(tmp_path: Path) -> None:
    """SELL 지정가는 하한가(7,000원) 아래로 내려가지 않아야 한다."""
    from trading_engine.execution.live_bridge import compute_limit_price  # noqa: PLC0415

    assert (
        compute_limit_price(
            Decimal("7000"),
            Side.SELL,
            slippage_cap_pct=Decimal("0.005"),
            min_price=7_000,
        )
        == 7_000  # noqa: PLR2004
    )

    defn = _make_defn(gap_stop=0.08, max_gap=0.05)
    store = OrderStore(tmp_path / "sell_clamp.db")
    store.set_position_meta(PositionMeta("005930", date(2023, 4, 20), "IT", 10_000, 10))
    broker = AsyncMock()
    broker.is_paper = True
    placed_prices: list[int | None] = []

    async def _sell(code: str, qty: int, price: int | None = None) -> OrderResult:
        placed_prices.append(price)
        return OrderResult("s-low", code, OrderSide.SELL, qty, price, OrderStatusKind.FILLED)

    broker.place_sell_order = AsyncMock(side_effect=_sell)
    bridge = LiveExecutionBridge.from_definition(broker, defn)
    adapter = V2StrategyAdapter(
        defn,
        order_store=store,
        bridge=bridge,
        broker=broker,
        account_type_override="paper",
    )
    sell_dec = AdapterDecision(
        symbol="005930",
        as_of=date(2023, 5, 2),
        action=SignalAction.SELL,
        reason="gap_emergency_stop",
        market_state=MarketState.TREND_DOWN,
        intent=OrderIntent("em-1", "005930", Side.SELL, Decimal("10")),
        reference_price=Decimal("7000"),
        triggers_stop_lockout=True,
    )
    adj, warn = adapter.adjust_decision_for_open_quote(
        sell_dec, Quote("005930", 7_000, 7_000, 10_000, 13_000, 7_000, 100)
    )
    assert adj is not None and warn == "limit_down_warning"
    out = await adapter.submit_decision(adj, ts=datetime(2023, 5, 2, 9, 0, tzinfo=UTC))
    assert out is not None and out.limit_price == 7_000  # noqa: PLR2004
    assert placed_prices == [7_000]


@pytest.mark.asyncio
async def test_finalize_stop_reprice_tracks_intermediate_partial_and_rejected(
    tmp_path: Path,
) -> None:
    """O0 -> O1(부분체결 3주) -> O2(거절) 시 중간 부분체결을 반영하고 O1을 CANCELLED로 마감."""
    defn = _make_defn(gap_stop=0.08, max_gap=0.05)
    store = OrderStore(tmp_path / "reprice_multi.db")
    store.set_position_meta(PositionMeta("005930", date(2023, 4, 20), "IT", 10_000, 10))
    store.create_order(
        order_id="o0",
        code="005930",
        side=OrderSide.SELL,
        quantity=10,
        price=7_080,
        state=StoredOrderState.SUBMITTED,
        meta={"reason": "atr_stop", "triggers_stop_lockout": True, "as_of": "2023-05-02"},
    )
    orders_map = {
        "o0": Order("o0", "005930", OrderSide.SELL, 10, 7_080, 0, OrderStatusKind.PENDING),
    }
    seq = 0

    async def _cancel(oid: str) -> bool:
        old = orders_map[oid]
        orders_map[oid] = Order(
            old.order_id,
            old.code,
            old.side,
            old.quantity,
            old.price,
            old.filled_quantity,
            OrderStatusKind.CANCELLED,
        )
        return True

    async def _sell(code: str, qty: int, price: int | None = None) -> OrderResult:
        nonlocal seq
        seq += 1
        oid = f"o{seq}"
        if seq == 1:
            orders_map[oid] = Order(
                oid, code, OrderSide.SELL, qty, price, 3, OrderStatusKind.PARTIAL
            )
            return OrderResult(oid, code, OrderSide.SELL, qty, price, OrderStatusKind.PARTIAL)
        return OrderResult(oid, code, OrderSide.SELL, qty, price, OrderStatusKind.REJECTED)

    broker = AsyncMock()
    broker.is_paper = True
    broker.get_today_orders = AsyncMock(side_effect=lambda: list(orders_map.values()))
    broker.cancel_order = AsyncMock(side_effect=_cancel)
    broker.place_sell_order = AsyncMock(side_effect=_sell)

    adapter = V2StrategyAdapter(
        defn,
        order_store=store,
        bridge=LiveExecutionBridge.from_definition(broker, defn),
        broker=broker,
        account_type_override="paper",
    )
    dec = AdapterDecision(
        symbol="005930",
        as_of=date(2023, 5, 2),
        action=SignalAction.SELL,
        reason="atr_stop",
        market_state=MarketState.TREND_DOWN,
        intent=OrderIntent("o0", "005930", Side.SELL, Decimal("10")),
        reference_price=Decimal("7080"),
        triggers_stop_lockout=True,
        lower_limit=7_000,
    )
    _fid, st, _px = await adapter._finalize_stop_reprice(  # noqa: SLF001
        decision=dec,
        side=Side.SELL,
        cur_order_id="o0",
        submitted_qty=10,
        cur_filled=0,
        cur_price=7_080,
        stop_reprice_step_pct=0.005,
        stop_reprice_max_attempts=3,
        wait_fn=None,
        fill_date=date(2023, 5, 2),
    )
    assert st == LiveOrderStatus.CANCELLED
    o0 = store.get_order("o0")
    o1 = store.get_order("o1")
    meta = store.get_position_meta("005930")
    assert o0 is not None and o0.state == StoredOrderState.CANCELLED
    assert o1 is not None and o1.state == StoredOrderState.CANCELLED
    assert o1.filled_quantity == 3  # noqa: PLR2004
    assert meta is not None and meta.quantity == 7  # noqa: PLR2004


@pytest.mark.asyncio
async def test_sync_open_orders_ignores_unchanged_pending_orders(tmp_path: Path) -> None:
    """상태·체결수량 변화가 없는 미체결 주문은 updated 카운트를 올리지 않는다."""
    defn = _make_defn(gap_stop=0.08, max_gap=0.05)
    store = OrderStore(tmp_path / "sync_noop.db")
    store.create_order(
        order_id="p-1",
        code="005930",
        side=OrderSide.BUY,
        quantity=5,
        price=10_000,
        state=StoredOrderState.SUBMITTED,
        meta={"as_of": "2023-05-02"},
    )
    broker = AsyncMock()
    broker.is_paper = True
    broker.get_today_orders = AsyncMock(
        return_value=[
            Order("p-1", "005930", OrderSide.BUY, 5, 10_000, 0, OrderStatusKind.PENDING)
        ]
    )
    adapter = V2StrategyAdapter(
        defn,
        order_store=store,
        bridge=LiveExecutionBridge.from_definition(broker, defn),
        broker=broker,
        account_type_override="paper",
    )
    assert await adapter.sync_open_orders(as_of=date(2023, 5, 2)) == 0


@pytest.mark.asyncio
async def test_open_buy_missing_quote_is_fail_closed(tmp_path: Path) -> None:
    """시가 호가 조회 실패(quote is None) 시 매수는 fail-closed로 차단된다."""
    from src.executor.live_runner import LiveDailyRunner  # noqa: PLC0415

    close_day = date(2023, 5, 2)
    runner_obj, store, _cb, call_log, _notes = _build_runner_env(tmp_path, close_day)
    assert isinstance(runner_obj, LiveDailyRunner)
    buy_dec = AdapterDecision(
        symbol="000660",
        as_of=close_day,
        action=SignalAction.BUY,
        reason="entry",
        market_state=MarketState.TREND_UP,
        intent=OrderIntent("b-noq", "000660", Side.BUY, Decimal("5")),
        reference_price=Decimal("10000"),
    )
    store.upsert_v2_decision(
        StoredV2Decision(
            intent_order_id="b-noq",
            symbol="000660",
            as_of=close_day,
            side=OrderSide.BUY,
            quantity=5,
            reference_price=10_000,
            reason="entry",
            market_state="TREND_UP",
            sector="IT",
            entry_atr_pct=0.03,
            created_at=datetime(2023, 5, 2, 16, 35, tzinfo=UTC),
        )
    )
    submitted, skipped, reasons = await runner_obj._submit_open_buys(  # noqa: SLF001
        buys=[buy_dec],
        quotes={},
        fallback_cash=500_000,
        ts=datetime(2023, 5, 3, 9, 0, tzinfo=UTC),
    )
    assert submitted == 0
    assert skipped == 1
    assert reasons["000660"] == "missing_open_quote"
    assert call_log == []
    assert store.list_v2_decisions() == []


@pytest.mark.asyncio
async def test_balance_sync_error_trips_breaker_and_halts_gracefully(tmp_path: Path) -> None:
    """run_close_phase/run_open_phase의 잔고 조회 오류는 서킷브레이커 발동 후 안전 중단한다."""
    from src.broker.kis.client import KISApiError  # noqa: PLC0415
    from src.executor.live_runner import LiveDailyRunner  # noqa: PLC0415

    close_day = date(2023, 5, 2)
    runner_obj, _store, cb, _call_log, _notes = _build_runner_env(tmp_path, close_day)
    assert isinstance(runner_obj, LiveDailyRunner)
    broker = runner_obj._broker  # noqa: SLF001
    broker.get_balance = AsyncMock(side_effect=KISApiError("EGW00201"))

    rep_c = await runner_obj.run_close_phase(close_day)
    assert rep_c.status == "HALTED_SYNC_ERROR"
    assert cb.triggered is True

    rep_o = await runner_obj.run_open_phase(date(2023, 5, 3))
    assert rep_o.status == "HALTED_SYNC_ERROR"


def test_halted_held_exposure_is_included_in_total_exposure(tmp_path: Path) -> None:
    """거래정지 보유종목(halted_held)도 평가 노출(total_exp) 및 섹터 노출에 포함된다."""
    from src.executor.live_runner import LiveDailyRunner  # noqa: PLC0415

    close_day = date(2023, 5, 2)
    runner_obj, store, _cb, _call_log, _notes = _build_runner_env(tmp_path, close_day)
    assert isinstance(runner_obj, LiveDailyRunner)
    store.set_position_meta(PositionMeta("020560", date(2023, 4, 20), "AIR", 8_550, 10))
    df_halted = _make_ohlcv(
        "020560", pd.bdate_range("2023-04-20", periods=5), base=8_550.0, drift=0.0
    )
    pos_map = {"020560": Position("020560", "아시아나", 10, 8_550, 8_550)}
    items, sec_exp, sec_cnt, total_exp = runner_obj._build_symbol_eval_items(  # noqa: SLF001
        bars={"020560": df_halted},
        features={"020560": df_halted},
        pos_map=pos_map,
        halted_held={"020560"},
    )
    assert "020560" not in items
    assert total_exp == Decimal("85500")
    assert sec_exp["AIR"] == Decimal("85500")
    assert sec_cnt["AIR"] == 1


@pytest.mark.asyncio
async def test_daemon_tick_marks_kill_switch_done_and_build_runner_without_db_url(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """HALTED_KILL_SWITCH 반복 실행을 차단하고 DB_URL 없이도 _build_runner가 동작한다."""
    from scripts.run_live_trading import KST, _build_runner, _daemon_tick, build_parser  # noqa: PLC0415
    from src.executor.live_runner import OpenPhaseReport  # noqa: PLC0415

    store = OrderStore(tmp_path / "ks_done.db")
    runner = AsyncMock()
    runner.run_open_phase = AsyncMock(
        return_value=OpenPhaseReport(trade_date=date(2023, 5, 2), status="HALTED_KILL_SWITCH")
    )
    now_open = datetime(2023, 5, 2, 9, 1, tzinfo=KST)
    await _daemon_tick(runner, store, lambda _m: True, now_open)
    await _daemon_tick(runner, store, lambda _m: True, now_open)
    assert runner.run_open_phase.await_count == 1
    assert store.get_runtime_state("daemon_last_open_date") == "2023-05-02"

    monkeypatch.delenv("DB_URL", raising=False)
    monkeypatch.setenv("KIS_ACCOUNT_TYPE", "paper")
    monkeypatch.setenv("KIS_APP_KEY", "dummy-key")
    monkeypatch.setenv("KIS_APP_SECRET", "dummy-secret")
    monkeypatch.setenv("KIS_ACCOUNT_NUMBER", "50000000-01")
    args = build_parser().parse_args(
        ["--phase", "close", "--state-dir", str(tmp_path / "no_db")]
    )
    built_runner, _rec, _st, _nt, broker = _build_runner(args)
    assert built_runner is not None
    close_fn = getattr(broker, "close", None)
    if callable(close_fn):
        await close_fn()


@pytest.mark.asyncio
async def test_refresh_ohlcv_cache_falls_back_when_krx_gate_already_blocked(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """KRX_GATE.acquire() 자체가 KrxBlockedError를 내도 폴백 활성화 시 OHLCV_DB로 전환한다."""
    import json  # noqa: PLC0415

    from scripts import refresh_ohlcv_cache as mod  # noqa: PLC0415
    from src.collector.krx_gate import KrxBlockedError  # noqa: PLC0415

    async def _blocked_acquire() -> None:
        raise KrxBlockedError("cooldown active")

    fallback_df = _make_ohlcv("102110", pd.bdate_range("2026-12-24", periods=3), use_index=True)
    monkeypatch.setattr(mod.KRX_GATE, "acquire", _blocked_acquire)
    manifest_path = tmp_path / "manifest.json"
    ok = await mod.refresh_ohlcv_cache(
        tmp_path / "cache",
        benchmark="102110",
        end_date=date(2026, 12, 28),
        manifest_path=manifest_path,
        fallback_to_ohlcv_db=True,
        db_fetcher=lambda _s, _st, _en: fallback_df,
    )
    assert ok is True
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["fallback_used_count"] == 1
    assert manifest["symbols"]["102110"]["source"] == "ohlcv-db"


@pytest.mark.asyncio
async def test_refresh_ohlcv_cache_empty_pykrx_falls_back_or_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """pykrx가 예외 없이 빈 DataFrame을 반환하면 무경고 ok 대신 폴백 또는 실패 처리한다."""
    import json  # noqa: PLC0415

    from scripts import refresh_ohlcv_cache as mod  # noqa: PLC0415

    async def _noop_acquire() -> None:
        return None

    monkeypatch.setattr(mod.KRX_GATE, "acquire", _noop_acquire)
    monkeypatch.setattr(mod, "_fetch_pykrx_sync", lambda _s, _st, _en: pd.DataFrame())

    # 폴백 미활성 시 fail-closed
    cache_no_fb = tmp_path / "no_fb"
    cache_no_fb.mkdir()
    _make_ohlcv("102110", pd.bdate_range("2026-12-20", periods=2), use_index=True).to_pickle(
        cache_no_fb / "102110.pkl"
    )
    mp_no_fb = tmp_path / "mp_no_fb.json"
    ok_no_fb = await mod.refresh_ohlcv_cache(
        cache_no_fb,
        benchmark="102110",
        end_date=date(2026, 12, 28),
        manifest_path=mp_no_fb,
    )
    assert ok_no_fb is False
    assert json.loads(mp_no_fb.read_text(encoding="utf-8"))["failed_symbols"] == ["102110"]

    # 폴백 활성 시 DB로 복구
    fallback_df = _make_ohlcv("102110", pd.bdate_range("2026-12-24", periods=3), use_index=True)
    mp_fb = tmp_path / "mp_fb.json"
    ok_fb = await mod.refresh_ohlcv_cache(
        tmp_path / "with_fb",
        benchmark="102110",
        end_date=date(2026, 12, 28),
        manifest_path=mp_fb,
        fallback_to_ohlcv_db=True,
        db_fetcher=lambda _s, _st, _en: fallback_df,
    )
    assert ok_fb is True
    assert json.loads(mp_fb.read_text(encoding="utf-8"))["fallback_used_count"] == 1


def test_refresh_ohlcv_cache_merge_handles_utc_tz_and_range_index_timestamp() -> None:
    """_merge_ohlcv는 tz-aware UTC 인덱스와 RangeIndex+timestamp 컬럼을 KST 자정으로 병합."""
    from scripts.refresh_ohlcv_cache import _merge_ohlcv  # noqa: PLC0415

    ex_utc = pd.DataFrame(
        {
            "open": [100.0],
            "high": [102.0],
            "low": [99.0],
            "close": [101.0],
            "volume": [1000.0],
        },
        index=pd.DatetimeIndex(["2026-12-27 15:00:00+00:00"]),
    )
    incoming_range = pd.DataFrame(
        {
            "timestamp": ["2026-12-28 15:00:00+00:00"],
            "open": [101.0],
            "high": [103.0],
            "low": [100.0],
            "close": [102.0],
            "volume": [1200.0],
        }
    )
    merged = _merge_ohlcv(ex_utc, incoming_range)
    assert [pd.Timestamp(d).date() for d in merged.index] == [
        date(2026, 12, 28),
        date(2026, 12, 29),
    ]
    assert merged.index.tz is None


def test_market_data_feed_corrupt_benchmark_returns_empty_and_not_fresh(
    tmp_path: Path,
) -> None:
    """손상된 벤치마크 피클 파일은 예외 크래시 대신 빈 프레임과 fresh=False를 반환한다."""
    from src.executor.market_data_feed import LocalCacheMarketDataFeed  # noqa: PLC0415

    (tmp_path / "102110.pkl").write_bytes(b"not-a-pickle")
    feed = LocalCacheMarketDataFeed(cache_dir=tmp_path)
    bench = feed.load_benchmark_bars(as_of=date(2026, 12, 29), symbol="102110")
    assert bench.empty
    fresh, stale = feed.verify_freshness({}, bench, as_of=date(2026, 12, 29))
    assert fresh is False
    assert stale == ["102110"]


@pytest.mark.asyncio
async def test_daemon_tick_refresh_failure_warns_and_throttles_retries(tmp_path: Path) -> None:
    """refresh_fn 실패(False) 시 경고 알림을 보내고 5분 쿨다운 동안 재시도를 억제한다."""
    from scripts.run_live_trading import KST, _daemon_tick  # noqa: PLC0415

    store = OrderStore(tmp_path / "ref_cd.db")
    runner = AsyncMock()
    notes: list[str] = []
    calls = 0

    async def _fail_refresh(_d: date) -> bool:
        nonlocal calls
        calls += 1
        return False

    t1 = datetime(2023, 5, 9, 16, 20, tzinfo=KST)
    t2 = datetime(2023, 5, 9, 16, 21, tzinfo=KST)
    t3 = datetime(2023, 5, 9, 16, 26, tzinfo=KST)

    def _notify(msg: str) -> bool:
        notes.append(msg)
        return True

    await _daemon_tick(runner, store, _notify, t1, refresh_fn=_fail_refresh)
    await _daemon_tick(runner, store, _notify, t2, refresh_fn=_fail_refresh)
    assert calls == 1
    assert any("DAEMON WARN" in n for n in notes)

    await _daemon_tick(runner, store, _notify, t3, refresh_fn=_fail_refresh)
    assert calls == 2  # noqa: PLR2004


def test_paper_vts_v2_explicit_sizing_guards() -> None:
    """paper_vts_v2.json은 regime_scaling_mode와 max_participation_pct를 명시해야 한다."""
    from trading_engine.strategy_def.loader import load_strategy_definition  # noqa: PLC0415

    cfg_path = _REPO_ROOT / "trading_engine" / "configs" / "strategies" / "paper_vts_v2.json"
    defn = load_strategy_definition(cfg_path)
    assert defn.sizing.regime_scaling_mode == "portfolio_cap_only"
    assert defn.sizing.max_participation_pct == pytest.approx(0.005)


@pytest.mark.asyncio
async def test_finalize_stop_reprice_closes_externally_cancelled_order(tmp_path: Path) -> None:
    """다단계 정정 후 O1이 브로커 측에서 외부 취소되면 OrderStore도 CANCELLED로 마감한다."""
    defn = _make_defn(gap_stop=0.08, max_gap=0.05)
    store = OrderStore(tmp_path / "ext_cancel.db")
    store.set_position_meta(PositionMeta("005930", date(2023, 4, 20), "IT", 10_000, 10))
    store.create_order(
        order_id="o0",
        code="005930",
        side=OrderSide.SELL,
        quantity=10,
        price=7_080,
        state=StoredOrderState.SUBMITTED,
        meta={"reason": "atr_stop", "triggers_stop_lockout": True, "as_of": "2023-05-02"},
    )
    orders_map = {
        "o0": Order("o0", "005930", OrderSide.SELL, 10, 7_080, 0, OrderStatusKind.PENDING),
    }

    async def _cancel(oid: str) -> bool:
        old = orders_map[oid]
        orders_map[oid] = Order(
            old.order_id,
            old.code,
            old.side,
            old.quantity,
            old.price,
            old.filled_quantity,
            OrderStatusKind.CANCELLED,
        )
        return True

    async def _sell(code: str, qty: int, price: int | None = None) -> OrderResult:
        orders_map["o1"] = Order(
            "o1", code, OrderSide.SELL, qty, price, 2, OrderStatusKind.PENDING
        )
        return OrderResult("o1", code, OrderSide.SELL, qty, price, OrderStatusKind.PENDING)

    async def _get_orders() -> list[Order]:
        if "o1" in orders_map and orders_map["o1"].status == OrderStatusKind.PENDING:
            old = orders_map["o1"]
            orders_map["o1"] = Order(
                old.order_id,
                old.code,
                old.side,
                old.quantity,
                old.price,
                old.filled_quantity,
                OrderStatusKind.CANCELLED,
            )
        return list(orders_map.values())

    broker = AsyncMock()
    broker.is_paper = True
    broker.get_today_orders = AsyncMock(side_effect=_get_orders)
    broker.cancel_order = AsyncMock(side_effect=_cancel)
    broker.place_sell_order = AsyncMock(side_effect=_sell)

    adapter = V2StrategyAdapter(
        defn,
        order_store=store,
        bridge=LiveExecutionBridge.from_definition(broker, defn),
        broker=broker,
        account_type_override="paper",
    )
    dec = AdapterDecision(
        symbol="005930",
        as_of=date(2023, 5, 2),
        action=SignalAction.SELL,
        reason="atr_stop",
        market_state=MarketState.TREND_DOWN,
        intent=OrderIntent("o0", "005930", Side.SELL, Decimal("10")),
        reference_price=Decimal("7020"),
        triggers_stop_lockout=True,
        lower_limit=7_000,
    )
    fid, st, _px = await adapter._finalize_stop_reprice(  # noqa: SLF001
        decision=dec,
        side=Side.SELL,
        cur_order_id="o0",
        submitted_qty=10,
        cur_filled=0,
        cur_price=7_020,
        stop_reprice_step_pct=0.005,
        stop_reprice_max_attempts=3,
        wait_fn=None,
        fill_date=date(2023, 5, 2),
    )
    assert fid == "o1"
    assert st == LiveOrderStatus.CANCELLED
    o1 = store.get_order("o1")
    assert o1 is not None and o1.state == StoredOrderState.CANCELLED
    assert o1.filled_quantity == 2  # noqa: PLR2004


def test_halted_held_zero_close_and_missing_features_counted_in_exposure(
    tmp_path: Path,
) -> None:
    """close=0 정지봉 및 features 누락 보유종목도 pos 평가가로 노출 합산에 포함된다."""
    from src.executor.live_runner import LiveDailyRunner  # noqa: PLC0415

    close_day = date(2023, 5, 2)
    runner_obj, store, _cb, _call_log, _notes = _build_runner_env(tmp_path, close_day)
    assert isinstance(runner_obj, LiveDailyRunner)
    store.set_position_meta(PositionMeta("020560", date(2023, 4, 20), "AIR", 8_550, 10))
    store.set_position_meta(PositionMeta("099999", date(2023, 4, 20), "BIO", 12_000, 5))
    df_zero = _make_ohlcv(
        "020560", pd.bdate_range("2023-04-20", periods=5), base=8_550.0, drift=0.0
    )
    df_zero.iloc[-1, df_zero.columns.get_loc("close")] = 0.0
    pos_map = {
        "020560": Position("020560", "아시아나", 10, 8_550, 8_550),
        "099999": Position("099999", "신규정지", 5, 11_000, 12_000),
    }
    items, sec_exp, sec_cnt, total_exp = runner_obj._build_symbol_eval_items(  # noqa: SLF001
        bars={"020560": df_zero},
        features={"020560": df_zero},
        pos_map=pos_map,
        halted_held={"020560"},
    )
    assert items == {}
    assert total_exp == Decimal("145500")
    assert sec_exp["AIR"] == Decimal("85500")
    assert sec_exp["BIO"] == Decimal("60000")
    assert sec_cnt == {"AIR": 1, "BIO": 1}


def test_load_existing_and_start_normalizes_utc_range_index_and_catches_not_implemented(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """_load_existing_and_start는 UTC·RangeIndex 정규화 및 NotImplementedError를 방어한다."""
    from scripts import refresh_ohlcv_cache as mod  # noqa: PLC0415

    # 1. tz-aware UTC 2026-12-27 15:00Z -> KST 2026-12-28 -> start = 2026-12-23
    p_utc = tmp_path / "utc.pkl"
    pd.DataFrame(
        {"open": [100.0], "high": [102.0], "low": [99.0], "close": [101.0], "volume": [100.0]},
        index=pd.DatetimeIndex(["2026-12-27 15:00:00+00:00"]),
    ).to_pickle(p_utc)
    loaded_utc, start_utc = mod._load_existing_and_start(p_utc)  # noqa: SLF001
    assert loaded_utc is not None
    assert start_utc == date(2026, 12, 23)

    # 2. RangeIndex + timestamp 컬럼 -> 실제 날짜 기준 start 산출(1970-01-01 방지)
    p_rng = tmp_path / "rng.pkl"
    pd.DataFrame(
        {
            "timestamp": ["2026-12-28 15:00:00+00:00"],
            "open": [100.0],
            "high": [102.0],
            "low": [99.0],
            "close": [101.0],
            "volume": [100.0],
        }
    ).to_pickle(p_rng)
    loaded_rng, start_rng = mod._load_existing_and_start(p_rng)  # noqa: SLF001
    assert loaded_rng is not None
    assert start_rng == date(2026, 12, 24)

    # 3. pandas 3.x <-> 2.x NotImplementedError 방어
    p_bad = tmp_path / "incompatible.pkl"
    p_bad.write_bytes(b"placeholder")

    def _raise_ni(_path: Path) -> pd.DataFrame:
        raise NotImplementedError("pandas version mismatch")

    monkeypatch.setattr(mod, "_read_cache_frame", _raise_ni)
    loaded_ni, start_ni = mod._load_existing_and_start(p_bad)  # noqa: SLF001
    assert loaded_ni is None
    assert start_ni == mod._DEFAULT_START  # noqa: SLF001


@pytest.mark.asyncio
async def test_daemon_tick_refresh_cooldown_measured_from_finish_time(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """pykrx 실패가 360초 소요된 뒤 종료돼도 종료 시각 기준으로 300초 쿨다운을 적용한다."""
    import scripts.run_live_trading as cli_mod  # noqa: PLC0415

    store = OrderStore(tmp_path / "ref_finish.db")
    runner = AsyncMock()
    notes: list[str] = []
    clock = [1000.0]
    calls = 0

    def _fake_monotonic() -> float:
        return clock[0]

    async def _slow_fail(_d: date) -> bool:
        nonlocal calls
        calls += 1
        clock[0] += 360.0
        return False

    def _notify(msg: str) -> bool:
        notes.append(msg)
        return True

    monkeypatch.setattr(cli_mod.time_mod, "monotonic", _fake_monotonic)
    t_start = datetime(2023, 5, 9, 16, 20, tzinfo=cli_mod.KST)
    t_after_finish = datetime(2023, 5, 9, 16, 27, tzinfo=cli_mod.KST)
    t_after_cooldown = datetime(2023, 5, 9, 16, 32, tzinfo=cli_mod.KST)

    await cli_mod._daemon_tick(runner, store, _notify, t_start, refresh_fn=_slow_fail)  # noqa: SLF001
    assert calls == 1
    await cli_mod._daemon_tick(runner, store, _notify, t_after_finish, refresh_fn=_slow_fail)  # noqa: SLF001
    assert calls == 1
    await cli_mod._daemon_tick(runner, store, _notify, t_after_cooldown, refresh_fn=_slow_fail)  # noqa: SLF001
    assert calls == 2  # noqa: PLR2004


def test_market_data_feed_prefers_parquet_over_pkl(tmp_path: Path) -> None:
    """동일 종목에 손상된 .pkl과 정상 .parquet이 공존하면 .parquet을 우선 로드한다."""
    from src.executor.market_data_feed import LocalCacheMarketDataFeed  # noqa: PLC0415

    dates = pd.bdate_range("2026-12-24", periods=3)
    (tmp_path / "102110.pkl").write_bytes(b"corrupt-pickle")
    _make_ohlcv("102110", dates, use_index=True).to_parquet(tmp_path / "102110.parquet")

    feed = LocalCacheMarketDataFeed(cache_dir=tmp_path)
    bench = feed.load_benchmark_bars(as_of=date(2026, 12, 28), symbol="102110")
    assert not bench.empty
    fresh, stale = feed.verify_freshness({}, bench, as_of=date(2026, 12, 28))
    assert fresh is True
    assert stale == []


@pytest.mark.asyncio
async def test_refresh_ohlcv_cache_auto_format_detects_parquet_and_defaults_pkl(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """auto 포맷은 빈 디렉터리에서 .pkl 기본값, .parquet 존재 시 .parquet을 유지한다."""
    from scripts import refresh_ohlcv_cache as mod  # noqa: PLC0415

    async def _noop_acquire() -> None:
        return None

    sample = _make_ohlcv("102110", pd.bdate_range("2026-12-24", periods=3), use_index=True)

    def _fake_pykrx(_sym: str, _start: date, _end: date) -> pd.DataFrame:
        return sample

    monkeypatch.setattr(mod.KRX_GATE, "acquire", _noop_acquire)
    monkeypatch.setattr(mod, "_fetch_pykrx_sync", _fake_pykrx)

    # 1. 빈 디렉터리 -> .pkl 기본 생성
    empty_dir = tmp_path / "empty_cache"
    ok_empty = await mod.refresh_ohlcv_cache(
        empty_dir,
        benchmark="102110",
        end_date=date(2026, 12, 28),
        file_format="auto",
        manifest_path=tmp_path / "manifest_empty.json",
    )
    assert ok_empty is True
    assert (empty_dir / "102110.pkl").exists()
    assert not (empty_dir / "102110.parquet").exists()

    # 2. 기존 .parquet 존재 디렉터리 -> .parquet 유지 및 .pkl 미생성
    pq_dir = tmp_path / "pq_cache"
    pq_dir.mkdir(parents=True, exist_ok=True)
    existing_df = _make_ohlcv("005930", pd.bdate_range("2026-12-21", periods=2), use_index=True)
    existing_df.to_parquet(pq_dir / "005930.parquet")

    ok_pq = await mod.refresh_ohlcv_cache(
        pq_dir,
        benchmark="102110",
        end_date=date(2026, 12, 28),
        file_format="auto",
        manifest_path=tmp_path / "manifest_pq.json",
    )
    assert ok_pq is True
    assert (pq_dir / "005930.parquet").exists()
    assert (pq_dir / "102110.parquet").exists()
    assert not any(pq_dir.glob("*.pkl"))


def test_run_live_trading_parser_accepts_ohlcv_format() -> None:
    """run_live_trading CLI 파서는 --ohlcv-format(기본 auto) 옵션을 허용한다."""
    from scripts.run_live_trading import build_parser  # noqa: PLC0415

    default_args = build_parser().parse_args(["--phase", "daemon"])
    assert default_args.ohlcv_format == "auto"
    pq_args = build_parser().parse_args(["--phase", "daemon", "--ohlcv-format", "parquet"])
    assert pq_args.ohlcv_format == "parquet"


@pytest.mark.asyncio
async def test_run_close_phase_stale_benchmark_skips_broker_calls(tmp_path: Path) -> None:
    """벤치마크가 stale이면 브로커·대사 호출 0회로 즉시 HALTED_STALE_DATA를 반환한다."""
    from src.executor.live_runner import LiveDailyRunner  # noqa: PLC0415

    close_day = date(2023, 5, 2)
    stale_req_day = date(2023, 5, 3)
    runner_obj, _store, _cb, _call_log, _notes = _build_runner_env(tmp_path, close_day)
    assert isinstance(runner_obj, LiveDailyRunner)

    broker = runner_obj._broker  # noqa: SLF001
    reconciler = runner_obj._reconciler  # noqa: SLF001
    bal_pos_spy = AsyncMock()
    bal_spy = AsyncMock()
    pos_spy = AsyncMock()
    recon_spy = AsyncMock()
    broker.get_balance_and_positions = bal_pos_spy
    broker.get_balance = bal_spy
    broker.get_positions = pos_spy
    reconciler.reconcile = recon_spy

    rep = await runner_obj.run_close_phase(stale_req_day)
    assert rep.status == "HALTED_STALE_DATA"
    assert rep.reconcile_allow_new_buy is False
    assert "102110" in rep.stale_symbols
    assert bal_pos_spy.call_count == 0
    assert bal_spy.call_count == 0
    assert pos_spy.call_count == 0
    assert recon_spy.call_count == 0


@pytest.mark.asyncio
async def test_daemon_tick_throttles_open_phase_retries_from_finish_time(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """open 페이즈 비완료 상태는 실행 종료 시각 기준 300초 쿨다운 동안 재시도를 억제한다."""
    import scripts.run_live_trading as cli_mod  # noqa: PLC0415
    from src.executor.live_runner import OpenPhaseReport  # noqa: PLC0415

    store = OrderStore(tmp_path / "open_cd.db")
    runner = AsyncMock()
    clock = [500.0]
    calls = 0

    def _fake_monotonic() -> float:
        return clock[0]

    async def _slow_sync_err(day: date) -> OpenPhaseReport:
        nonlocal calls
        calls += 1
        clock[0] += 60.0
        return OpenPhaseReport(as_of=day, status="HALTED_SYNC_ERROR")

    runner.run_open_phase = AsyncMock(side_effect=_slow_sync_err)
    monkeypatch.setattr(cli_mod.time_mod, "monotonic", _fake_monotonic)

    t_start = datetime(2023, 5, 2, 9, 0, tzinfo=cli_mod.KST)
    t_within_cd = datetime(2023, 5, 2, 9, 4, tzinfo=cli_mod.KST)
    t_after_cd = datetime(2023, 5, 2, 9, 6, tzinfo=cli_mod.KST)

    await cli_mod._daemon_tick(runner, store, lambda _m: True, t_start)  # noqa: SLF001
    assert calls == 1
    await cli_mod._daemon_tick(runner, store, lambda _m: True, t_within_cd)  # noqa: SLF001
    assert calls == 1
    await cli_mod._daemon_tick(runner, store, lambda _m: True, t_after_cd)  # noqa: SLF001
    assert calls == 2  # noqa: PLR2004


@pytest.mark.asyncio
async def test_daemon_tick_refresh_delay_and_skips_when_host_already_fresh(
    tmp_path: Path,
) -> None:
    """refresh_delay_minutes 지연 후 호스트 갱신이 이미 끝났으면 0회 호출로 완료 마킹한다."""
    from scripts.run_live_trading import KST, _daemon_tick  # noqa: PLC0415

    store = OrderStore(tmp_path / "ref_delay.db")
    runner = AsyncMock()
    calls = 0

    async def _fake_refresh(_d: date) -> bool:
        nonlocal calls
        calls += 1
        return True

    t_early = datetime(2023, 5, 9, 16, 22, tzinfo=KST)
    t_delayed = datetime(2023, 5, 9, 16, 25, tzinfo=KST)

    # 1. 지연 창 이전에는 fresh 여부와 무관하게 실행하지 않음
    await _daemon_tick(
        runner,
        store,
        lambda _m: True,
        t_early,
        refresh_fn=_fake_refresh,
        refresh_delay_minutes=5,
        freshness_check=lambda _d: False,
    )
    assert calls == 0

    # 2. 이미 fresh이면 refresh_fn 호출 0회로 당일 완료 마킹
    await _daemon_tick(
        runner,
        store,
        lambda _m: True,
        t_delayed,
        refresh_fn=_fake_refresh,
        refresh_delay_minutes=5,
        freshness_check=lambda _d: True,
    )
    assert calls == 0
    assert store.get_runtime_state("daemon_last_refresh_date") == "2023-05-09"

    # 3. 미갱신(freshness_check=False)이면 폴백 refresh_fn 실행
    store2 = OrderStore(tmp_path / "ref_delay2.db")
    await _daemon_tick(
        runner,
        store2,
        lambda _m: True,
        t_delayed,
        refresh_fn=_fake_refresh,
        refresh_delay_minutes=5,
        freshness_check=lambda _d: False,
    )
    assert calls == 1
    assert store2.get_runtime_state("daemon_last_refresh_date") == "2023-05-09"


def test_is_cache_fresh_for_day_requires_manifest_and_benchmark(tmp_path: Path) -> None:
    """manifest(날짜/fail_count=0/ok_count>0)와 102110 벤치마크 최신일이 모두 일치해야 True다."""
    import json  # noqa: PLC0415

    from scripts.run_live_trading import _is_cache_fresh_for_day  # noqa: PLC0415

    cache_dir = tmp_path / "cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = tmp_path / "manifest.json"
    day = date(2026, 12, 29)
    _make_ohlcv("102110", pd.bdate_range("2026-12-24", periods=4), use_index=True).to_parquet(
        cache_dir / "102110.parquet"
    )

    manifest_path.write_text(
        json.dumps({"end_date": "2026-12-29", "fail_count": 0, "ok_count": 200}),
        encoding="utf-8",
    )
    assert _is_cache_fresh_for_day(cache_dir, manifest_path, day) is True
    assert _is_cache_fresh_for_day(cache_dir, manifest_path, date(2026, 12, 30)) is False

    manifest_path.write_text(
        json.dumps({"end_date": "2026-12-29", "fail_count": 1, "ok_count": 199}),
        encoding="utf-8",
    )
    assert _is_cache_fresh_for_day(cache_dir, manifest_path, day) is False

    manifest_path.write_text(
        json.dumps({"end_date": "2026-12-29", "fail_count": 0, "ok_count": 0}),
        encoding="utf-8",
    )
    assert _is_cache_fresh_for_day(cache_dir, manifest_path, day) is False

    # 벤치마크 날짜가 manifest보다 하루 뒤처지면 False
    _make_ohlcv("102110", pd.bdate_range("2026-12-23", periods=4), use_index=True).to_parquet(
        cache_dir / "102110.parquet"
    )
    manifest_path.write_text(
        json.dumps({"end_date": "2026-12-29", "fail_count": 0, "ok_count": 200}),
        encoding="utf-8",
    )
    assert _is_cache_fresh_for_day(cache_dir, manifest_path, day) is False


@pytest.mark.asyncio
async def test_refresh_ohlcv_cache_rejects_invalid_format_and_preserves_mixed_dir_symbols(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """허용되지 않은 포맷은 ValueError로 거부하고, 혼재 디렉터리는 모든 종목을 보존 갱신한다."""
    from scripts import refresh_ohlcv_cache as mod  # noqa: PLC0415

    assert mod.build_parser().parse_args([]).format == "auto"
    assert mod.build_parser().parse_args(["--format", "parquet"]).format == "parquet"
    with pytest.raises(ValueError, match="Unsupported cache format"):
        mod._resolve_file_ext(tmp_path, "csv")  # noqa: SLF001
    with pytest.raises(ValueError, match="Unsupported cache format"):
        mod._resolve_file_ext(tmp_path, "")  # noqa: SLF001

    async def _noop_acquire() -> None:
        return None

    sample = _make_ohlcv("005930", pd.bdate_range("2026-12-24", periods=3), use_index=True)

    def _fake_pykrx(_sym: str, _start: date, _end: date) -> pd.DataFrame:
        return sample

    monkeypatch.setattr(mod.KRX_GATE, "acquire", _noop_acquire)
    monkeypatch.setattr(mod, "_fetch_pykrx_sync", _fake_pykrx)

    mixed_dir = tmp_path / "mixed"
    mixed_dir.mkdir(parents=True, exist_ok=True)
    _make_ohlcv("005930", pd.bdate_range("2026-12-21", periods=2), use_index=True).to_pickle(
        mixed_dir / "005930.pkl"
    )
    _make_ohlcv("000660", pd.bdate_range("2026-12-21", periods=2), use_index=True).to_parquet(
        mixed_dir / "000660.parquet"
    )

    ok = await mod.refresh_ohlcv_cache(
        mixed_dir,
        benchmark="102110",
        end_date=date(2026, 12, 28),
        file_format="auto",
        manifest_path=tmp_path / "mixed_manifest.json",
    )
    assert ok is True
    assert (mixed_dir / "005930.parquet").exists()
    assert (mixed_dir / "000660.parquet").exists()
    assert (mixed_dir / "102110.parquet").exists()


def test_krx_call_gate_respects_env_state_path(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """KRX_GATE_STATE_PATH 환경변수가 설정되면 KrxCallGate 기본 상태 경로로 사용한다."""
    from src.collector.krx_gate import KrxCallGate  # noqa: PLC0415

    custom = tmp_path / "state" / "krx_call_state.json"
    monkeypatch.setenv("KRX_GATE_STATE_PATH", str(custom))
    gate = KrxCallGate()
    assert gate.state_path == custom


def test_is_cache_fresh_for_day_uses_benchmark_dir(tmp_path: Path) -> None:
    """benchmark_dir 지정 시 cache_dir 외부에 있는 벤치마크 파일로 신선도를 확인한다."""
    import json  # noqa: PLC0415

    from scripts.run_live_trading import _is_cache_fresh_for_day  # noqa: PLC0415

    cache_dir = tmp_path / "cache"
    bench_dir = tmp_path / "bench"
    cache_dir.mkdir(parents=True, exist_ok=True)
    bench_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = tmp_path / "manifest.json"
    day = date(2026, 12, 29)
    _make_ohlcv("102110", pd.bdate_range("2026-12-24", periods=4), use_index=True).to_parquet(
        bench_dir / "102110.parquet"
    )
    manifest_path.write_text(
        json.dumps({"end_date": "2026-12-29", "fail_count": 0, "ok_count": 200}),
        encoding="utf-8",
    )

    assert _is_cache_fresh_for_day(cache_dir, manifest_path, day, benchmark_dir=None) is False
    assert (
        _is_cache_fresh_for_day(cache_dir, manifest_path, day, benchmark_dir=bench_dir) is True
    )


@pytest.mark.asyncio
async def test_refresh_ohlcv_cache_supports_di_gate_fetcher_and_start_params(
    tmp_path: Path,
) -> None:
    """monkeypatch 없이 krx_gate/pykrx_fetcher/default_start/overlap_days DI가 동작한다."""
    from scripts import refresh_ohlcv_cache as mod  # noqa: PLC0415
    from src.collector.krx_gate import KrxCallGate  # noqa: PLC0415

    # 1. _load_existing_and_start 기본값/오버라이드
    missing_path = tmp_path / "missing.parquet"
    custom_floor = date(2025, 1, 2)
    _, s_default = mod._load_existing_and_start(missing_path)  # noqa: SLF001
    _, s_custom = mod._load_existing_and_start(missing_path, default_start=custom_floor)  # noqa: SLF001
    assert s_default == mod._DEFAULT_START  # noqa: SLF001
    assert s_custom == custom_floor

    existing_path = tmp_path / "005930.parquet"
    _make_ohlcv("005930", pd.bdate_range("2026-12-21", periods=3), use_index=True).to_parquet(
        existing_path
    )
    _, s_overlap = mod._load_existing_and_start(existing_path, overlap_days=2)  # noqa: SLF001
    assert s_overlap == date(2026, 12, 21)

    # 2. krx_gate & pykrx_fetcher DI
    gate = KrxCallGate(state_path=tmp_path / "di_gate.json", min_interval=0.0, jitter=0.0)
    calls: list[tuple[str, date, date]] = []
    sample = _make_ohlcv("102110", pd.bdate_range("2026-12-24", periods=3), use_index=True)

    def _di_pykrx(sym: str, start: date, end: date) -> pd.DataFrame:
        calls.append((sym, start, end))
        return sample

    cache_dir = tmp_path / "di_cache"
    ok = await mod.refresh_ohlcv_cache(
        cache_dir,
        benchmark="102110",
        end_date=date(2026, 12, 28),
        file_format="parquet",
        manifest_path=tmp_path / "di_manifest.json",
        krx_gate=gate,
        pykrx_fetcher=_di_pykrx,
        default_start=custom_floor,
        overlap_days=2,
    )
    assert ok is True
    assert calls == [("102110", custom_floor, date(2026, 12, 28))]
    assert (tmp_path / "di_gate.json").exists()
    assert (cache_dir / "102110.parquet").exists()


@pytest.mark.asyncio
async def test_run_live_trading_di_monotonic_benchmark_and_runtime_intervals(
    tmp_path: Path,
) -> None:
    """--benchmark 옵션, _resolve_kis_runtime 간격, monotonic_fn DI가 정상 동작한다."""
    import scripts.run_live_trading as cli_mod  # noqa: PLC0415
    from src.executor.live_runner import OpenPhaseReport  # noqa: PLC0415

    default_args = cli_mod.build_parser().parse_args(["--phase", "daemon"])
    assert default_args.benchmark == "102110"
    bench_args = cli_mod.build_parser().parse_args(["--phase", "daemon", "--benchmark", "069500"])
    assert bench_args.benchmark == "069500"

    from types import SimpleNamespace  # noqa: PLC0415

    assert cli_mod._resolve_benchmark(SimpleNamespace()) == "102110"  # noqa: SLF001
    assert cli_mod._resolve_benchmark(SimpleNamespace(benchmark=" 069500 ")) == "069500"  # noqa: SLF001

    paper_interval = 1.5
    real_interval = 0.5
    assert (
        cli_mod._resolve_kis_runtime("paper", tmp_path, paper_min_interval=paper_interval)[2]  # noqa: SLF001
        == paper_interval
    )
    assert (
        cli_mod._resolve_kis_runtime("real", tmp_path, real_min_interval=real_interval)[2]  # noqa: SLF001
        == real_interval
    )

    store = OrderStore(tmp_path / "di_mono.db")
    runner = AsyncMock()
    clock = [200.0]
    calls = 0

    def _mono() -> float:
        return clock[0]

    async def _slow_open(day: date) -> OpenPhaseReport:
        nonlocal calls
        calls += 1
        clock[0] += 60.0
        return OpenPhaseReport(as_of=day, status="HALTED_SYNC_ERROR")

    runner.run_open_phase = AsyncMock(side_effect=_slow_open)
    await cli_mod._daemon_tick(  # noqa: SLF001
        runner,
        store,
        lambda _m: True,
        datetime(2023, 5, 2, 9, 0, tzinfo=cli_mod.KST),
        monotonic_fn=_mono,
    )
    await cli_mod._daemon_tick(  # noqa: SLF001
        runner,
        store,
        lambda _m: True,
        datetime(2023, 5, 2, 9, 4, tzinfo=cli_mod.KST),
        monotonic_fn=_mono,
    )
    assert calls == 1
    await cli_mod._daemon_tick(  # noqa: SLF001
        runner,
        store,
        lambda _m: True,
        datetime(2023, 5, 2, 9, 6, tzinfo=cli_mod.KST),
        monotonic_fn=_mono,
    )
    assert calls == 2  # noqa: PLR2004

    store_ref = OrderStore(tmp_path / "di_ref_mono.db")
    ref_calls = 0

    async def _slow_ref(_d: date) -> bool:
        nonlocal ref_calls
        ref_calls += 1
        clock[0] += 60.0
        return False

    await cli_mod._daemon_tick(  # noqa: SLF001
        runner,
        store_ref,
        lambda _m: True,
        datetime(2023, 5, 2, 16, 20, tzinfo=cli_mod.KST),
        refresh_fn=_slow_ref,
        monotonic_fn=_mono,
    )
    await cli_mod._daemon_tick(  # noqa: SLF001
        runner,
        store_ref,
        lambda _m: True,
        datetime(2023, 5, 2, 16, 24, tzinfo=cli_mod.KST),
        refresh_fn=_slow_ref,
        monotonic_fn=_mono,
    )
    assert ref_calls == 1
    await cli_mod._daemon_tick(  # noqa: SLF001
        runner,
        store_ref,
        lambda _m: True,
        datetime(2023, 5, 2, 16, 26, tzinfo=cli_mod.KST),
        refresh_fn=_slow_ref,
        monotonic_fn=_mono,
    )
    assert ref_calls == 2  # noqa: PLR2004


@pytest.mark.asyncio
async def test_refresh_ohlcv_cache_skips_when_active_lock_held(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """유효한 Lease Lock이 존재하면 갱신을 건너뛰고 SKIPPED_LOCKED로 정상 종료한다."""
    import json  # noqa: PLC0415
    import logging  # noqa: PLC0415

    from scripts import refresh_ohlcv_cache as mod  # noqa: PLC0415

    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    manifest_path = tmp_path / "state" / "ohlcv_refresh_manifest.json"
    lock_path = tmp_path / "state" / "ohlcv_refresh.lock"
    lock_path.parent.mkdir(parents=True)
    lock_payload = {"owner": "other-host-1", "acquired_at_epoch": 1000.0}
    lock_path.write_text(json.dumps(lock_payload), encoding="utf-8")

    called = 0

    def _boom(_s: str, _a: date, _b: date) -> pd.DataFrame:
        nonlocal called
        called += 1
        raise AssertionError("pykrx should not be called when locked")

    with caplog.at_level(logging.INFO, logger="autoresearchstock.refresh_ohlcv"):
        ok = await mod.refresh_ohlcv_cache(
            cache_dir,
            benchmark="102110",
            end_date=date(2026, 12, 29),
            file_format="parquet",
            manifest_path=manifest_path,
            lock_path=lock_path,
            lease_ttl_sec=900.0,
            now_epoch_fn=lambda: 1500.0,
            pykrx_fetcher=_boom,
        )

    assert ok is True
    assert called == 0
    assert any("SKIPPED_LOCKED" in rec.message for rec in caplog.records)
    assert json.loads(lock_path.read_text(encoding="utf-8"))["owner"] == "other-host-1"


@pytest.mark.asyncio
async def test_refresh_ohlcv_cache_reclaims_expired_zombie_lock(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """만료된 좀비 락(age >= lease_ttl_sec)은 경고 후 회수하고 종료 시 자기 락을 해제한다."""
    import json  # noqa: PLC0415
    import logging  # noqa: PLC0415

    from scripts import refresh_ohlcv_cache as mod  # noqa: PLC0415
    from src.collector.krx_gate import KrxCallGate  # noqa: PLC0415

    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    manifest_path = tmp_path / "state" / "ohlcv_refresh_manifest.json"
    lock_path = tmp_path / "state" / "ohlcv_refresh.lock"
    lock_path.parent.mkdir(parents=True)
    lock_path.write_text(
        json.dumps({"owner": "zombie-1", "acquired_at_epoch": 100.0}),
        encoding="utf-8",
    )

    sample = _make_ohlcv("102110", pd.bdate_range("2026-12-24", periods=3), use_index=True)

    with caplog.at_level(logging.WARNING, logger="autoresearchstock.refresh_ohlcv"):
        ok = await mod.refresh_ohlcv_cache(
            cache_dir,
            benchmark="102110",
            end_date=date(2026, 12, 28),
            file_format="parquet",
            manifest_path=manifest_path,
            lock_path=lock_path,
            lease_ttl_sec=900.0,
            now_epoch_fn=lambda: 1000.0,
            pykrx_fetcher=lambda _s, _a, _b: sample,
            krx_gate=KrxCallGate(min_interval=0.0, state_path=tmp_path / "g.json"),
        )

    assert ok is True
    assert any("zombie" in rec.message.lower() or "expired" in rec.message.lower() for rec in caplog.records)
    assert not lock_path.exists()
    assert manifest_path.exists()


def test_refresh_ohlcv_cache_atomic_write_preserves_existing_on_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """임시 파일 쓰기·fsync 예외 시 기존 .parquet·manifest 무훼손 및 tmp 잔여 파일 0개."""
    from scripts import refresh_ohlcv_cache as mod  # noqa: PLC0415

    df_orig = _make_ohlcv("102110", pd.bdate_range("2026-12-24", periods=2), use_index=True)
    pq_path = tmp_path / "102110.parquet"
    mod._write_frame_atomic(df_orig, pq_path)  # noqa: SLF001
    orig_pq_bytes = pq_path.read_bytes()

    mf_path = tmp_path / "ohlcv_refresh_manifest.json"
    mod._write_manifest(mf_path, {"ok_count": 1})  # noqa: SLF001
    orig_mf_bytes = mf_path.read_bytes()

    fsync_called: list[int] = []
    real_fsync = mod.os.fsync

    def _tracking_fsync(fd: int) -> None:
        fsync_called.append(fd)
        real_fsync(fd)

    monkeypatch.setattr(mod.os, "fsync", _tracking_fsync)
    df_new = _make_ohlcv("102110", pd.bdate_range("2026-12-24", periods=3), use_index=True)
    mod._write_frame_atomic(df_new, pq_path)  # noqa: SLF001
    assert len(fsync_called) >= 1
    orig_pq_bytes = pq_path.read_bytes()

    def _boom_fsync(_fd: int) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(mod.os, "fsync", _boom_fsync)
    with pytest.raises(OSError, match="disk full"):
        mod._write_frame_atomic(df_orig, pq_path)  # noqa: SLF001
    with pytest.raises(OSError, match="disk full"):
        mod._write_manifest(mf_path, {"ok_count": 999})  # noqa: SLF001

    assert pq_path.read_bytes() == orig_pq_bytes
    assert mf_path.read_bytes() == orig_mf_bytes
    assert list(tmp_path.glob("*.tmp.*")) == []


def test_docker_compose_live_uses_delay_8_env_override() -> None:
    """docker-compose.live.yml은 폴백 지연을 LIVE_REFRESH_DELAY_MINUTES(기본 8)로 지정한다."""
    compose_text = Path("docker-compose.live.yml").read_text(encoding="utf-8")
    assert "${LIVE_REFRESH_DELAY_MINUTES:-8}" in compose_text
    assert '"--refresh-delay-minutes"' in compose_text


def test_build_full_market_breadth60_sql_filters_common_finalized_krx() -> None:
    """전종목 breadth_60 SQL은 보통주(끝자리 0)·비-ETF·확정봉(15:35+ KST)만 집계한다."""
    from src.executor.ohlcv_breadth import build_full_market_breadth60_sql  # noqa: PLC0415

    sql, params = build_full_market_breadth60_sql(
        start_date=date(2026, 1, 2),
        end_date=date(2026, 12, 30),
        exclude_symbols=frozenset({"102110", "069500"}),
    )
    assert "COALESCE(instrument_type, 'stock') <> 'etf'" in sql
    assert "native_symbol ~ '^[0-9]{5}0$'" in sql
    assert "15 hours 35 minutes" in sql
    assert "n60 = 60" in sql
    assert "stock:krx:102110@Asia/Seoul" in params[0]
    assert "stock:krx:069500@Asia/Seoul" in params[0]


def test_fetch_full_market_breadth60_aligns_series_and_falls_back_on_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """DB 결과를 bench 인덱스에 정렬하고 예외 시 None으로 폴백한다."""
    from src.executor.ohlcv_breadth import fetch_full_market_breadth60  # noqa: PLC0415

    idx = pd.DatetimeIndex(["2026-12-28", "2026-12-29", "2026-12-30"])

    class _FakeCursor:
        def __enter__(self) -> _FakeCursor:
            return self

        def __exit__(self, *_a: object) -> None:
            return None

        def execute(self, _q: str, _p: tuple[object, ...]) -> None:
            return None

        def fetchall(self) -> list[tuple[object, ...]]:
            return [
                (date(2026, 12, 28), 0.47, 2500),
                (date(2026, 12, 29), 0.52, 2500),
                (date(2026, 12, 30), 0.57, 2500),
            ]

    class _FakeConn:
        def cursor(self) -> _FakeCursor:
            return _FakeCursor()

        def close(self) -> None:
            return None

    res = fetch_full_market_breadth60(
        date(2026, 12, 30),
        idx,
        conn_factory=_FakeConn,
    )
    assert res is not None
    assert list(res.index) == list(idx)
    assert res.loc[pd.Timestamp("2026-12-30")] == pytest.approx(0.57)

    def _boom() -> None:
        raise OSError("db down")

    res_err = fetch_full_market_breadth60(
        date(2026, 12, 30),
        idx,
        conn_factory=_boom,
    )
    assert res_err is None


def test_live_runner_uses_breadth60_provider_and_falls_back_when_missing(
    tmp_path: Path,
) -> None:
    """breadth_60_provider 성공 시 전종목 값을 쓰고, None/예외/당일 누락 시 200종목으로 폴백한다."""
    from types import SimpleNamespace  # noqa: PLC0415
    from unittest.mock import MagicMock  # noqa: PLC0415

    from src.executor.live_runner import Breadth60Provider, LiveDailyRunner  # noqa: PLC0415
    from src.executor.market_data_feed import LocalCacheMarketDataFeed  # noqa: PLC0415

    defn = _make_defn()
    store = OrderStore(tmp_path / "b60_prov.db")
    dates = pd.bdate_range("2026-10-01", periods=65)
    as_of = dates[-1].date()
    bench = _make_ohlcv("102110", dates)
    bars = {"005930": _make_ohlcv("005930", dates)}
    full_series = pd.Series(0.66, index=pd.DatetimeIndex(bench["timestamp"]))

    captured: list[pd.Series | None] = []
    adapter = MagicMock()

    def _fake_eval(
        _bench_idx: pd.DataFrame,
        _as_of: date,
        *,
        enable_fast_reclaim: bool = True,  # noqa: ARG001
        breadth_60: pd.Series | None = None,
    ) -> object:
        captured.append(breadth_60)
        return SimpleNamespace(
            state=SimpleNamespace(name="NORMAL_RANGE"),
            max_gross_exposure=0.8,
            forced_reduce_pct=0.0,
            allow_new_entry=True,
        )

    adapter.evaluate_regime_snapshot.side_effect = _fake_eval

    def _mk_runner(provider: Breadth60Provider) -> LiveDailyRunner:
        return LiveDailyRunner(
            definition=defn,
            adapter=adapter,
            broker=MagicMock(),
            order_store=store,
            data_feed=LocalCacheMarketDataFeed(cache_dir=tmp_path),
            reconciler=MagicMock(),
            kill_switch=MagicMock(),
            breaker=MagicMock(),
            breadth_60_provider=provider,
        )

    # 1. 정상 provider -> 전종목 breadth_60(0.66) 사용
    _mk_runner(lambda _d, _idx: full_series)._resolve_close_regime(bars, bench, as_of)  # noqa: SLF001
    assert captured[-1] is not None
    assert float(captured[-1].iloc[-1]) == pytest.approx(0.66)

    # 2. provider 예외 -> 로컬 캐시 폴백(005930 close > MA60 => 1.0 또는 계산값)
    def _fail_prov(_d: date, _idx: pd.DatetimeIndex) -> pd.Series | None:
        raise RuntimeError("boom")

    _mk_runner(_fail_prov)._resolve_close_regime(bars, bench, as_of)  # noqa: SLF001
    assert captured[-1] is not None
    assert float(captured[-1].iloc[-1]) != pytest.approx(0.66)

    # 3. 당일(as_of) 값이 빠진 불완전 시리즈 -> 로컬 캐시 폴백
    incomplete = full_series.iloc[:-1]
    _mk_runner(lambda _d, _idx: incomplete)._resolve_close_regime(bars, bench, as_of)  # noqa: SLF001
    assert captured[-1] is not None
    assert float(captured[-1].iloc[-1]) != pytest.approx(0.66)
