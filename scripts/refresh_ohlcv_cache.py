"""로컬 OHLCV 캐시(`data/ohlcv_cache/`) 증분 갱신 및 벤치마크(`102110`) 수집 CLI.

ADR-038 준수:
- 모든 pykrx 조회는 `src.collector.KRX_GATE` 레이트리밋을 경유한다.
- 실행 전 예상 호출 수, 실행 후 실제 호출 수·성공/실패·커버리지·SHA-256 manifest를 기록한다.
- 장 마감(`15:30 KST`) 이전 당일 미확정 봉이 섞이지 않도록 `--end-date` 미지정 시
  `15:40 KST` 이전이거나 휴장일이면 직전 KRX 거래일을 상한으로 사용한다.
- 모든 파일 갱신은 임시 파일 작성 후 `replace()`로 원자 교체한다.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import hashlib
import io
import json
import logging
import os
import pickle
import socket
import sys
import time
import uuid
from collections.abc import Callable
from collections.abc import Set as AbstractSet
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import dotenv
import pandas as pd

_ROOT = Path(__file__).resolve().parent.parent
_TE_SRC = _ROOT / "trading_engine" / "src"
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
if str(_TE_SRC) not in sys.path:
    sys.path.insert(0, str(_TE_SRC))

from scripts.export_shared_cache import normalize_frame as _normalize_db_frame  # noqa: E402
from src.collector import KRX_GATE  # noqa: E402
from src.collector.krx_gate import KrxBlockedError, KrxCallGate, is_block_error  # noqa: E402
from src.executor.v2_strategy_adapter import is_krx_trading_day  # noqa: E402

DbFetcher = Callable[[str, date, date], pd.DataFrame]
PykrxFetcher = Callable[[str, date, date], pd.DataFrame]

logger = logging.getLogger("autoresearchstock.refresh_ohlcv")
KST = timezone(timedelta(hours=9))
_KR_COLS = {
    "시가": "open",
    "고가": "high",
    "저가": "low",
    "종가": "close",
    "거래량": "volume",
}
_PRICE_COLS = ("open", "high", "low", "close", "volume")
_DEFAULT_START = date(2021, 1, 4)
_DEFAULT_BENCHMARK = "102110"
_FINALIZED_CUTOFF = (15, 40)
_MAX_HOLIDAY_LOOKBACK = 30
_DEFAULT_LOCK_FILENAME = "ohlcv_refresh.lock"
_DEFAULT_LOCK_TTL_SEC = 900.0


def _default_end_date(
    now_kst: datetime | None = None,
    *,
    finalized_cutoff: tuple[int, int] = _FINALIZED_CUTOFF,
    max_lookback_days: int = _MAX_HOLIDAY_LOOKBACK,
) -> date:
    now = now_kst if now_kst is not None else datetime.now(KST)
    candidate = now.date()
    if (now.hour, now.minute) < finalized_cutoff or not is_krx_trading_day(candidate):
        candidate = candidate - timedelta(days=1)
    for _ in range(max_lookback_days):
        if is_krx_trading_day(candidate):
            return candidate
        candidate = candidate - timedelta(days=1)
    return now.date() - timedelta(days=1)


def _normalize_datetime_index(df: pd.DataFrame) -> pd.DataFrame:
    """RangeIndex+timestamp 승격 및 tz-aware UTC->KST 자정 naive 정규화를 수행한다."""
    out = df.copy()
    if not isinstance(out.index, pd.DatetimeIndex) and "timestamp" in out.columns:
        idx_series = pd.to_datetime(out["timestamp"], errors="coerce")
        out = out.drop(columns=["timestamp"])
    else:
        idx_series = pd.Series(pd.to_datetime(out.index, errors="coerce"), index=out.index)
    if idx_series.dt.tz is not None:
        idx_series = idx_series.dt.tz_convert("Asia/Seoul").dt.tz_localize(None)
    out.index = pd.DatetimeIndex(idx_series.dt.normalize())
    return out.loc[out.index.notna()]


def _normalize_pykrx_frame(raw: pd.DataFrame) -> pd.DataFrame:
    if raw.empty:
        return pd.DataFrame(columns=list(_PRICE_COLS))
    df = _normalize_datetime_index(raw.rename(columns=_KR_COLS))
    missing = [c for c in _PRICE_COLS if c not in df.columns]
    if missing:
        raise ValueError(f"pykrx output missing columns: {missing}")
    out = pd.DataFrame(
        {c: pd.to_numeric(df[c], errors="coerce").to_numpy(dtype=float) for c in _PRICE_COLS},
        index=df.index,
    )
    out = out.dropna(subset=list(_PRICE_COLS))
    return out.loc[~out.index.duplicated(keep="last")].sort_index()


def _fetch_pykrx_sync(symbol: str, start: date, end: date) -> pd.DataFrame:
    with contextlib.redirect_stdout(io.StringIO()):
        from pykrx import stock  # noqa: PLC0415

        return stock.get_market_ohlcv(
            start.strftime("%Y%m%d"),
            end.strftime("%Y%m%d"),
            symbol,
        )


def _build_ohlcv_db_query(
    symbol: str,
    start: date,
    end: date,
    *,
    finalized_only: bool = True,
) -> tuple[str, tuple[object, ...]]:
    """OHLCV_DB 일봉 조회 SQL을 생성한다(기본값: KST 15:35 이후 확정 봉만 허용)."""
    key = f"stock:krx:{symbol.strip().upper()}@Asia/Seoul"
    start_dt = datetime(start.year, start.month, start.day, tzinfo=KST)
    end_excl = datetime(end.year, end.month, end.day, tzinfo=KST) + timedelta(days=1)
    clauses = [
        "symbol = %s",
        "timeframe = '1d'",
        "ts >= %s",
        "ts < %s",
    ]
    if finalized_only:
        clauses.append(
            "fetched_at >= (((ts AT TIME ZONE 'Asia/Seoul')::date::timestamp "
            "+ interval '15 hours 35 minutes') AT TIME ZONE 'Asia/Seoul')"
        )
    query = (
        'SELECT ts, "open", high, low, close, volume FROM ohlcv '
        f"WHERE {' AND '.join(clauses)} ORDER BY ts"
    )
    return query, (key, start_dt, end_excl)


def _connect_ohlcv_db() -> Any:
    """환경변수로 OHLCV_DB에 연결한다(비밀번호 미설정 시 즉시 실패, 값 출력 금지)."""
    password = os.environ.get("OHLCV_DB_PASSWORD")
    if not password:
        raise RuntimeError(
            "OHLCV_DB_PASSWORD is not set; OHLCV_DB 폴백 사용 전에 환경변수로 주입하십시오"
        )
    import psycopg  # noqa: PLC0415

    return psycopg.connect(
        host=os.environ.get("OHLCV_DB_HOST", "127.0.0.1"),
        port=int(os.environ.get("OHLCV_DB_PORT", "5432")),
        dbname=os.environ.get("OHLCV_DB_NAME", "ohlcv"),
        user=os.environ.get("OHLCV_DB_USER", "ohlcv"),
        password=password,
        connect_timeout=10,
    )


def _fetch_ohlcv_db_sync(
    conn: Any,
    symbol: str,
    start: date,
    end: date,
    *,
    finalized_only: bool = True,
) -> pd.DataFrame:
    query, params = _build_ohlcv_db_query(
        symbol, start, end, finalized_only=finalized_only
    )
    with conn.cursor() as cur:
        cur.execute(query, params)
        rows = cur.fetchall()
    if not rows:
        return pd.DataFrame(columns=list(_PRICE_COLS))
    raw = pd.DataFrame(rows, columns=["ts", *_PRICE_COLS])
    return _normalize_db_frame(raw).dropna(subset=list(_PRICE_COLS))


def _merge_ohlcv(existing: pd.DataFrame | None, incoming: pd.DataFrame) -> pd.DataFrame:
    if existing is None or existing.empty:
        if incoming.empty:
            return incoming
        return _normalize_datetime_index(incoming)[list(_PRICE_COLS)]
    if incoming.empty:
        return _normalize_datetime_index(existing)[list(_PRICE_COLS)]
    ex = _normalize_datetime_index(existing)[list(_PRICE_COLS)]
    inc = _normalize_datetime_index(incoming)[list(_PRICE_COLS)]
    merged = pd.concat([ex, inc], axis=0)
    return merged.loc[~merged.index.duplicated(keep="last")].sort_index()


def _read_cache_frame(path: Path) -> pd.DataFrame:
    if path.suffix.lower() == ".parquet":
        return pd.read_parquet(path)
    raw = pd.read_pickle(path)
    if not isinstance(raw, pd.DataFrame):
        raise TypeError(f"Expected DataFrame in {path.name}")
    return raw


def _write_frame_atomic(df: pd.DataFrame, path: Path) -> None:
    """임시 파일에 기록(flush+fsync) 후 os.replace()로 원자 교체한다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp.{os.getpid()}.{uuid.uuid4().hex[:8]}")
    try:
        with tmp.open("wb") as fh:
            if path.suffix.lower() == ".parquet":
                df.to_parquet(fh)
            else:
                df.to_pickle(fh)
            fh.flush()
            os.fsync(fh.fileno())
        tmp.replace(path)
    except Exception:
        with contextlib.suppress(OSError):
            tmp.unlink(missing_ok=True)
        raise


def _load_existing_and_start(
    path: Path,
    *,
    default_start: date | None = None,
    overlap_days: int = 5,
) -> tuple[pd.DataFrame | None, date]:
    start_floor = _DEFAULT_START if default_start is None else default_start
    overlap = max(0, overlap_days)
    if not path.exists():
        return None, start_floor
    try:
        loaded = _normalize_datetime_index(_read_cache_frame(path))
        if not loaded.empty:
            last_dt = pd.Timestamp(loaded.index.max()).date()
            return loaded, max(start_floor, last_dt - timedelta(days=overlap))
    except (
        OSError,
        ValueError,
        TypeError,
        EOFError,
        pickle.UnpicklingError,
        NotImplementedError,
    ) as exc:
        logger.warning(
            "Failed to read existing cache %s (%s); refetching full range",
            path.name,
            type(exc).__name__,
        )
    return None, start_floor


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


async def _resolve_symbol_bars(  # noqa: PLR0913
    sym: str,
    start_date: date,
    target_end: date,
    *,
    source: str,
    fallback_to_ohlcv_db: bool,
    krx_blocked: bool,
    fetch_db: DbFetcher,
    krx_gate: KrxCallGate | None = None,
    pykrx_fetcher: PykrxFetcher | None = None,
) -> tuple[pd.DataFrame, str, bool]:
    """단일 종목을 1차 소스 및 선택적 OHLCV_DB 폴백으로 수집한다."""
    if source == "ohlcv-db" or krx_blocked:
        incoming = await asyncio.to_thread(fetch_db, sym, start_date, target_end)
        return incoming, "ohlcv-db", krx_blocked

    gate = KRX_GATE if krx_gate is None else krx_gate
    fetch_pykrx = _fetch_pykrx_sync if pykrx_fetcher is None else pykrx_fetcher
    try:
        await gate.acquire()
        raw = await asyncio.to_thread(fetch_pykrx, sym, start_date, target_end)
        norm = _normalize_pykrx_frame(raw)
        if norm.empty and fallback_to_ohlcv_db:
            logger.warning("pykrx returned empty for %s; trying OHLCV_DB fallback", sym)
            incoming = await asyncio.to_thread(fetch_db, sym, start_date, target_end)
            return incoming, "ohlcv-db", False
        return norm, "pykrx", False
    except KrxBlockedError:
        if not fallback_to_ohlcv_db:
            raise
        logger.warning("KRX gate blocked on %s; switching remaining to OHLCV_DB", sym)
        incoming = await asyncio.to_thread(fetch_db, sym, start_date, target_end)
        return incoming, "ohlcv-db", True
    except Exception as exc:
        if is_block_error(exc):
            gate.record_block()
            if not fallback_to_ohlcv_db:
                raise KrxBlockedError(f"KRX blocked on {sym}") from exc
            logger.warning("KRX blocked on %s; switching remaining to OHLCV_DB", sym)
            incoming = await asyncio.to_thread(fetch_db, sym, start_date, target_end)
            return incoming, "ohlcv-db", True
        if not fallback_to_ohlcv_db:
            raise
        logger.warning("pykrx failed on %s (%s); trying OHLCV_DB fallback", sym, type(exc).__name__)
        incoming = await asyncio.to_thread(fetch_db, sym, start_date, target_end)
        return incoming, "ohlcv-db", False


def _make_lazy_db_fetcher(
    conn_holder: list[Any],
    *,
    finalized_only: bool,
) -> DbFetcher:
    def _fetch(sym: str, start: date, end: date) -> pd.DataFrame:
        if not conn_holder:
            conn_holder.append(_connect_ohlcv_db())
        return _fetch_ohlcv_db_sync(
            conn_holder[0], sym, start, end, finalized_only=finalized_only
        )

    return _fetch


def _is_halted_cache_frame(existing: pd.DataFrame | None) -> bool:
    """기존 캐시의 최신 봉이 거래정지(시가·종가 <= 0)인지 판정한다."""
    if existing is None or existing.empty:
        return False
    last = existing.iloc[-1]
    return float(last["open"]) <= 0.0 or float(last["close"]) <= 0.0


def _record_empty_db_result(
    sym: str,
    existing: pd.DataFrame | None,
    skipped_halted: list[str],
    fail_syms: list[str],
) -> None:
    if _is_halted_cache_frame(existing):
        logger.info("Skipping halted symbol %s (no new DB rows)", sym)
        skipped_halted.append(sym)
    else:
        fail_syms.append(sym)


def _write_manifest(manifest_path: Path, manifest: dict[str, object]) -> None:
    """manifest JSON을 임시 파일에 flush+fsync 후 os.replace()로 원자 교체한다."""
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_manifest = manifest_path.with_name(
        f"{manifest_path.name}.tmp.{os.getpid()}.{uuid.uuid4().hex[:8]}"
    )
    payload = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
    try:
        with tmp_manifest.open("wb") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        tmp_manifest.replace(manifest_path)
    except Exception:
        with contextlib.suppress(OSError):
            tmp_manifest.unlink(missing_ok=True)
        raise


def _read_lock_age_sec(lock_path: Path, now_epoch: float) -> float:
    """기존 락 파일의 경과 시간(초)을 반환한다(파싱 실패 시 mtime 기준)."""
    try:
        data = json.loads(lock_path.read_text(encoding="utf-8"))
        acquired = float(data["acquired_at_epoch"])
        return max(0.0, now_epoch - acquired)
    except (OSError, ValueError, TypeError, KeyError):
        try:
            return max(0.0, now_epoch - lock_path.stat().st_mtime)
        except OSError:
            return float("inf")


def _try_acquire_refresh_lock(
    lock_path: Path,
    *,
    lease_ttl_sec: float = _DEFAULT_LOCK_TTL_SEC,
    now_epoch: float | None = None,
) -> str | None:
    """O_CREAT|O_EXCL 원자적 Lease Lock을 획득한다(유효 락 경합 시 None 반환)."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    now = time.time() if now_epoch is None else float(now_epoch)
    owner = f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:8]}"
    payload = json.dumps(
        {
            "owner": owner,
            "host": socket.gethostname(),
            "pid": os.getpid(),
            "acquired_at_epoch": now,
        },
        ensure_ascii=False,
    ).encode("utf-8")

    for attempt in range(2):
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        except FileExistsError:
            age = _read_lock_age_sec(lock_path, now)
            if age < lease_ttl_sec:
                logger.info(
                    "SKIPPED_LOCKED: active refresh lock held (%s, age=%.1fs < ttl=%.1fs)",
                    lock_path,
                    age,
                    lease_ttl_sec,
                )
                return None
            if attempt == 0:
                logger.warning(
                    "Reclaiming expired zombie refresh lock (%s, age=%.1fs >= ttl=%.1fs)",
                    lock_path,
                    age,
                    lease_ttl_sec,
                )
                with contextlib.suppress(OSError):
                    lock_path.unlink(missing_ok=True)
                continue
            logger.info("SKIPPED_LOCKED: lock re-acquired by another worker (%s)", lock_path)
            return None
        try:
            os.write(fd, payload)
            os.fsync(fd)
        finally:
            os.close(fd)
        return owner
    return None


def _release_refresh_lock(lock_path: Path, owner: str) -> None:
    """자신이 획득한 owner 토큰과 일치할 때만 Lease Lock 파일을 해제한다."""
    try:
        data = json.loads(lock_path.read_text(encoding="utf-8"))
        if data.get("owner") != owner:
            logger.warning("Skipping lock release: owner mismatch on %s", lock_path)
            return
    except (OSError, ValueError, TypeError):
        return
    with contextlib.suppress(OSError):
        lock_path.unlink(missing_ok=True)


_SUPPORTED_FORMATS = frozenset({"pkl", "parquet"})


def _resolve_file_ext(cache_dir: Path, file_format: str) -> str:
    """캐시 파일 확장자를 결정·검증한다(`auto`는 `.parquet` 존재 시 유지, 아니면 `.pkl`)."""
    normalized = file_format.strip().lower().lstrip(".")
    if normalized == "auto":
        if cache_dir.exists() and any(cache_dir.glob("*.parquet")):
            return ".parquet"
        return ".pkl"
    if normalized not in _SUPPORTED_FORMATS:
        raise ValueError(f"Unsupported cache format: {file_format!r}")
    return f".{normalized}"


def _discover_cache_symbols(cache_dir: Path, ext: str) -> list[str]:
    """캐시 디렉터리 내 `.parquet`/`.pkl` 종목을 병합 수집하고 혼재 시 경고한다."""
    parquet_syms = {p.stem for p in cache_dir.glob("*.parquet") if p.stem}
    pkl_syms = {p.stem for p in cache_dir.glob("*.pkl") if p.stem}
    existing_syms = sorted(parquet_syms | pkl_syms)
    if parquet_syms and pkl_syms:
        logger.warning(
            "Mixed cache extensions detected in %s; refreshing %d symbols as %s",
            cache_dir,
            len(existing_syms),
            ext,
        )
    return existing_syms


def _resolve_load_path(path: Path, sym: str, alt_ext: str) -> Path:
    """목표 확장자 파일이 없을 때 대체 확장자 파일에서 기존 이력을 읽도록 선택한다."""
    if path.exists():
        return path
    alt_path = path.with_name(f"{sym}{alt_ext}")
    return alt_path if alt_path.exists() else path


async def refresh_ohlcv_cache(  # noqa: PLR0912, PLR0913, PLR0915
    cache_dir: Path,
    *,
    benchmark: str = _DEFAULT_BENCHMARK,
    end_date: date | None = None,
    file_format: str = "auto",
    manifest_path: Path = Path("data/state/ohlcv_refresh_manifest.json"),
    source: str = "pykrx",
    fallback_to_ohlcv_db: bool = False,
    finalized_only: bool = True,
    halted_symbols: AbstractSet[str] = frozenset(),
    db_fetcher: DbFetcher | None = None,
    krx_gate: KrxCallGate | None = None,
    pykrx_fetcher: PykrxFetcher | None = None,
    default_start: date | None = None,
    overlap_days: int = 5,
    lock_path: Path | None = None,
    lease_ttl_sec: float = _DEFAULT_LOCK_TTL_SEC,
    now_epoch_fn: Callable[[], float] | None = None,
) -> bool:
    """캐시 디렉터리 내 종목과 벤치마크를 증분 갱신하고 manifest를 저장한다."""
    resolved_lock = (
        lock_path if lock_path is not None else manifest_path.parent / _DEFAULT_LOCK_FILENAME
    )
    now_epoch = now_epoch_fn() if now_epoch_fn is not None else None
    lock_owner = _try_acquire_refresh_lock(
        resolved_lock,
        lease_ttl_sec=lease_ttl_sec,
        now_epoch=now_epoch,
    )
    if lock_owner is None:
        return True

    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        ext = _resolve_file_ext(cache_dir, file_format)
        alt_ext = ".pkl" if ext == ".parquet" else ".parquet"
        target_end = end_date if end_date is not None else _default_end_date()
        bench_sym = benchmark.strip()

        existing_syms = _discover_cache_symbols(cache_dir, ext)
        symbols = sorted({*existing_syms, bench_sym})
        logger.info(
            "ADR-038 예상 호출: %d종목 (벤치=%s, 상한=%s, 포맷=%s, src=%s, fb=%s)",
            len(symbols),
            bench_sym,
            target_end.isoformat(),
            ext,
            source,
            fallback_to_ohlcv_db,
        )

        conn_holder: list[Any] = []
        fetch_db = db_fetcher or _make_lazy_db_fetcher(conn_holder, finalized_only=finalized_only)
        actual_calls = 0
        ok_count = 0
        fallback_used_count = 0
        source_counts: dict[str, int] = {"pykrx": 0, "ohlcv-db": 0}
        fail_syms: list[str] = []
        skipped_halted: list[str] = []
        manifest_entries: dict[str, dict[str, object]] = {}
        krx_blocked = False

        try:
            for sym in symbols:
                if sym in halted_symbols:
                    logger.info("Skipping explicit halted symbol %s", sym)
                    skipped_halted.append(sym)
                    continue
                path = cache_dir / f"{sym}{ext}"
                load_path = _resolve_load_path(path, sym, alt_ext)
                existing, start_date = _load_existing_and_start(
                    load_path,
                    default_start=default_start,
                    overlap_days=overlap_days,
                )
                if start_date > target_end and path.exists():
                    if existing is not None:
                        manifest_entries[sym] = {
                            "rows": len(existing),
                            "last_date": str(pd.Timestamp(existing.index.max()).date()),
                            "sha256": _sha256_file(path),
                            "source": "cached",
                        }
                        ok_count += 1
                    continue

                actual_calls += 1
                try:
                    incoming, used_source, krx_blocked = await _resolve_symbol_bars(
                        sym,
                        start_date,
                        target_end,
                        source=source,
                        fallback_to_ohlcv_db=fallback_to_ohlcv_db,
                        krx_blocked=krx_blocked,
                        fetch_db=fetch_db,
                        krx_gate=krx_gate,
                        pykrx_fetcher=pykrx_fetcher,
                    )
                except KrxBlockedError:
                    raise
                except Exception as exc:
                    logger.warning("Failed to refresh %s: %s", sym, type(exc).__name__)
                    fail_syms.append(sym)
                    continue

                if incoming.empty:
                    _record_empty_db_result(sym, existing, skipped_halted, fail_syms)
                    continue

                merged = _merge_ohlcv(existing, incoming)
                if merged.empty:
                    fail_syms.append(sym)
                    continue
                _write_frame_atomic(merged, path)
                ok_count += 1
                source_counts[used_source] = source_counts.get(used_source, 0) + 1
                if used_source == "ohlcv-db" and source == "pykrx":
                    fallback_used_count += 1
                manifest_entries[sym] = {
                    "rows": len(merged),
                    "last_date": str(pd.Timestamp(merged.index.max()).date()),
                    "sha256": _sha256_file(path),
                    "source": used_source,
                }
        finally:
            if conn_holder:
                with contextlib.suppress(Exception):
                    conn_holder[0].close()

        manifest: dict[str, object] = {
            "updated_at_kst": datetime.now(KST).isoformat(),
            "end_date": target_end.isoformat(),
            "benchmark": bench_sym,
            "format": ext,
            "source": source,
            "fallback_enabled": fallback_to_ohlcv_db,
            "fallback_used_count": fallback_used_count,
            "source_counts": source_counts,
            "expected_calls": len(symbols),
            "actual_calls": actual_calls,
            "ok_count": ok_count,
            "fail_count": len(fail_syms),
            "failed_symbols": fail_syms,
            "skipped_halted": skipped_halted,
            "symbols": manifest_entries,
        }
        _write_manifest(manifest_path, manifest)
        logger.info(
            "갱신 완료: actual_calls=%d, ok=%d/%d, fail=%d, fallback_used=%d, manifest=%s",
            actual_calls,
            ok_count,
            len(symbols),
            len(fail_syms),
            fallback_used_count,
            manifest_path,
        )
        return len(fail_syms) == 0
    finally:
        _release_refresh_lock(resolved_lock, lock_owner)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="로컬 OHLCV 캐시 증분 갱신 (ADR-038)")
    parser.add_argument("--cache-dir", type=Path, default=Path("data/ohlcv_cache"))
    parser.add_argument("--benchmark", type=str, default=_DEFAULT_BENCHMARK)
    parser.add_argument("--end-date", type=str, default=None, help="YYYY-MM-DD 상한일")
    parser.add_argument("--format", choices=("auto", "pkl", "parquet"), default="auto")
    parser.add_argument(
        "--source",
        choices=("pykrx", "ohlcv-db"),
        default="pykrx",
        help="1차 소스 (ohlcv-db: OHLCV_DB_PORT=55432, OHLCV_DB_PASSWORD 필요)",
    )
    parser.add_argument(
        "--fallback-ohlcv-db",
        action="store_true",
        help="pykrx 실패/차단 시 OHLCV_DB 확정 봉(KST 15:35+)으로 폴백 시도",
    )
    parser.add_argument(
        "--halted-symbols",
        type=str,
        default="",
        help="정체·누락 판정에서 제외할 거래정지 종목(콤마 구분, 예: 020560)",
    )
    parser.add_argument(
        "--manifest-path",
        type=Path,
        default=Path("data/state/ohlcv_refresh_manifest.json"),
    )
    return parser


def _parse_symbol_csv(raw: str) -> frozenset[str]:
    return frozenset(part.strip() for part in raw.split(",") if part.strip())


def main() -> int:
    dotenv.load_dotenv(_ROOT / ".env", override=False)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    args = build_parser().parse_args()
    end_dt = date.fromisoformat(args.end_date) if args.end_date else None
    ok = asyncio.run(
        refresh_ohlcv_cache(
            args.cache_dir,
            benchmark=args.benchmark,
            end_date=end_dt,
            file_format=args.format,
            manifest_path=args.manifest_path,
            source=args.source,
            fallback_to_ohlcv_db=args.fallback_ohlcv_db,
            halted_symbols=_parse_symbol_csv(args.halted_symbols),
        )
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
