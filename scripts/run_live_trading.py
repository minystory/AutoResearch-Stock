"""실전/페이퍼 V2 일일 자동매매 CLI 런처 (Phase L3, ADR-038/ADR-040)."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
import time as time_mod
from collections.abc import Awaitable, Callable
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

import dotenv

_ROOT = Path(__file__).resolve().parent.parent
_TE_SRC = _ROOT / "trading_engine" / "src"
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
if str(_TE_SRC) not in sys.path:
    sys.path.insert(0, str(_TE_SRC))

from trading_engine.execution.live_bridge import LiveExecutionBridge  # noqa: E402
from trading_engine.strategy_def.loader import load_strategy_definition  # noqa: E402

from src.broker.kis.factory import create_kis_broker  # noqa: E402
from src.collector.kis_gate import KisCallGate  # noqa: E402
from src.executor.circuit_breaker import CircuitBreaker  # noqa: E402
from src.executor.idempotency import IdempotencyGuard  # noqa: E402
from src.executor.kill_switch import KillSwitch  # noqa: E402
from src.executor.live_runner import LiveDailyRunner, LiveRunnerConfig  # noqa: E402
from src.executor.market_data_feed import LocalCacheMarketDataFeed  # noqa: E402
from src.executor.notifier import TelegramNotifier  # noqa: E402
from src.executor.order_store import OrderStore  # noqa: E402
from src.executor.reconciler import Reconciler  # noqa: E402
from src.executor.v2_strategy_adapter import (  # noqa: E402
    V2StrategyAdapter,
    is_krx_trading_day,
)

logger = logging.getLogger("autoresearchstock.live_cli")
KST = timezone(timedelta(hours=9))
_OPEN_WINDOW = (time(9, 0), time(9, 10))
_INTRADAY_SYNC_END = time(15, 45)
_REFRESH_WINDOW = (time(16, 20), time(16, 35))
_CLOSE_WINDOW = (time(16, 35), time(16, 50))
_INTRADAY_SYNC_INTERVAL_SECONDS = 900.0
_REFRESH_RETRY_COOLDOWN_SECONDS = 300.0
_DAEMON_POLL_SECONDS = 30.0
_PAPER_MIN_INTERVAL = 1.1
_REAL_MIN_INTERVAL = 0.35
_DEFAULT_STRATEGY_CONFIG = Path("trading_engine/configs/strategies/paper_vts_v2.json")


def _configure_logging() -> None:
    """로깅 설정 (P0-A: httpx URL 쿼리스트링 CANO 계좌번호 노출 차단)."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)


def _resolve_kis_runtime(account_type: str, state_dir: Path) -> tuple[Path, Path, float]:
    """계좌 유형별 KIS 게이트·토큰 캐시 경로와 기본 호출 간격을 반환한다."""
    if account_type.strip().lower() == "paper":
        return (
            state_dir / "kis_vts_exec_gate.json",
            state_dir / "kis_vts_token.json",
            _PAPER_MIN_INTERVAL,
        )
    return (
        state_dir / "kis_exec_gate.json",
        state_dir / "kis_token.json",
        _REAL_MIN_INTERVAL,
    )


def build_parser() -> argparse.ArgumentParser:
    """CLI 인자 파서를 생성한다."""
    parser = argparse.ArgumentParser(description="AutoResearchStock V2 실전/페이퍼 러너")
    parser.add_argument(
        "--phase",
        choices=("close", "open", "reconcile", "daemon"),
        required=True,
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=_DEFAULT_STRATEGY_CONFIG,
    )
    parser.add_argument("--cache-dir", type=Path, default=Path("data/ohlcv_cache"))
    parser.add_argument("--benchmark-dir", type=Path, default=None)
    parser.add_argument("--state-dir", type=Path, default=Path("data/state"))
    parser.add_argument("--as-of", type=str, default=None, help="YYYY-MM-DD 기준일")
    parser.add_argument(
        "--poll-wait-seconds",
        type=float,
        default=2.0,
        help="체결 동기화 폴링 대기 간격(초, 0초 즉시 취소 방지)",
    )
    parser.add_argument(
        "--auto-refresh-ohlcv",
        action="store_true",
        help="데몬 모드 16:20~16:35 KST에 일봉 캐시 자동 갱신 실행 (ADR-038 명시 승인 필요)",
    )
    parser.add_argument(
        "--ohlcv-source",
        choices=("pykrx", "ohlcv-db"),
        default="pykrx",
        help="자동 갱신 1차 소스 (기본 pykrx)",
    )
    parser.add_argument(
        "--fallback-ohlcv-db",
        action="store_true",
        help="pykrx 실패/차단 시 OHLCV_DB 확정 봉(KST 15:35+) 폴백 사용",
    )
    parser.add_argument(
        "--ohlcv-format",
        choices=("auto", "pkl", "parquet"),
        default="auto",
        help="자동 갱신 캐시 파일 포맷(기본 auto: 기존 .parquet 존재 시 유지, 아니면 .pkl)",
    )
    parser.add_argument(
        "--halted-symbols",
        type=str,
        default="",
        help="자동 갱신 정체·누락 판정에서 제외할 거래정지 종목(콤마 구분, 예: 020560)",
    )
    parser.add_argument(
        "--allow-real",
        action="store_true",
        help="실계좌 실행 명시적 승인 플래그 (STAGE2_PASSED_WHITELIST 통과 필수)",
    )
    return parser


def _build_runner(
    args: argparse.Namespace,
) -> tuple[LiveDailyRunner, Reconciler, OrderStore, TelegramNotifier, object]:
    defn = load_strategy_definition(args.config)
    state_dir: Path = args.state_dir
    state_dir.mkdir(parents=True, exist_ok=True)
    acct_type = os.getenv("KIS_ACCOUNT_TYPE", "paper")
    gate_path, token_cache_path, min_interval = _resolve_kis_runtime(acct_type, state_dir)
    gate = KisCallGate(state_path=gate_path, min_interval=min_interval)
    broker = create_kis_broker(
        require_confirm=not args.allow_real,
        gate=gate,
        token_cache_path=token_cache_path,
    )
    notifier = TelegramNotifier()
    order_store = OrderStore(state_dir / "orders.db")
    kill_switch = KillSwitch(flag_path=state_dir / ".halt_trading", notifier=notifier)
    breaker = CircuitBreaker(state_path=state_dir / "circuit_breaker.json")
    idempotency = IdempotencyGuard(db_path=state_dir / "idempotency.db", fail_closed=True)
    bridge = LiveExecutionBridge.from_definition(broker, defn)
    adapter = V2StrategyAdapter(
        defn,
        order_store=order_store,
        bridge=bridge,
        broker=broker,
        allow_real_trading=args.allow_real,
        account_type_override=acct_type,
        kill_switch=kill_switch,
        breaker=breaker,
        idempotency=idempotency,
    )
    reconciler = Reconciler(broker, order_store, breaker=breaker, notifier=notifier)
    data_feed = LocalCacheMarketDataFeed(
        cache_dir=args.cache_dir,
        benchmark_dir=args.benchmark_dir,
    )
    poll_wait = max(0.0, float(args.poll_wait_seconds))

    async def _wait_fn() -> None:
        if poll_wait > 0.0:
            await asyncio.sleep(poll_wait)

    runner = LiveDailyRunner(
        definition=defn,
        adapter=adapter,
        broker=broker,
        order_store=order_store,
        data_feed=data_feed,
        reconciler=reconciler,
        kill_switch=kill_switch,
        breaker=breaker,
        notifier=notifier,
        config=LiveRunnerConfig(),
        wait_fn=_wait_fn,
    )
    return runner, reconciler, order_store, notifier, broker


async def _maybe_sync_intraday(
    runner: LiveDailyRunner,
    order_store: OrderStore,
    notifier: Callable[[str], bool],
    now_kst: datetime,
) -> None:
    today = now_kst.date()
    last_sync_raw = order_store.get_runtime_state("daemon_last_sync_ts")
    due = True
    if last_sync_raw:
        try:
            elapsed = (now_kst - datetime.fromisoformat(last_sync_raw)).total_seconds()
            due = elapsed >= _INTRADAY_SYNC_INTERVAL_SECONDS
        except ValueError:
            due = True
    if not due:
        return
    try:
        await runner.sync_intraday_orders(today)
        order_store.set_runtime_state("daemon_last_sync_ts", now_kst.isoformat())
    except Exception as exc:
        logger.exception("Daemon intraday sync error")
        notifier(f"[DAEMON ERROR] sync {today.isoformat()}: {type(exc).__name__}")


async def _maybe_refresh_ohlcv(
    refresh_fn: Callable[[date], Awaitable[bool]],
    order_store: OrderStore,
    notifier: Callable[[str], bool],
    now_kst: datetime,
) -> None:
    today = now_kst.date()
    today_str = today.isoformat()
    last_attempt_raw = order_store.get_runtime_state("daemon_last_refresh_attempt_ts")
    if last_attempt_raw:
        try:
            elapsed = (now_kst - datetime.fromisoformat(last_attempt_raw)).total_seconds()
            if elapsed < _REFRESH_RETRY_COOLDOWN_SECONDS:
                return
        except ValueError:
            logger.warning("Invalid daemon_last_refresh_attempt_ts; retrying refresh")
    started = time_mod.monotonic()
    try:
        ok = await refresh_fn(today)
        if ok:
            order_store.set_runtime_state("daemon_last_refresh_date", today_str)
        else:
            logger.warning("Daemon OHLCV refresh returned False on %s", today_str)
            notifier(f"[DAEMON WARN] refresh {today_str}: 일부 종목 갱신 실패 (5분 후 재시도)")
    except Exception as exc:
        logger.exception("Daemon OHLCV refresh error")
        notifier(f"[DAEMON ERROR] refresh {today_str}: {type(exc).__name__}")
    finally:
        finished_at = now_kst + timedelta(seconds=max(0.0, time_mod.monotonic() - started))
        order_store.set_runtime_state("daemon_last_refresh_attempt_ts", finished_at.isoformat())


async def _daemon_tick(
    runner: LiveDailyRunner,
    order_store: OrderStore,
    notifier: Callable[[str], bool],
    now_kst: datetime,
    *,
    refresh_fn: Callable[[date], Awaitable[bool]] | None = None,
) -> None:
    """데몬 단일 틱: 예외 격리·알림, 성공/휴장 시에만 일자 마커 영속 저장."""
    today = now_kst.date()
    today_str = today.isoformat()
    cur_t = now_kst.timetz().replace(tzinfo=None)
    done_statuses = ("OK", "SKIPPED_HOLIDAY", "HALTED_KILL_SWITCH")

    if (
        _OPEN_WINDOW[0] <= cur_t < _OPEN_WINDOW[1]
        and order_store.get_runtime_state("daemon_last_open_date") != today_str
    ):
        try:
            rep = await runner.run_open_phase(today)
            logger.info("Daemon open phase finished: %s", rep)
            if rep.status in done_statuses:
                order_store.set_runtime_state("daemon_last_open_date", today_str)
        except Exception as exc:
            logger.exception("Daemon open phase error")
            notifier(f"[DAEMON ERROR] open {today_str}: {type(exc).__name__}")
    elif (
        refresh_fn is not None
        and is_krx_trading_day(today)
        and _REFRESH_WINDOW[0] <= cur_t < _REFRESH_WINDOW[1]
        and order_store.get_runtime_state("daemon_last_refresh_date") != today_str
    ):
        await _maybe_refresh_ohlcv(refresh_fn, order_store, notifier, now_kst)
    elif (
        _CLOSE_WINDOW[0] <= cur_t < _CLOSE_WINDOW[1]
        and order_store.get_runtime_state("daemon_last_close_date") != today_str
    ):
        try:
            rep_c = await runner.run_close_phase(today)
            logger.info("Daemon close phase finished: %s", rep_c)
            if rep_c.status in done_statuses:
                order_store.set_runtime_state("daemon_last_close_date", today_str)
        except Exception as exc:
            logger.exception("Daemon close phase error")
            notifier(f"[DAEMON ERROR] close {today_str}: {type(exc).__name__}")
    elif is_krx_trading_day(today) and _OPEN_WINDOW[1] <= cur_t < _INTRADAY_SYNC_END:
        await _maybe_sync_intraday(runner, order_store, notifier, now_kst)


async def _run_daemon(
    runner: LiveDailyRunner,
    order_store: OrderStore,
    notifier: Callable[[str], bool],
    *,
    refresh_fn: Callable[[date], Awaitable[bool]] | None = None,
) -> None:
    mode = os.getenv("KIS_ACCOUNT_TYPE", "paper").strip().lower() or "paper"
    logger.info("Live daemon started (mode=%s, KST 09:00 open / 16:35 close)", mode)
    notifier(f"[DAEMON START] V2 {mode} 워커 시작 (KST 09:00 집행 / 16:35 평가)")
    while True:
        await _daemon_tick(
            runner, order_store, notifier, datetime.now(KST), refresh_fn=refresh_fn
        )
        await asyncio.sleep(_DAEMON_POLL_SECONDS)


async def _async_main(args: argparse.Namespace) -> int:
    dotenv.load_dotenv(_ROOT / ".env", override=False)
    target_date = date.fromisoformat(args.as_of) if args.as_of else datetime.now(KST).date()
    runner, reconciler, order_store, notifier, broker = _build_runner(args)
    refresh_fn: Callable[[date], Awaitable[bool]] | None = None
    if args.auto_refresh_ohlcv:
        from scripts.refresh_ohlcv_cache import (  # noqa: PLC0415
            _parse_symbol_csv,
            refresh_ohlcv_cache,
        )

        halted_syms = _parse_symbol_csv(args.halted_symbols)

        async def _auto_refresh(day: date) -> bool:
            return await refresh_ohlcv_cache(
                args.cache_dir,
                end_date=day,
                file_format=args.ohlcv_format,
                manifest_path=args.state_dir / "ohlcv_refresh_manifest.json",
                source=args.ohlcv_source,
                fallback_to_ohlcv_db=args.fallback_ohlcv_db,
                halted_symbols=halted_syms,
            )

        refresh_fn = _auto_refresh
    try:
        if args.phase == "close":
            rep_c = await runner.run_close_phase(target_date)
            logger.info("Close phase report: %s", rep_c)
        elif args.phase == "open":
            rep_o = await runner.run_open_phase(target_date)
            logger.info("Open phase report: %s", rep_o)
        elif args.phase == "reconcile":
            recon = await reconciler.reconcile()
            logger.info(
                "Reconcile report: allow_new_buy=%s issues=%d",
                recon.allow_new_buy,
                len(recon.issues),
            )
        elif args.phase == "daemon":
            await _run_daemon(runner, order_store, notifier, refresh_fn=refresh_fn)
    finally:
        close_fn = getattr(broker, "close", None)
        if callable(close_fn):
            await close_fn()
    return 0


def main() -> int:
    _configure_logging()
    args = build_parser().parse_args()
    return asyncio.run(_async_main(args))


if __name__ == "__main__":
    raise SystemExit(main())
