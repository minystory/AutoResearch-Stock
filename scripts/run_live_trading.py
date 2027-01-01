"""실전/페이퍼 V2 일일 자동매매 CLI 런처 (Phase L3, ADR-038/ADR-040)."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import os
import sys
import time as time_mod
from collections.abc import Awaitable, Callable
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

import dotenv
import pandas as pd

_ROOT = Path(__file__).resolve().parent.parent
_TE_SRC = _ROOT / "trading_engine" / "src"
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
if str(_TE_SRC) not in sys.path:
    sys.path.insert(0, str(_TE_SRC))

from trading_engine.execution.live_bridge import LiveExecutionBridge  # noqa: E402
from trading_engine.strategy_def.loader import (  # noqa: E402
    load_strategy_definition,
    validate_strategy_definition,
)

from src.broker.kis.factory import create_kis_broker  # noqa: E402
from src.collector.kis_gate import KisCallGate  # noqa: E402
from src.executor.circuit_breaker import CircuitBreaker  # noqa: E402
from src.executor.idempotency import IdempotencyGuard  # noqa: E402
from src.executor.kill_switch import KillSwitch  # noqa: E402
from src.executor.live_runner import (  # noqa: E402
    ClosePhaseReport,
    LiveDailyRunner,
    LiveRunnerConfig,
    OpenPhaseReport,
)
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
_PHASE_RETRY_COOLDOWN_SECONDS = 300.0
_DAEMON_ERROR_ALERT_COOLDOWN_SECONDS = 300.0
_DAEMON_POLL_SECONDS = 30.0
_PAPER_MIN_INTERVAL = 1.1
_REAL_MIN_INTERVAL = 0.35
_DEFAULT_BENCHMARK_SYMBOL = "102110"
_DONE_STATUSES = ("OK", "SKIPPED_HOLIDAY", "HALTED_KILL_SWITCH")
_DEFAULT_STRATEGY_CONFIG = Path("trading_engine/configs/strategies/paper_vts_v2.json")


def _configure_logging() -> None:
    """로깅 설정 (P0-A: httpx URL 쿼리스트링 CANO 계좌번호 노출 차단)."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)


def _resolve_benchmark(args: object) -> str:
    """CLI 인자 객체에서 기준 벤치마크 종목코드를 안전하게 추출한다."""
    raw = getattr(args, "benchmark", _DEFAULT_BENCHMARK_SYMBOL)
    return str(raw).strip() or _DEFAULT_BENCHMARK_SYMBOL


def _account_fingerprint(account_type: str, account_number: str) -> str:
    """계좌 유형·번호 조합의 비가역 해시(16자)를 반환한다(P0-A 원문 비노출)."""
    norm_type = account_type.strip().lower() or "paper"
    cleaned_acct = account_number.replace("-", "").strip()
    digest = hashlib.sha256(f"{norm_type}:{cleaned_acct}".encode()).hexdigest()
    return digest[:16]


def _resolve_account_state_dir(
    base_state_dir: Path,
    account_type: str,
    account_number: str,
) -> tuple[Path, str]:
    """계좌 유형·해시별 격리 상태 디렉터리와 계좌 지문을 반환한다."""
    norm_type = account_type.strip().lower() or "paper"
    fp = _account_fingerprint(norm_type, account_number)
    return base_state_dir / f"{norm_type}-{fp[:8]}", fp


def _write_heartbeat(heartbeat_path: Path, now_kst: datetime, mode: str) -> None:
    """헬스체크용 데몬 하트비트 파일을 원자적으로 갱신한다."""
    try:
        heartbeat_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = heartbeat_path.with_name(f".{heartbeat_path.name}.{os.getpid()}.tmp")
        payload = {
            "ts": now_kst.isoformat(),
            "mode": mode,
            "pid": os.getpid(),
        }
        tmp.write_text(json.dumps(payload), encoding="utf-8")
        tmp.replace(heartbeat_path)
    except OSError:
        logger.warning("Failed to write daemon heartbeat: %s", heartbeat_path)


def _resolve_kis_runtime(
    account_type: str,
    state_dir: Path,
    *,
    paper_min_interval: float = _PAPER_MIN_INTERVAL,
    real_min_interval: float = _REAL_MIN_INTERVAL,
) -> tuple[Path, Path, float]:
    """계좌 유형별 KIS 게이트·토큰 캐시 경로와 기본 호출 간격을 반환한다."""
    if account_type.strip().lower() == "paper":
        return (
            state_dir / "kis_vts_exec_gate.json",
            state_dir / "kis_vts_token.json",
            paper_min_interval,
        )
    return (
        state_dir / "kis_exec_gate.json",
        state_dir / "kis_token.json",
        real_min_interval,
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
    parser.add_argument(
        "--benchmark",
        type=str,
        default=_DEFAULT_BENCHMARK_SYMBOL,
        help="시장 레짐·신선도 기준 벤치마크 종목코드 (기본 102110)",
    )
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
        "--refresh-delay-minutes",
        type=int,
        default=0,
        help="자동 갱신 시작 지연(분, 기본 0 — 호스트 우선 후 폴백 시 8 권장)",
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
    parser.add_argument(
        "--fast-reclaim",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="CoreRegimeEngine 조기 회복(MA60 Fast Reclaim) 사용 여부 (기본 True, V2 패리티 유지)",
    )
    return parser


def _build_runner(
    args: argparse.Namespace,
) -> tuple[LiveDailyRunner, Reconciler, OrderStore, TelegramNotifier, object]:
    defn = load_strategy_definition(args.config)
    # 실전/페이퍼 기동 시 레거시 비활성 실행가드·CCI 청산 설정을 fail-closed 차단한다.
    validate_strategy_definition(defn, strict_live_guards=True)
    base_state_dir: Path = args.state_dir
    base_state_dir.mkdir(parents=True, exist_ok=True)
    acct_type = os.getenv("KIS_ACCOUNT_TYPE", "paper").strip().lower() or "paper"
    acct_num = os.getenv("KIS_ACCOUNT_NUMBER", "")
    state_dir, acct_fp = _resolve_account_state_dir(base_state_dir, acct_type, acct_num)
    state_dir.mkdir(parents=True, exist_ok=True)
    legacy_flat_db = base_state_dir / "orders.db"
    if (
        base_state_dir != state_dir
        and legacy_flat_db.exists()
        and not (state_dir / "orders.db").exists()
    ):
        logger.warning(
            "Legacy flat state DB detected (%s); starting clean in account-scoped dir (%s). "
            "Verify/close existing positions or migrate manually.",
            legacy_flat_db,
            state_dir,
        )
    gate_path, token_cache_path, min_interval = _resolve_kis_runtime(acct_type, state_dir)
    gate = KisCallGate(state_path=gate_path, min_interval=min_interval)
    broker = create_kis_broker(
        require_confirm=not args.allow_real,
        gate=gate,
        token_cache_path=token_cache_path,
        account_type_override=acct_type,
    )
    notifier = TelegramNotifier()
    order_store = OrderStore(state_dir / "orders.db")
    order_store.verify_or_bind_account_fingerprint(acct_fp)
    kill_switch = KillSwitch(
        flag_path=state_dir / ".halt_trading",
        extra_flag_paths=(base_state_dir / ".halt_trading",),
        notifier=notifier,
    )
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

    benchmark_sym = _resolve_benchmark(args)
    breadth_provider = None
    if os.getenv("OHLCV_DB_PASSWORD"):
        from src.executor.ohlcv_breadth import fetch_full_market_breadth60  # noqa: PLC0415

        def _fetch_breadth(day: date, idx: pd.DatetimeIndex) -> pd.Series | None:
            return fetch_full_market_breadth60(
                day,
                idx,
                exclude_symbols=frozenset({benchmark_sym}),
            )

        breadth_provider = _fetch_breadth
        logger.info("Enabled OHLCV_DB full-market breadth_60 provider (fallback=local cache)")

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
        config=LiveRunnerConfig(
            benchmark_symbol=benchmark_sym,
            enable_fast_reclaim=bool(getattr(args, "fast_reclaim", True)),
        ),
        wait_fn=_wait_fn,
        breadth_60_provider=breadth_provider,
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


def _is_cooldown_active(
    order_store: OrderStore,
    key: str,
    now_kst: datetime,
    cooldown_seconds: float,
) -> bool:
    """저장된 마지막 시도 종료 시각 기준으로 재시도 쿨다운 활성 여부를 판정한다."""
    last_attempt_raw = order_store.get_runtime_state(key)
    if not last_attempt_raw:
        return False
    try:
        elapsed = (now_kst - datetime.fromisoformat(last_attempt_raw)).total_seconds()
    except ValueError:
        logger.warning("Invalid %s; retrying", key)
        return False
    return elapsed < cooldown_seconds


def _refresh_window_start(delay_minutes: int) -> time:
    """자동 갱신 시작 시각에 지연(분)을 더하되 종료 시각 직전 이하로 유지한다."""
    base = datetime.combine(date(2000, 1, 1), _REFRESH_WINDOW[0])
    limit = datetime.combine(date(2000, 1, 1), _REFRESH_WINDOW[1]) - timedelta(seconds=1)
    shifted = min(base + timedelta(minutes=max(0, delay_minutes)), limit)
    return shifted.time()


def _is_cache_fresh_for_day(
    cache_dir: Path,
    manifest_path: Path,
    day: date,
    *,
    benchmark: str = _DEFAULT_BENCHMARK_SYMBOL,
    benchmark_dir: Path | None = None,
) -> bool:
    """manifest(날짜/fail_count=0/ok_count>0)와 벤치마크 최신일이 모두 당일인지 확인한다."""
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if (
            manifest.get("end_date") != day.isoformat()
            or int(manifest.get("fail_count", -1)) != 0
            or int(manifest.get("ok_count", 0)) <= 0
        ):
            return False
        feed = LocalCacheMarketDataFeed(cache_dir=cache_dir, benchmark_dir=benchmark_dir)
        bench = feed.load_benchmark_bars(as_of=day, symbol=benchmark)
        if bench.empty:
            return False
        return bool(pd.Timestamp(bench["timestamp"].max()).date() == day)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        logger.warning("Cache freshness check failed for %s (%s)", day, type(exc).__name__)
        return False


async def _maybe_run_phase(  # noqa: PLR0913
    phase: str,
    phase_fn: Callable[[date], Awaitable[ClosePhaseReport | OpenPhaseReport]],
    order_store: OrderStore,
    notifier: Callable[[str], bool],
    now_kst: datetime,
    *,
    monotonic_fn: Callable[[], float] | None = None,
) -> None:
    """open/close 페이즈를 쿨다운 가드와 함께 실행하고 완료/종료시각을 기록한다."""
    today = now_kst.date()
    today_str = today.isoformat()
    attempt_key = f"daemon_last_{phase}_attempt_ts"
    if _is_cooldown_active(order_store, attempt_key, now_kst, _PHASE_RETRY_COOLDOWN_SECONDS):
        return
    mono = time_mod.monotonic if monotonic_fn is None else monotonic_fn
    started = mono()
    try:
        rep = await phase_fn(today)
        logger.info("Daemon %s phase finished: %s", phase, rep)
        if rep.status in _DONE_STATUSES:
            order_store.set_runtime_state(f"daemon_last_{phase}_date", today_str)
    except Exception as exc:
        logger.exception("Daemon %s phase error", phase)
        notifier(f"[DAEMON ERROR] {phase} {today_str}: {type(exc).__name__}")
    finally:
        finished_at = now_kst + timedelta(seconds=max(0.0, mono() - started))
        order_store.set_runtime_state(attempt_key, finished_at.isoformat())


async def _verify_refresh_outcome(
    refresh_fn: Callable[[date], Awaitable[bool]],
    freshness_check: Callable[[date], bool],
    day: date,
) -> bool:
    """SKIPPED_LOCKED 등으로 True가 반환돼도 실제 캐시가 신선하지 않으면 False로 처리."""
    ok = await refresh_fn(day)
    if not ok:
        return False
    if not freshness_check(day):
        logger.warning(
            "OHLCV refresh returned True on %s but cache is still stale "
            "(possible lock contention); marking incomplete for retry",
            day.isoformat(),
        )
        return False
    return True


async def _maybe_refresh_ohlcv(  # noqa: PLR0913
    refresh_fn: Callable[[date], Awaitable[bool]],
    order_store: OrderStore,
    notifier: Callable[[str], bool],
    now_kst: datetime,
    *,
    freshness_check: Callable[[date], bool] | None = None,
    monotonic_fn: Callable[[], float] | None = None,
) -> None:
    today = now_kst.date()
    today_str = today.isoformat()
    attempt_key = "daemon_last_refresh_attempt_ts"
    if _is_cooldown_active(order_store, attempt_key, now_kst, _REFRESH_RETRY_COOLDOWN_SECONDS):
        return
    if freshness_check is not None and freshness_check(today):
        logger.info("OHLCV cache already fresh for %s; skipping fallback refresh", today_str)
        order_store.set_runtime_state("daemon_last_refresh_date", today_str)
        return
    mono = time_mod.monotonic if monotonic_fn is None else monotonic_fn
    started = mono()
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
        finished_at = now_kst + timedelta(seconds=max(0.0, mono() - started))
        order_store.set_runtime_state(attempt_key, finished_at.isoformat())


def _maybe_alert_missed_window(
    phase: str,
    window_end: time,
    order_store: OrderStore,
    notifier: Callable[[str], bool],
    now_kst: datetime,
) -> None:
    """거래일 페이즈 시간창 종료 후 미완료 상태면 당일 1회 missed 경보를 발송한다."""
    today = now_kst.date()
    if not is_krx_trading_day(today):
        return
    cur_t = now_kst.timetz().replace(tzinfo=None)
    if cur_t < window_end:
        return
    today_str = today.isoformat()
    done_key = f"daemon_last_{phase}_date"
    missed_key = f"daemon_{phase}_missed_date"
    if (
        order_store.get_runtime_state(done_key) != today_str
        and order_store.get_runtime_state(missed_key) != today_str
    ):
        order_store.set_runtime_state(missed_key, today_str)
        logger.error("Daemon %s phase window missed on %s", phase, today_str)
        notifier(f"[DAEMON ALERT] {phase} missed {today_str}: 시간창 내 미완료")


async def _daemon_tick(  # noqa: PLR0913
    runner: LiveDailyRunner,
    order_store: OrderStore,
    notifier: Callable[[str], bool],
    now_kst: datetime,
    *,
    refresh_fn: Callable[[date], Awaitable[bool]] | None = None,
    refresh_delay_minutes: int = 0,
    freshness_check: Callable[[date], bool] | None = None,
    monotonic_fn: Callable[[], float] | None = None,
    heartbeat_path: Path | None = None,
) -> None:
    """데몬 단일 틱: 하트비트 갱신·예외 격리·쿨다운 재시도·미스 경보."""
    if heartbeat_path is not None:
        mode = os.getenv("KIS_ACCOUNT_TYPE", "paper").strip().lower() or "paper"
        _write_heartbeat(heartbeat_path, now_kst, mode)
    today = now_kst.date()
    today_str = today.isoformat()
    cur_t = now_kst.timetz().replace(tzinfo=None)
    refresh_start = _refresh_window_start(refresh_delay_minutes)

    if (
        _OPEN_WINDOW[0] <= cur_t < _OPEN_WINDOW[1]
        and order_store.get_runtime_state("daemon_last_open_date") != today_str
    ):
        await _maybe_run_phase(
            "open",
            runner.run_open_phase,
            order_store,
            notifier,
            now_kst,
            monotonic_fn=monotonic_fn,
        )
    elif (
        refresh_fn is not None
        and is_krx_trading_day(today)
        and refresh_start <= cur_t < _REFRESH_WINDOW[1]
        and order_store.get_runtime_state("daemon_last_refresh_date") != today_str
    ):
        await _maybe_refresh_ohlcv(
            refresh_fn,
            order_store,
            notifier,
            now_kst,
            freshness_check=freshness_check,
            monotonic_fn=monotonic_fn,
        )
    elif (
        _CLOSE_WINDOW[0] <= cur_t < _CLOSE_WINDOW[1]
        and order_store.get_runtime_state("daemon_last_close_date") != today_str
    ):
        await _maybe_run_phase(
            "close",
            runner.run_close_phase,
            order_store,
            notifier,
            now_kst,
            monotonic_fn=monotonic_fn,
        )
    elif is_krx_trading_day(today) and _OPEN_WINDOW[1] <= cur_t < _INTRADAY_SYNC_END:
        await _maybe_sync_intraday(runner, order_store, notifier, now_kst)

    _maybe_alert_missed_window("open", _OPEN_WINDOW[1], order_store, notifier, now_kst)
    _maybe_alert_missed_window("close", _CLOSE_WINDOW[1], order_store, notifier, now_kst)


async def _run_daemon(  # noqa: PLR0913
    runner: LiveDailyRunner,
    order_store: OrderStore,
    notifier: Callable[[str], bool],
    *,
    refresh_fn: Callable[[date], Awaitable[bool]] | None = None,
    refresh_delay_minutes: int = 0,
    freshness_check: Callable[[date], bool] | None = None,
    heartbeat_path: Path | None = None,
) -> None:
    mode = os.getenv("KIS_ACCOUNT_TYPE", "paper").strip().lower() or "paper"
    ref_state = "on" if refresh_fn is not None else "off"
    fast_reclaim_on = bool(
        getattr(getattr(runner, "_cfg", None), "enable_fast_reclaim", True)
    )
    reclaim_state = "on" if fast_reclaim_on else "off"
    logger.info(
        "Live daemon started (mode=%s, KST 09:00 open / 16:35 close, "
        "auto_refresh=%s, delay=%dm, fast_reclaim=%s)",
        mode,
        ref_state,
        refresh_delay_minutes,
        reclaim_state,
    )
    notifier(
        f"[DAEMON START] V2 {mode} 워커 시작 "
        f"(KST 09:00 집행 / 16:35 평가, auto_refresh={ref_state})"
    )
    last_err_alert_mono = 0.0
    while True:
        try:
            await _daemon_tick(
                runner,
                order_store,
                notifier,
                datetime.now(KST),
                refresh_fn=refresh_fn,
                refresh_delay_minutes=refresh_delay_minutes,
                freshness_check=freshness_check,
                heartbeat_path=heartbeat_path,
            )
        except Exception as exc:
            logger.exception("Unhandled daemon tick error")
            now_mono = time_mod.monotonic()
            if (now_mono - last_err_alert_mono) >= _DAEMON_ERROR_ALERT_COOLDOWN_SECONDS:
                last_err_alert_mono = now_mono
                notifier(f"[DAEMON ERROR] tick: {type(exc).__name__}")
        await asyncio.sleep(_DAEMON_POLL_SECONDS)


async def _async_main(args: argparse.Namespace) -> int:
    dotenv.load_dotenv(_ROOT / ".env", override=False)
    target_date = date.fromisoformat(args.as_of) if args.as_of else datetime.now(KST).date()
    runner, reconciler, order_store, notifier, broker = _build_runner(args)
    refresh_fn: Callable[[date], Awaitable[bool]] | None = None
    freshness_check: Callable[[date], bool] | None = None
    refresh_delay = max(0, int(args.refresh_delay_minutes))
    if args.auto_refresh_ohlcv:
        from scripts.refresh_ohlcv_cache import (  # noqa: PLC0415
            _parse_symbol_csv,
            refresh_ohlcv_cache,
        )

        halted_syms = _parse_symbol_csv(args.halted_symbols)
        manifest_path = args.state_dir / "ohlcv_refresh_manifest.json"
        benchmark_sym = _resolve_benchmark(args)

        async def _auto_refresh(day: date) -> bool:
            return await _verify_refresh_outcome(
                lambda d: refresh_ohlcv_cache(
                    args.cache_dir,
                    benchmark=benchmark_sym,
                    end_date=d,
                    file_format=args.ohlcv_format,
                    manifest_path=manifest_path,
                    source=args.ohlcv_source,
                    fallback_to_ohlcv_db=args.fallback_ohlcv_db,
                    halted_symbols=halted_syms,
                ),
                _check_fresh,
                day,
            )

        def _check_fresh(day: date) -> bool:
            return _is_cache_fresh_for_day(
                args.cache_dir,
                manifest_path,
                day,
                benchmark=benchmark_sym,
                benchmark_dir=args.benchmark_dir,
            )

        refresh_fn = _auto_refresh
        freshness_check = _check_fresh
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
            await _run_daemon(
                runner,
                order_store,
                notifier,
                refresh_fn=refresh_fn,
                refresh_delay_minutes=refresh_delay,
                freshness_check=freshness_check,
                heartbeat_path=args.state_dir / "heartbeat.json",
            )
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
