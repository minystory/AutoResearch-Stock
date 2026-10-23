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
"""

import os
import subprocess
import sys
from collections.abc import Callable, Sequence
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import holidays as py_holidays
import pandas as pd

LOG_DIR = Path("/app/logs")
REPORT_DIR = Path("/app/reports/paper_trading")
SCRIPT = Path("/app/scripts/paper_trade.py")
ENV_FILE = Path("/app/.env")

SYMBOLS: tuple[str, ...] = ("005930", "000660", "005380", "000270", "035420")
KST = ZoneInfo("Asia/Seoul")
GATE_OPEN = time(15, 45)
GATE_CLOSE = time(16, 0)
SATURDAY = 5
BAR_LOOKBACK_DAYS = 10

_KOREAN_HOLIDAYS = py_holidays.KR(years=range(2026, 2030))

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
    if current.weekday() >= SATURDAY:
        return False
    if current.date().isoformat() in _KOREAN_HOLIDAYS:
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
    from pykrx import stock  # noqa: PLC0415 — 테스트에서 pykrx import 부작용을 피한다

    day = date(int(ymd[:4]), int(ymd[4:6]), int(ymd[6:8]))
    start = (day - timedelta(days=BAR_LOOKBACK_DAYS)).strftime("%Y%m%d")
    # paper_trade.py와 동일하게 기간 조회를 쓴다. 단일일 조회는 빈 값을 줄 수 있다.
    return stock.get_market_ohlcv(start, ymd, symbol)


def _update_latest(log_file: Path) -> None:
    latest = LOG_DIR / "paper_latest.log"
    try:
        if latest.exists() or latest.is_symlink():
            latest.unlink()
        latest.symlink_to(log_file.name)
    except OSError:
        # 심볼릭 링크를 지원하지 않는 파일시스템에서는 원본 로그만 남긴다.
        pass


def main() -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    if not should_run():
        return

    now = datetime.now(KST)
    env = {**os.environ, **load_env_file(ENV_FILE)}
    log_file = LOG_DIR / f"paper_{now.strftime('%Y%m%d')}.log"
    bars_ok, bars_reason = verify_bars(now.date(), SYMBOLS, _fetch_bar)
    with log_file.open("a", encoding="utf-8") as f:
        f.write(f"\n{'=' * 60}\n[Run {now.isoformat()}]\n")
        if not bars_ok:
            f.write(f"[ABORT] 봉 확정 실패, 신호 생성 건너뜀: {bars_reason}\n")
            f.write("Exit code: 0\n")
        else:
            result = subprocess.run(
                [sys.executable, str(SCRIPT), "--execute"],
                capture_output=True, text=True, timeout=120, env=env, check=False,
            )
            f.write(result.stdout)
            if result.stderr:
                f.write("\n[STDERR]\n")
                f.write(result.stderr)
            f.write(f"\nExit code: {result.returncode}\n")

    _update_latest(log_file)


if __name__ == "__main__":
    main()
