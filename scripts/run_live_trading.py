"""실전/페이퍼 V2 일일 자동매매 CLI 런처 (Phase L3, ADR-038/ADR-040)."""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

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
from src.executor.v2_strategy_adapter import V2StrategyAdapter  # noqa: E402

logger = logging.getLogger("autoresearchstock.live_cli")
KST = timezone(timedelta(hours=9))
_OPEN_WINDOW = (time(9, 0), time(9, 10))
_CLOSE_WINDOW = (time(15, 45), time(15, 55))
_DAEMON_POLL_SECONDS = 30.0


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
        default=Path("trading_engine/configs/strategies/cci_tuned_balanced_10b.json"),
    )
    parser.add_argument("--cache-dir", type=Path, default=Path("data/ohlcv_cache"))
    parser.add_argument("--benchmark-dir", type=Path, default=None)
    parser.add_argument("--state-dir", type=Path, default=Path("data/state"))
    parser.add_argument("--as-of", type=str, default=None, help="YYYY-MM-DD 기준일")
    parser.add_argument(
        "--allow-real",
        action="store_true",
        help="실계좌 실행 명시적 승인 플래그 (STAGE2_PASSED_WHITELIST 통과 필수)",
    )
    return parser


def _build_runner(
    args: argparse.Namespace,
) -> tuple[LiveDailyRunner, Reconciler, object]:
    defn = load_strategy_definition(args.config)
    state_dir: Path = args.state_dir
    state_dir.mkdir(parents=True, exist_ok=True)
    gate = KisCallGate(state_path=state_dir / "kis_exec_gate.json")
    broker = create_kis_broker(
        require_confirm=not args.allow_real,
        gate=gate,
        token_cache_path=state_dir / "kis_token.json",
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
        kill_switch=kill_switch,
        breaker=breaker,
        idempotency=idempotency,
    )
    reconciler = Reconciler(broker, order_store, breaker=breaker, notifier=notifier)
    data_feed = LocalCacheMarketDataFeed(
        cache_dir=args.cache_dir,
        benchmark_dir=args.benchmark_dir,
    )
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
    )
    return runner, reconciler, broker


async def _run_daemon(runner: LiveDailyRunner) -> None:
    last_open_date: date | None = None
    last_close_date: date | None = None
    logger.info("Live daemon started (KST 09:00 open / 15:45 close)")
    while True:
        now_kst = datetime.now(KST)
        today = now_kst.date()
        cur_t = now_kst.timetz().replace(tzinfo=None)
        if _OPEN_WINDOW[0] <= cur_t < _OPEN_WINDOW[1] and last_open_date != today:
            last_open_date = today
            rep = await runner.run_open_phase(today)
            logger.info("Daemon open phase finished: %s", rep)
        elif _CLOSE_WINDOW[0] <= cur_t < _CLOSE_WINDOW[1] and last_close_date != today:
            last_close_date = today
            rep_c = await runner.run_close_phase(today)
            logger.info("Daemon close phase finished: %s", rep_c)
        await asyncio.sleep(_DAEMON_POLL_SECONDS)


async def _async_main(args: argparse.Namespace) -> int:
    target_date = date.fromisoformat(args.as_of) if args.as_of else datetime.now(KST).date()
    runner, reconciler, broker = _build_runner(args)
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
            await _run_daemon(runner)
    finally:
        close_fn = getattr(broker, "close", None)
        if callable(close_fn):
            await close_fn()
    return 0


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    args = build_parser().parse_args()
    return asyncio.run(_async_main(args))


if __name__ == "__main__":
    raise SystemExit(main())
