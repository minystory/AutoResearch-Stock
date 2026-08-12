"""S-003 Paper Trading Mode — 실시간 KRX 데이터 → S-003 신호 생성 → Paper Fill.

Usage: py scripts/paper_trade.py [--check-only]
"""

import sys
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
import json
import os


def _load_dotenv(path: str = "/app/.env") -> None:
    """/app/.env를 os.environ에 로드. pykrx import 전에 실행해야 함."""
    p = Path(path)
    if not p.exists():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key.strip(), value)


_load_dotenv()

import pandas as pd
import numpy as np

from pykrx import stock

SYMBOLS = ["005930", "000660", "005380", "000270", "035420"]
LOG_FILE = "reports/paper_trading/log.json"
HOLD_DAYS = 20
INITIAL_CAPITAL = Decimal("10000000")


def fetch_data(symbols, days_back=120):
    """KRX 데이터 수집 (pykrx)."""
    end = date.today()
    start = end - timedelta(days=days_back * 2)  # 넉넉하게
    data = {}
    for sym in symbols:
        try:
            df = stock.get_market_ohlcv(
                start.strftime("%Y%m%d"), end.strftime("%Y%m%d"), sym
            )
            df = df.reset_index()
            df.columns = ["timestamp"] + list(df.columns[1:])
            df["symbol"] = sym
            df["timestamp"] = pd.to_datetime(df["timestamp"])
            data[sym] = df[["timestamp", "symbol", "시가", "고가", "저가", "종가", "거래량"]].rename(
                columns={"시가": "open", "고가": "high", "저가": "low", "종가": "close", "거래량": "volume"}
            )
        except Exception as e:
            print(f"  fetch failed for {sym}: {e}")
    return data


def compute_benchmark_20d(data):
    closes = np.column_stack([np.array(d["close"]) for d in data.values()])
    bench = np.mean(closes, axis=1)
    t = len(bench) - 1
    return round(float((bench[t] / bench[t - 20] - 1) * 100), 2) if t >= 20 else None, round(float(bench[t]), 0)


def compute_signals(data):
    closes_arr = np.column_stack([np.array(d["close"]) for d in data.values()])
    bench = np.mean(closes_arr, axis=1)
    signals = []
    for sym in SYMBOLS:
        d = data[sym]
        c = np.array(d["close"])
        o = np.array(d["open"])
        n = len(c)
        if n < 60:
            continue
        t = n - 1
        r20 = round(float((c[t] / c[t - 20] - 1) * 100), 2) if t >= 20 else 0
        r5 = round(float((c[t] / c[t - 5] - 1) * 100), 2) if t >= 5 else 0
        br20 = round(float((bench[t] / bench[t - 20] - 1) * 100), 2) if t >= 20 else 0
        is_bear = br20 <= -5
        is_entry = not is_bear and r20 > 0 and r5 <= -5
        regime = "BEAR" if is_bear else ("BULL" if br20 > 5 else "NEUTRAL")
        expected_open = round(float(o[-1]), 0) if n > 1 else round(float(c[-1]), 0)
        signal_date = str(d["timestamp"].iloc[t].date())
        exec_date = str((d["timestamp"].iloc[t] + pd.Timedelta(days=1)).date()) if is_entry else None

        signals.append({
            "strategy_id": "S-003",
            "strategy_version": "1.0",
            "status": "FROZEN",
            "symbol": sym,
            "signal_date": signal_date,
            "signal_close": round(float(c[-1]), 0),
            "market_regime": regime,
            "benchmark_20d_return": br20,
            "symbol_20d_return": r20,
            "symbol_5d_return": r5,
            "signal": "ENTRY" if is_entry else ("BEAR_SKIP" if is_bear else "HOLD"),
            "execution_date": exec_date,
            "expected_entry_price": round(float(o[-1]), 0) if is_entry else None,
            "expected_exit_date": str((d["timestamp"].iloc[t] + pd.Timedelta(days=20)).date()) if is_entry else None,
            "data_timestamp": str(d["timestamp"].iloc[t]),
            "data_source": "pykrx",
            "bar_complete": True,
        })
    return signals


def main():
    check_only = "--check-only" in sys.argv
    print(f"\n  S-003 Paper Trading {'(Check Only)' if check_only else ''}")
    print(f"  {date.today()}")

    data = fetch_data(SYMBOLS, days_back=120)
    if not data:
        print("  No data available")
        return

    signals = compute_signals(data)
    entries = [s for s in signals if s["signal"] == "ENTRY"]
    _, bench_close = compute_benchmark_20d(data)
    print(f"  Benchmark close: {bench_close:>,.0f}")
    print(f"  Signals: {len(signals)} scanned, {len(entries)} entries found")
    for s in signals:
        marker = " ← ENTRY" if s["signal"] == "ENTRY" else ""
        print(f"    {s['symbol']:<8} close={s['signal_close']:>8,.0f}  "
              f"r20={s['symbol_20d_return']:>+6.2f}%  r5={s['symbol_5d_return']:>+6.2f}%  "
              f"bench={s['benchmark_20d_return']:>+6.2f}%  [{s['market_regime']}] {s['signal']}{marker}")
        if s["signal"] == "ENTRY":
            print(f"             expected_entry={s['expected_entry_price']:>,.0f}  "
                  f"exec_date={s['execution_date']}  exit_date={s['expected_exit_date']}")

    # Save log
    os.makedirs(os.path.dirname(LOG_FILE), exist_ok=True)
    log_entry = {"date": str(date.today()), "signals": signals, "entries": len(entries)}
    log = []
    if Path(LOG_FILE).exists():
        with open(LOG_FILE) as f:
            log = json.load(f)
    log.append(log_entry)
    with open(LOG_FILE, "w") as f:
        json.dump(log, f, indent=2)
    print(f"  Log saved: {LOG_FILE}")


if __name__ == "__main__":
    main()
