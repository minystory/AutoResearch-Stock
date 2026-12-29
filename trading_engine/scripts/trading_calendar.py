"""단일 거래일 캘린더 래퍼 — `trading_engine.krx_calendar` SSOT 재노출 (RT-09).

`Dockerfile.paper`가 `scripts/trading_calendar.py`를 직접 복사하므로 기존 모듈 경로와
심볼을 그대로 유지하면서 실제 구현은 `trading_engine.krx_calendar`로 위임한다.
"""

from __future__ import annotations

import sys
from pathlib import Path

_TE_SRC = Path(__file__).resolve().parent.parent / "src"
if _TE_SRC.is_dir() and str(_TE_SRC) not in sys.path:
    sys.path.insert(0, str(_TE_SRC))

from trading_engine.krx_calendar import (  # noqa: E402
    EXTRA_HOLIDAYS,
    POSITION_YEARS,
    SNAPSHOT_YEARS,
    TEMP_HOLIDAYS,
    WEEKDAY_COUNT,
    add_krx_trading_days,
    next_trading_day,
    next_trading_day_str,
)
from trading_engine.krx_calendar import (  # noqa: E402
    is_krx_trading_day as is_trading_day,
)

__all__ = [
    "EXTRA_HOLIDAYS",
    "POSITION_YEARS",
    "SNAPSHOT_YEARS",
    "TEMP_HOLIDAYS",
    "WEEKDAY_COUNT",
    "add_krx_trading_days",
    "is_trading_day",
    "next_trading_day",
    "next_trading_day_str",
]
