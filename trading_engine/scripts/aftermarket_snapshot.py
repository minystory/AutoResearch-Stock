"""애프터마켓 병행 관측 - KRX/NXT 종가를 거래소별로 기록한다.

설계: docs/plans/aftermarket_observation_design_v1.md

안전 경계:
- 시세 조회 전용. 주문 TR 상수를 두지 않는다.
- 공식 원장(signals.json, positions.json, trades.json)을 쓰지 않는다.
- 어떤 오류든 종료 코드 0. 관측 실패가 트레이딩 경로를 막지 않는다.

Usage:
  python aftermarket_snapshot.py                 # 오늘 20:05~20:30 1회
  python aftermarket_snapshot.py --force         # 시간 게이트 무시 (수동)
  python aftermarket_snapshot.py --start 2026-08-24 --end 2026-10-21
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol
from zoneinfo import ZoneInfo

import holidays as py_holidays

KST = ZoneInfo("Asia/Seoul")
LOGGER = logging.getLogger("aftermarket")

SYMBOLS = ["005930", "000660", "005380", "000270", "035420"]
MARKETS = {"J": "krx_close", "NX": "nxt_close", "UN": "unified_close"}

QUOTE_PATH = "/uapi/domestic-stock/v1/quotations/inquire-daily-itemchartprice"
QUOTE_TR = "FHKST03010100"
TOKEN_PATH = "/oauth2/tokenP"

REQUEST_INTERVAL_SEC = 1.15
TOKEN_RETRY_WAIT_SEC = 61.0
PARTICIPATION_CAP = 0.01
MAX_DAYS_PER_RUN = 250

# 한국투자증권 온라인 기준 (2025-10-27 조회). 위탁수수료 + 유관기관수수료 합계.
FEE_SCHEDULE: dict[str, Any] = {
    "version": "kis-2025-10-27",
    "krx_rate": 0.000176923,
    "nxt_rate": 0.000162360,
    "tax_rate": 0.0018,
    "note": "NXT 유관기관수수료는 Taker 기준. 요율 변경 시 버전을 올린다.",
}

GATE_OPEN = (20, 5)
GATE_CLOSE = (20, 30)
WEEKDAY_COUNT = 5
CLOSE_MATCH_TOLERANCE = 0.5

_LAST_REQUEST_AT = 0.0
_KOREAN_HOLIDAYS = py_holidays.country_holidays("KR", years=range(2026, 2031))
# position_tracker와 동일한 보정. 라이브러리가 정상 개장일을 휴장으로 오기재하는 경우를 차단.
EXCLUDED_HOLIDAYS = {date(2026, 9, 28)}


@dataclass(frozen=True)
class Scenario:
    """가상 청산 시나리오. 가격·거래소·요율·유동성 기준을 묶는다."""

    name: str
    price_key: str
    venue: str
    rate_key: str
    eligibility_keys: tuple[str, ...]
    volume_key: str
    blocked_reason: str | None = None


@dataclass(frozen=True)
class RunPaths:
    out_dir: Path
    signals: Path
    trades: Path


SCENARIOS: tuple[Scenario, ...] = (
    Scenario("regular_close", "krx_close", "KRX", "krx_rate", ("krx_regular",), "krx_close"),
    Scenario(
        "after_hours_close",
        "krx_close",
        "KRX",
        "krx_rate",
        ("krx_after",),
        "krx_close",
        "counterparty_unknown",
    ),
    Scenario("nxt_after", "nxt_close", "NXT", "nxt_rate", ("nxt_after",), "nxt_close"),
    Scenario(
        "unified_after",
        "unified_close",
        "KRX",
        "krx_rate",
        ("krx_after", "nxt_after"),
        "nxt_close",
    ),
)


# ── 환경 ───────────────────────────────────────────────────


def default_env_file() -> Path:
    container = Path("/app/.env")
    if container.exists():
        return container
    return Path(__file__).resolve().parents[2] / ".env"


def load_env_file(path: Path) -> dict[str, str]:
    env: dict[str, str] = {}
    if not path.exists():
        return env
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        env[key.strip()] = value.strip().strip('"').strip("'")
    return env


def now_kst() -> datetime:
    return datetime.now(KST)


def is_trading_day(day: date) -> bool:
    if day in EXCLUDED_HOLIDAYS:
        return True
    return day.weekday() < WEEKDAY_COUNT and day.isoformat() not in _KOREAN_HOLIDAYS


def in_time_gate(moment: datetime) -> bool:
    current = (moment.hour, moment.minute)
    return GATE_OPEN <= current < GATE_CLOSE


def trading_days(start: date, end: date) -> list[date]:
    days: list[date] = []
    cursor = start
    while cursor <= end:
        if is_trading_day(cursor):
            days.append(cursor)
        cursor += timedelta(days=1)
    return days


# ── HTTP ───────────────────────────────────────────────────


def _throttle() -> None:
    global _LAST_REQUEST_AT  # noqa: PLW0603
    elapsed = time.monotonic() - _LAST_REQUEST_AT
    if elapsed < REQUEST_INTERVAL_SEC:
        time.sleep(REQUEST_INTERVAL_SEC - elapsed)
    _LAST_REQUEST_AT = time.monotonic()


def _request_json(
    url: str,
    *,
    payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 20.0,
) -> dict[str, Any]:
    _throttle()
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    method = "POST" if body else "GET"
    request = urllib.request.Request(url, data=body, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code}: {detail[:200]}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"network error: {exc.reason}") from exc
    try:
        data = json.loads(raw.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise RuntimeError("응답 본문 해석 실패") from exc
    if not isinstance(data, dict):
        raise RuntimeError("unexpected response type")
    return data


class QuoteSource(Protocol):
    """시세 조회 최소 인터페이스. 테스트 대체 구현을 허용한다."""

    def daily_bar(self, symbol: str, market: str, start: str, end: str) -> dict[str, Any]: ...


class KisQuoteClient:
    """KIS 시세 조회 전용 클라이언트. 주문 기능 없음."""

    def __init__(self, app_key: str, app_secret: str, base_url: str) -> None:
        self._app_key = app_key
        self._app_secret = app_secret
        self._base = base_url.rstrip("/")
        self._token: str | None = None

    def _headers(self, tr_id: str) -> dict[str, str]:
        return {
            "authorization": f"Bearer {self._token}",
            "appkey": self._app_key,
            "appsecret": self._app_secret,
            "tr_id": tr_id,
            "custtype": "P",
            "content-type": "application/json; charset=utf-8",
        }

    def issue_token(self) -> str:
        payload = {
            "grant_type": "client_credentials",
            "appkey": self._app_key,
            "appsecret": self._app_secret,
        }
        last_error = ""
        for attempt in range(2):
            try:
                data = _request_json(
                    f"{self._base}{TOKEN_PATH}",
                    payload=payload,
                    headers={"content-type": "application/json; charset=utf-8"},
                )
            except RuntimeError as exc:
                last_error = str(exc)
                if "EGW00133" in last_error and attempt == 0:
                    LOGGER.warning("토큰 발급 제한 - %.0f초 대기 후 재시도", TOKEN_RETRY_WAIT_SEC)
                    time.sleep(TOKEN_RETRY_WAIT_SEC)
                    continue
                raise
            token = data.get("access_token")
            if not isinstance(token, str) or not token:
                last_error = f"access_token 없음: {data.get('error_description')}"
                raise RuntimeError(last_error)
            self._token = token
            return token
        raise RuntimeError(last_error or "token issuance failed")

    def daily_bar(self, symbol: str, market: str, start: str, end: str) -> dict[str, Any]:
        if self._token is None:
            self.issue_token()
        query = urllib.parse.urlencode(
            {
                "FID_COND_MRKT_DIV_CODE": market,
                "FID_INPUT_ISCD": symbol,
                "FID_INPUT_DATE_1": start,
                "FID_INPUT_DATE_2": end,
                "FID_PERIOD_DIV_CODE": "D",
                "FID_ORG_ADJ_PRC": "0",
            }
        )
        data = _request_json(f"{self._base}{QUOTE_PATH}?{query}", headers=self._headers(QUOTE_TR))
        if str(data.get("rt_cd")) != "0":
            raise RuntimeError(f"rt_cd={data.get('rt_cd')} msg={data.get('msg1')}")
        rows = data.get("output2")
        if not isinstance(rows, list):
            raise RuntimeError("output2 없음")
        for row in rows:
            if isinstance(row, dict) and str(row.get("stck_bsop_date")) == end:
                return row
        raise RuntimeError(f"해당 날짜 봉 없음: {end}")


# ── 스냅샷 ─────────────────────────────────────────────────


def _to_int(value: Any) -> int:
    if value is None or value == "":
        return 0
    return int(float(str(value).replace(",", "")))


def _failure(symbol: str, market: str, message: str) -> dict[str, str]:
    return {"symbol": symbol, "market": market, "error": message}


def build_snapshot(
    client: QuoteSource,
    target: date,
    symbols: list[str],
    *,
    signals: dict[str, float] | None = None,
) -> dict[str, Any]:
    """대상일의 거래소별 종가·거래량을 수집한다. 실패는 기록만 한다."""
    day = target.strftime("%Y%m%d")
    records: dict[str, dict[str, Any]] = {}
    errors: list[dict[str, str]] = []

    for symbol in symbols:
        bars: dict[str, dict[str, Any]] = {}
        for market in MARKETS:
            try:
                bars[market] = client.daily_bar(symbol, market, day, day)
            except RuntimeError as exc:
                errors.append(_failure(symbol, market, str(exc)))
        if not bars:
            continue

        closes = {MARKETS[m]: _to_int(row.get("stck_clpr")) for m, row in bars.items()}
        volumes = {MARKETS[m]: _to_int(row.get("acml_vol")) for m, row in bars.items()}
        j_vol = volumes.get("krx_close", 0)
        nx_vol = volumes.get("nxt_close", 0)
        un_vol = volumes.get("unified_close", 0)

        recorded = (signals or {}).get(symbol)
        j_close = closes.get("krx_close")
        match: bool | None = None
        if recorded is not None and j_close is not None:
            match = abs(recorded - float(j_close)) < CLOSE_MATCH_TOLERANCE

        volume_consistent: bool | None = None
        if len(bars) == len(MARKETS):
            volume_consistent = (j_vol + nx_vol) == un_vol

        records[symbol] = {
            "eligibility": {
                "krx_regular": j_vol > 0,
                "krx_after": j_vol > 0,
                "krx_after_confidence": "medium",
                "nxt_after": nx_vol > 0,
                "nxt_source": "nx_volume",
            },
            "prices": closes,
            "volumes": volumes,
            "volume_consistent": volume_consistent,
            "recorded_close_1545": recorded,
            "regular_close_match": match,
        }

    return {
        "date": target.isoformat(),
        "collected_at": now_kst().isoformat(timespec="seconds"),
        "source": f"KIS:{QUOTE_TR}",
        "fee_schedule": FEE_SCHEDULE,
        "symbols": records,
        "errors": errors,
    }


def load_recorded_closes(path: Path, target: date) -> dict[str, float]:
    """signals.json에서 대상일 15:45 기록 종가를 읽는다. 읽기 전용."""
    if not path.exists():
        return {}
    try:
        entries = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}
    if not isinstance(entries, list):
        return {}
    result: dict[str, float] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        for signal in entry.get("signals", []):
            if not isinstance(signal, dict):
                continue
            if signal.get("signal_date") != target.isoformat():
                continue
            if "symbol" in signal and "signal_close" in signal:
                result[str(signal["symbol"])] = float(signal["signal_close"])
    return result


# ── 가상 손익 ──────────────────────────────────────────────


def round_cost(amount: float, rate: float) -> float:
    return round(amount * rate, 2)


def compute_shadow(
    entry_price: float,
    exit_price: float,
    quantity: int,
    sell_rate: float,
    fee_schedule: dict[str, Any] | None = None,
) -> dict[str, float]:
    """진입은 KRX 정규장, 청산은 시나리오 거래소 요율로 계산한다."""
    schedule = fee_schedule or FEE_SCHEDULE
    buy_amount = entry_price * quantity
    sell_amount = exit_price * quantity
    buy_fee = round_cost(buy_amount, float(schedule["krx_rate"]))
    sell_fee = round_cost(sell_amount, sell_rate)
    tax = round_cost(sell_amount, float(schedule["tax_rate"]))
    gross = round(sell_amount - buy_amount, 2)
    total_cost = round(buy_fee + sell_fee + tax, 2)
    return {
        "buy_amount": round(buy_amount, 2),
        "sell_amount": round(sell_amount, 2),
        "buy_fee": buy_fee,
        "sell_fee": sell_fee,
        "tax": tax,
        "total_cost": total_cost,
        "gross_pnl": gross,
        "net_pnl": round(gross - total_cost, 2),
    }


def build_shadow(
    record: dict[str, Any],
    trades_path: Path,
    fee_schedule: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """당일 청산된 거래에 대해 시나리오별 가상 손익을 계산한다."""
    if not trades_path.exists():
        return []
    try:
        payload = json.loads(trades_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return []
    trades = payload.get("trades", []) if isinstance(payload, dict) else []
    schedule = fee_schedule or FEE_SCHEDULE
    results: list[dict[str, Any]] = []

    for trade in trades:
        if not isinstance(trade, dict) or trade.get("exit_date") != record["date"]:
            continue
        symbol = str(trade.get("symbol", ""))
        snap = record["symbols"].get(symbol)
        if not snap:
            continue
        entry_price = trade.get("actual_entry_price")
        quantity = trade.get("quantity")
        if not isinstance(entry_price, (int, float)) or not isinstance(quantity, int):
            continue

        prices = snap["prices"]
        volumes = snap["volumes"]
        eligibility = snap["eligibility"]

        for scenario in SCENARIOS:
            price = prices.get(scenario.price_key)
            eligible = any(eligibility.get(key) for key in scenario.eligibility_keys)
            if not eligible or not price:
                results.append(
                    {
                        "symbol": symbol,
                        "scenario": scenario.name,
                        "venue": scenario.venue,
                        "executable": False,
                        "reason": "not_eligible",
                    }
                )
                continue
            cap = int(volumes[scenario.volume_key] * PARTICIPATION_CAP)
            executable = quantity <= cap
            item: dict[str, Any] = {
                "symbol": symbol,
                "scenario": scenario.name,
                "venue": scenario.venue,
                "exit_price": price,
                "quantity": quantity,
                "executable": executable,
                "liquidity_cap": cap,
                "not_for_performance": True,
            }
            if scenario.blocked_reason is not None:
                item["executable"] = False
                item["reason"] = scenario.blocked_reason
            elif not executable:
                item["reason"] = "liquidity_cap_exceeded"
            else:
                rate = float(schedule[scenario.rate_key])
                item.update(
                    compute_shadow(float(entry_price), float(price), quantity, rate, schedule)
                )
            results.append(item)
    return results


# ── 저장 ───────────────────────────────────────────────────


def atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def merge_stability(path: Path, record: dict[str, Any]) -> dict[str, Any]:
    """같은 날짜 재실행 시 첫 관측값과 비교해 안정성을 기록한다."""
    if not path.exists():
        record["first_collected_at"] = record["collected_at"]
        record["stable"] = None
        return record
    try:
        previous = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return record
    first_prices = {
        symbol: value.get("prices")
        for symbol, value in previous.get("symbols", {}).items()
        if isinstance(value, dict)
    }
    current_prices = {
        symbol: value.get("prices")
        for symbol, value in record["symbols"].items()
        if isinstance(value, dict)
    }
    record["first_collected_at"] = previous.get("first_collected_at", previous.get("collected_at"))
    record["stable"] = first_prices == current_prices
    if not record["stable"]:
        record["previous_prices"] = first_prices
    return record


def output_path(out_dir: Path, target: date) -> Path:
    return out_dir / f"{target.isoformat()}.json"


# ── 실행 ───────────────────────────────────────────────────


def run_single(
    client: QuoteSource,
    target: date,
    paths: RunPaths,
    *,
    dry_run: bool,
) -> dict[str, Any]:
    signals = load_recorded_closes(paths.signals, target)
    record = build_snapshot(client, target, SYMBOLS, signals=signals)
    record["shadow"] = build_shadow(record, paths.trades)
    path = output_path(paths.out_dir, target)
    if not dry_run:
        record = merge_stability(path, record)
        atomic_write_json(path, record)
    return record


def run_range(
    client: QuoteSource,
    days: list[date],
    out_dir: Path,
    *,
    force: bool,
    dry_run: bool,
) -> dict[str, int]:
    stats = {"written": 0, "skipped": 0, "failed_symbols": 0}
    for target in days:
        path = output_path(out_dir, target)
        if path.exists() and not force:
            stats["skipped"] += 1
            continue
        record = build_snapshot(client, target, SYMBOLS)
        stats["failed_symbols"] += len(record["errors"])
        if not dry_run:
            atomic_write_json(path, record)
        stats["written"] += 1
        LOGGER.info("%s 저장 (오류 %d건)", target, len(record["errors"]))
    return stats


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="KRX/NXT 애프터마켓 종가 관측")
    parser.add_argument("--date", help="대상일 YYYY-MM-DD (기본: 오늘)")
    parser.add_argument("--start", help="범위 시작일 YYYY-MM-DD")
    parser.add_argument("--end", help="범위 종료일 YYYY-MM-DD")
    parser.add_argument("--out-dir", default="/app/reports/paper_trading/aftermarket")
    parser.add_argument("--signals", default="/app/reports/paper_trading/signals.json")
    parser.add_argument("--trades", default="/app/reports/paper_trading/trades.json")
    parser.add_argument("--env-file", default=str(default_env_file()))
    parser.add_argument("--force", action="store_true", help="시간 게이트·기존 파일 무시")
    parser.add_argument("--dry-run", action="store_true")
    return parser.parse_args(argv)


def _execute(args: argparse.Namespace) -> None:
    out_dir = Path(args.out_dir)
    if (out_dir / "DISABLED").exists():
        LOGGER.info("DISABLED 파일 존재 - 종료")
        return

    moment = now_kst()
    if not args.force and not args.start and not in_time_gate(moment):
        LOGGER.info("실행 시간 아님 (%s) - 종료", moment.strftime("%H:%M"))
        return

    target = date.fromisoformat(args.date) if args.date else moment.date()
    if not args.start and not args.force and not is_trading_day(target):
        LOGGER.info("휴장일 - 종료 (%s)", target)
        return

    env = load_env_file(Path(args.env_file))
    required = ("KIS_APP_KEY", "KIS_APP_SECRET", "KIS_BASE_URL")
    missing = [key for key in required if not env.get(key)]
    if missing:
        LOGGER.error("환경변수 누락: %s", ", ".join(missing))
        return

    client = KisQuoteClient(env["KIS_APP_KEY"], env["KIS_APP_SECRET"], env["KIS_BASE_URL"])
    try:
        client.issue_token()
    except RuntimeError as exc:
        LOGGER.error("토큰 발급 실패: %s", exc)
        return

    if args.start:
        start = date.fromisoformat(args.start)
        raw_end = args.end or args.date or moment.date().isoformat()
        end = date.fromisoformat(raw_end)
        # 당일 애프터마켓은 20:00에 끝난다. 범위 모드에서는 확정된 과거 날짜만 수집한다.
        if end >= moment.date():
            end = moment.date() - timedelta(days=1)
        days = trading_days(start, end)[:MAX_DAYS_PER_RUN]
        stats = run_range(client, days, out_dir, force=args.force, dry_run=args.dry_run)
        LOGGER.info("범위 완료: %s", stats)
        return

    paths = RunPaths(out_dir=out_dir, signals=Path(args.signals), trades=Path(args.trades))
    record = run_single(client, target, paths, dry_run=args.dry_run)
    LOGGER.info(
        "%s 완료: 종목 %d, 오류 %d, 가상손익 %d",
        target,
        len(record["symbols"]),
        len(record["errors"]),
        len(record["shadow"]),
    )


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        stream=sys.stdout,
    )
    args = parse_args(argv)
    try:
        _execute(args)
    except Exception:  # 관측 실패가 트레이딩 경로를 막지 않는다
        LOGGER.exception("관측 실패 - 종료 코드 0")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
