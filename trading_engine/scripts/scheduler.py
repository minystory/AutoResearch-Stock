"""Scheduler: 매 거래일 15:45 KST에 1회 paper_trade.py --execute 실행.

실행 시각 15:45인 이유:
- pykrx(adjusted=True)가 쓰는 네이버 일봉의 당일 마지막 봉은 확정 종가가 아니라
  가장 최근 체결가로 갱신된다. 2026-09-14 이후 16:05(시간외단일가 개시 직후)부터
  값이 변동하는 것을 2026-10-19에 확인해 실행 구간을 15:45~16:00으로 좁혔다.
- NXT 애프터마켓이 15:40에 개시되므로 15:40~16:00 구간에는 이론적 혼입 가능성이
  있으나, KIS 확정 일봉과 대조한 2026-10-20~10-22 15회 기록은 모두 15:45 값이
  정규장 종가와 일치했다. 2026-10-21의 불일치 주장은 16:20 미확정 수집분을
  기준으로 삼은 오판이었다.
- 따라서 검증된 15:45를 유지하고, 16:00을 상한으로 둔다.

봉 확정 가드:
- 실행 직전 5종목의 당일 봉 존재를 확인하고, 하나라도 당일 봉이 없으면 신호를 만들지
  않고 중단한다. 전일 종가로 조용히 판정하는 것을 막기 위함이다.

재시도:
- 2026-10-29 실행은 컨테이너 DNS 일시 실패로 5종목 중 2종목만 수집되어 KeyError로
  끝났다(exit 1). 같은 실패가 신호를 통째로 날리지 않도록 게이트(15:45~16:00) 안에서
  최대 3회까지 재시도한다.
- 봉 자체가 전일이면(stale bar) 데이터 지연이 아니라 휴장·장애이므로 재시도하지 않고
  즉시 중단한다. 재시도 대상은 수집 예외(transient)와 종료 코드 비정상뿐이다.
"""

import contextlib
import io
import os
import subprocess
import sys
import traceback
from collections.abc import Callable, Sequence
from datetime import date, datetime, time, timedelta
from pathlib import Path
from time import sleep
from typing import TextIO
from zoneinfo import ZoneInfo

import pandas as pd
from notify import notify
from trading_calendar import POSITION_YEARS, is_trading_day

LOG_DIR = Path("/app/logs")
REPORT_DIR = Path("/app/reports/paper_trading")
SCRIPT = Path("/app/scripts/paper_trade.py")
ENV_FILE = Path("/app/.env")

SYMBOLS: tuple[str, ...] = ("005930", "000660", "005380", "000270", "035420")
KST = ZoneInfo("Asia/Seoul")
GATE_OPEN = time(15, 45)
GATE_CLOSE = time(16, 0)
BAR_LOOKBACK_DAYS = 10
MAX_ATTEMPTS = 3
RETRY_DELAY_SECONDS = 60
PREFLIGHT_ERROR_PREFIX = "preflight error"
# pykrx는 import 시 KRX 로그인을 시도하고 결과를 print 로 남긴다. 자격증명을 쓰지 않는
# 구성에서는 매 실행마다 경고·ID가 로그에 쌓이므로 해당 줄만 걸러낸다.
NOISE_PREFIXES = ("KRX 로그인", "로그인 ID:", "로그인 시간:", "만료 시간:")

BarFetcher = Callable[[str, str], pd.DataFrame]


def load_env_file(path: Path) -> dict[str, str]:
    """/app/.env 파싱 — cron은 컨테이너 env를 상속하지 않으므로 직접 로드."""
    env: dict[str, str] = {}
    if not path.exists():
        return env
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        env[key.strip()] = value.strip().strip('"').strip("'")
    return env


def should_run(now: datetime | None = None) -> bool:
    if "--force" in sys.argv:
        return True
    current = now or datetime.now(KST)
    if not is_trading_day(current.date(), POSITION_YEARS):
        return False
    # 15:45: 15:30 종가 발표 후 버퍼. 16:00: 상한(16:05부터 시간외단일가 혼입).
    local_time = current.timetz().replace(tzinfo=None)
    return GATE_OPEN <= local_time < GATE_CLOSE


def verify_bars(today: date, symbols: Sequence[str], fetch: BarFetcher) -> tuple[bool, str]:
    """모든 종목의 마지막 봉이 당일 봉인지 확인한다."""
    ymd = today.strftime("%Y%m%d")
    stale: list[str] = []
    for symbol in symbols:
        try:
            df = fetch(symbol, ymd)
        except Exception as e:
            return False, f"preflight error {symbol}: {e}"
        if df.empty:
            stale.append(symbol)
            continue
        if pd.Timestamp(df.index[-1]).date() != today:
            stale.append(symbol)
    if stale:
        return False, f"stale bar: {','.join(stale)}"
    return True, "ok"


def _fetch_bar(symbol: str, ymd: str) -> pd.DataFrame:
    # pykrx import 시 KRX 로그인 경고가 stdout으로 나온다. cron.log로 흘러가지 않게 막는다.
    with contextlib.redirect_stdout(io.StringIO()):
        from pykrx import stock  # noqa: PLC0415 — 테스트에서 pykrx import 부작용을 피한다

    day = date(int(ymd[:4]), int(ymd[4:6]), int(ymd[6:8]))
    start = (day - timedelta(days=BAR_LOOKBACK_DAYS)).strftime("%Y%m%d")
    # paper_trade.py와 동일하게 기간 조회를 쓴다. 단일일 조회는 빈 값을 줄 수 있다.
    return stock.get_market_ohlcv(start, ymd, symbol)


def strip_noise(text: str) -> str:
    """pykrx 로그인 관련 print 줄을 제거한다."""
    return "".join(
        line
        for line in text.splitlines(keepends=True)
        if not line.strip().startswith(NOISE_PREFIXES)
    )


def _update_latest(log_file: Path) -> None:
    latest = LOG_DIR / "paper_latest.log"
    try:
        if latest.exists() or latest.is_symlink():
            latest.unlink()
        latest.symlink_to(log_file.name)
    except OSError:
        # 심볼릭 링크를 지원하지 않는 파일시스템에서는 원본 로그만 남긴다.
        pass


def retry_allowed(now: datetime, attempt: int) -> bool:
    """다음 시도가 게이트 상한(16:00) 전에 시작될 수 있는지 확인한다."""
    if attempt >= MAX_ATTEMPTS:
        return False
    nxt = now + timedelta(seconds=RETRY_DELAY_SECONDS * attempt)
    return GATE_OPEN <= nxt.timetz().replace(tzinfo=None) < GATE_CLOSE


def _run_with_retry(handle: TextIO, started: datetime, env: dict[str, str]) -> int:
    """봉 확인 → 스크립트 실행을 게이트 안에서 최대 MAX_ATTEMPTS회 시도한다."""
    day = started.date().isoformat()
    expired_alerted = False
    for attempt in range(1, MAX_ATTEMPTS + 1):
        bars_ok, bars_reason = verify_bars(started.date(), SYMBOLS, _fetch_bar)
        if not bars_ok:
            handle.write(f"[ATTEMPT {attempt}/{MAX_ATTEMPTS}] 봉 확정 실패: {bars_reason}\n")
            transient = bars_reason.startswith(PREFLIGHT_ERROR_PREFIX)
            if transient and retry_allowed(datetime.now(KST), attempt):
                delay = RETRY_DELAY_SECONDS * attempt
                handle.write(f"[RETRY] 수집 실패, {delay}초 후 재시도\n")
                sleep(delay)
                continue
            handle.write(f"[ABORT] 봉 확정 실패, 신호 생성 건너뜀: {bars_reason}\n")
            code = 1 if transient else 2
            handle.write(f"Exit code: {code}\n")
            if transient:
                notify(f"paper scheduler failed exit=1 {day}", env=env)
            else:
                notify(f"scheduler aborted: {bars_reason[:80]}", env=env)
            return code

        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--execute"],
            capture_output=True, text=True, timeout=120, env=env, check=False,
        )
        handle.write(strip_noise(result.stdout))
        stderr = strip_noise(result.stderr)
        if stderr.strip():
            handle.write("\n[STDERR]\n")
            handle.write(stderr)
        handle.write(f"\nExit code: {result.returncode}\n")
        if "[EXPIRED]" in result.stdout and not expired_alerted:
            expired_alerted = True
            notify(f"paper expired pendings on {day}", env=env)
        if result.returncode == 0:
            return 0
        if retry_allowed(datetime.now(KST), attempt):
            delay = RETRY_DELAY_SECONDS * attempt
            handle.write(f"[RETRY] exit {result.returncode}, {delay}초 후 재시도\n")
            sleep(delay)
            continue
        notify(f"paper scheduler failed exit=1 {day}", env=env)
        return 1
    notify(f"paper scheduler failed exit=1 {day}", env=env)
    return 1


def main() -> int:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    if not should_run():
        return 2

    now = datetime.now(KST)
    env = {**os.environ, **load_env_file(ENV_FILE)}
    log_file = LOG_DIR / f"paper_{now.strftime('%Y%m%d')}.log"
    try:
        with log_file.open("a", encoding="utf-8") as handle:
            handle.write(f"\n{'=' * 60}\n[Run {now.isoformat()}]\n")
            code = _run_with_retry(handle, now, env)
    except Exception:
        try:
            with log_file.open("a", encoding="utf-8") as handle:
                handle.write(f"[ERROR] unexpected failure:\n{traceback.format_exc()}")
        except OSError:
            traceback.print_exc()
        # now/env/log_file are bound on every path that reaches this handler:
        # mkdir/should_run/env-load failures raise before the try block.
        notify(f"paper scheduler unexpected error, exit=1 {now.date().isoformat()}", env=env)
        return 1

    _update_latest(log_file)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
