"""S-003 Paper Trading Mode — 실시간 KRX 데이터 → S-003 신호 생성 → Paper Fill.

Usage: py scripts/paper_trade.py [--check-only|--execute]
  --check-only (기본): 신호 생성 + PENDING 등록 + OPEN MTM
  --execute:          PENDING fill + D20 EXIT + P&L (수동 검증 후 cron 전환)
"""

import sys
from datetime import date, timedelta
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

import pandas as pd  # noqa: E402  (dotenv를 pykrx보다 먼저 로드해야 함)
import numpy as np  # noqa: E402

from pykrx import stock  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from position_tracker import (  # noqa: E402
    PositionTracker,
    compute_exit_date,
    hit_stop_loss,
    next_trading_day,
)

SYMBOLS = ["005930", "000660", "005380", "000270", "035420"]
LOG_FILE = "/app/reports/paper_trading/signals.json"
POSITIONS_FILE = "/app/reports/paper_trading/positions.json"
TRADES_FILE = "/app/reports/paper_trading/trades.json"
HOLD_DAYS = 20
INITIAL_CAPITAL = Decimal("10000000")

CORPORATE_ACTION_EXCLUSIONS: set[str] = set()


class DataGapError(Exception):
    """수집 종목이 5종목 고정 벤치마크와 불일치할 때 발생. 조용한 벤치마크 변경 방지."""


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
    if set(data) != set(SYMBOLS):
        missing = sorted(set(SYMBOLS) - set(data))
        raise DataGapError(f"partial fetch: missing symbols {','.join(missing)}")
    for sym in SYMBOLS:
        # 거래정지 등으로 0원 이하 봉이 유입되면 신호 계산을 중단한다(임계값 무변경).
        recent = data[sym].tail(21)
        if (recent["open"] <= 0).any() or (recent["close"] <= 0).any():
            raise DataGapError(f"zero-price bars halted: code={sym}")
    closes_arr = np.column_stack([np.array(d["close"]) for d in data.values()])
    bench = np.mean(closes_arr, axis=1)
    signals = []
    for sym in SYMBOLS:
        d = data[sym]
        c = np.array(d["close"])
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
        is_excluded = sym in CORPORATE_ACTION_EXCLUSIONS
        if is_excluded:
            print(f"  [EXCLUDED corp-action] {sym}")
            is_entry = False
        signal_date = str(d["timestamp"].iloc[t].date())
        exec_date = next_trading_day(signal_date) if is_entry else None
        expected_exit_date = compute_exit_date(exec_date, next_trading_day) if is_entry else None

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
            "signal": "HOLD"
            if is_excluded
            else ("ENTRY" if is_entry else ("BEAR_SKIP" if is_bear else "HOLD")),
            "execution_date": exec_date,
            "expected_entry_price": round(float(c[-1]), 0) if is_entry else None,
            "expected_exit_date": expected_exit_date,
            "data_timestamp": str(d["timestamp"].iloc[t]),
            "data_source": "pykrx",
            "bar_complete": True,
        })
    return signals


def main() -> int:
    execute = "--execute" in sys.argv
    print(f"\n  S-003 Paper Trading {'(Execute)' if execute else '(Check Only)'}")
    print(f"  {date.today()}")

    data = fetch_data(SYMBOLS, days_back=120)
    if not data:
        print("  [DATA_GAP] no data available — signals.json not updated")
        return 1

    try:
        signals = compute_signals(data)
    except DataGapError as e:
        print(f"  [DATA_GAP] {e} — signals.json not updated")
        return 1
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

    # Save log (동일 날짜 중복 방지 — cron 5분 간격 실행 대응)
    os.makedirs(os.path.dirname(LOG_FILE), exist_ok=True)
    log_entry = {"date": str(date.today()), "signals": signals, "entries": len(entries)}
    log = []
    if Path(LOG_FILE).exists():
        with open(LOG_FILE) as f:
            log = json.load(f)
    if log and log[-1].get("date") == log_entry["date"]:
        log[-1] = log_entry
    else:
        log.append(log_entry)
    with open(LOG_FILE, "w") as f:
        json.dump(log, f, indent=2)
    print(f"  Log saved: {LOG_FILE}")

    # Position Tracking Layer
    tracker = PositionTracker(POSITIONS_FILE, TRADES_FILE)
    today = str(date.today())
    if execute:
        _execute_positions(tracker, signals, data, today)
    else:
        _observe_positions(tracker, signals, data, today)
    tracker.save()
    print(f"  Positions: {len(tracker.positions)} ({sum(1 for p in tracker.positions if p['status'] == 'OPEN')} OPEN)")
    print(f"  Trades: {len(tracker.trades)}")
    return 0


def _observe_positions(tracker, signals, data, today):
    for s in signals:
        if s["signal"] == "ENTRY":
            pos = tracker.create_entry(s, s["execution_date"])
            if pos:
                print(f"  [PENDING] {pos['symbol']} entry={pos['entry_date']} expected={pos['expected_entry_price']:,.0f}")
    for p in list(tracker.positions):
        if p["status"] == "OPEN" and p["symbol"] in data:
            p["expected_exit_date"] = compute_exit_date(p["entry_date"], next_trading_day)
            close = float(data[p["symbol"]]["close"].iloc[-1])
            tracker.mark_to_market(p["symbol"], close)
            print(f"  [MTM] {p['symbol']} close={close:,.0f} unrealized={p['unrealized_pnl']:,.0f}")


def _execute_positions(tracker, signals, data, today):
    for s in signals:
        if s["signal"] == "ENTRY":
            pos = tracker.create_entry(s, s["execution_date"])
            if pos:
                print(f"  [PENDING] {pos['symbol']} entry={pos['entry_date']} expected={pos['expected_entry_price']:,.0f}")
    for p in list(tracker.positions):
        sym = p["symbol"]
        if sym not in data:
            print(f"  [SKIP] {sym}: no data")
            continue
        last = data[sym]
        today_open = float(last["open"].iloc[-1])
        today_close = float(last["close"].iloc[-1])
        if p["status"] == "PENDING":
            expected = p.get("expected_entry_price")
            if expected and abs(today_open - expected) / expected > 0.20:
                print(f"  [WARN] {sym}: open {today_open:,.0f} deviates >20% from expected {expected:,.0f} — SKIP")
                continue
            pos = tracker.fill_pending(sym, today_open, today, next_trading_day)
            if pos and pos["status"] == "OPEN":
                print(f"  [FILL] {sym} open={today_open:,.0f} actual={pos['actual_entry_price']:,.0f}")
            elif pos and pos["status"] == "EXPIRED":
                print(f"  [EXPIRED] {sym} (open={today_open:,.0f})")
        elif p["status"] == "OPEN":
            p["expected_exit_date"] = compute_exit_date(p["entry_date"], next_trading_day)
            entry = p.get("actual_entry_price")
            if entry is not None and hit_stop_loss(entry, today_close):
                tracker.close_position(sym, today_close, today, reason="STOP")
                print(f"  [STOP] {sym} close={today_close:,.0f} net_pnl={p['net_pnl']:,.0f}")
                continue
            if p["expected_exit_date"] <= today:
                if p["expected_exit_date"] < today:
                    print(f"  [WARN] late exit {sym}: target={p['expected_exit_date']} closed={today}")
                tracker.close_position(sym, today_close, today)
                print(f"  [EXIT] {sym} close={today_close:,.0f} net_pnl={p['net_pnl']:,.0f}")
            else:
                tracker.mark_to_market(sym, today_close)
                print(f"  [MTM] {sym} close={today_close:,.0f} unrealized={p['unrealized_pnl']:,.0f}")


if __name__ == "__main__":
    raise SystemExit(main())
