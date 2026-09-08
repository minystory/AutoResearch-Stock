"""Scheduler: 매 거래일 15:45 KST 이후 paper_trade.py --execute 실행.

장 마감 후 신호 생성 → 포지션 fill/MTM/exit → 로그 저장.
실패해도 다음 거래일에 재시도. 로그만 남기고 중단하지 않음.
"""

import os
import subprocess
import sys
from datetime import date, datetime, time
from pathlib import Path

import holidays as py_holidays

LOG_DIR = Path("/app/logs")
REPORT_DIR = Path("/app/reports/paper_trading")
SCRIPT = Path("/app/scripts/paper_trade.py")
ENV_FILE = Path("/app/.env")

LOG_DIR.mkdir(parents=True, exist_ok=True)
REPORT_DIR.mkdir(parents=True, exist_ok=True)

_KOREAN_HOLIDAYS = py_holidays.KR(years=range(2026, 2030))


def load_env_file(path: Path) -> dict:
    """/app/.env 파싱 — cron은 컨테이너 env를 상속하지 않으므로 직접 로드."""
    env = {}
    if not path.exists():
        return env
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        env[key.strip()] = value.strip().strip('"').strip("'")
    return env


def should_run() -> bool:
    if "--force" in sys.argv:
        return True
    now = datetime.now()
    if now.weekday() >= 5:
        return False
    if date.today().isoformat() in _KOREAN_HOLIDAYS:
        return False
    market_close = time(15, 45)  # 15:30 종가 발표 후 15분 버퍼
    return now.time() >= market_close


def main():
    if not should_run():
        return

    env = {**os.environ, **load_env_file(ENV_FILE)}
    log_file = LOG_DIR / f"paper_{datetime.now().strftime('%Y%m%d')}.log"
    with open(log_file, "a") as f:
        f.write(f"\n{'=' * 60}\n[Run {datetime.now().isoformat()}]\n")
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--execute"],
            capture_output=True, text=True, timeout=120, env=env,
        )
        f.write(result.stdout)
        if result.stderr:
            f.write("\n[STDERR]\n")
            f.write(result.stderr)
        f.write(f"\nExit code: {result.returncode}\n")

    latest = LOG_DIR / "paper_latest.log"
    if latest.exists() or latest.is_symlink():
        latest.unlink()
    latest.symlink_to(log_file.name)


if __name__ == "__main__":
    main()
