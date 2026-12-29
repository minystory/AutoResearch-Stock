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
from trading_engine.execution.live_bridge import LiveExecutionBridge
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
from src.executor.order_store import OrderStore, PositionMeta, StoredV2Decision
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
    """docker-compose.live.yml의 fail-closed 기본값과 시크릿 하드코딩 부재를 검증한다."""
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
    volumes = worker["volumes"]
    assert any("/app/data/state" in v for v in volumes)
    assert env_map["KIS_APP_KEY"] == "${KIS_APP_KEY}"
    assert env_map["KIS_APP_SECRET"] == "${KIS_APP_SECRET}"
    assert env_map["KIS_ACCOUNT_NUMBER"] == "${KIS_ACCOUNT_NUMBER}"
