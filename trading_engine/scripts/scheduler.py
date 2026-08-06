"""Scheduler: 매 거래일 15:30 KST 이후 paper_trade.py 실행.

장 마감 후 신호 생성 → 로그 저장.
실패해도 다음 거래일에 재시도. 로그만 남기고 중단하지 않음.
"""

import subprocess
import sys
from datetime import datetime, time
from pathlib import Path

LOG_DIR = Path("/app/logs")
REPORT_DIR = Path("/app/reports/paper_trading")
SCRIPT = Path("/app/scripts/paper_trade.py")

LOG_DIR.mkdir(parents=True, exist_ok=True)
REPORT_DIR.mkdir(parents=True, exist_ok=True)


def should_run() -> bool:
    now = datetime.now()
    if now.weekday() >= 5:
        return False
    market_close = time(15, 30)
    return now.time() >= market_close


def main():
    if not should_run():
        return

    log_file = LOG_DIR / f"paper_{datetime.now().strftime('%Y%m%d')}.log"
    with open(log_file, "w") as f:
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--check-only"],
            capture_output=True, text=True, timeout=120,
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
