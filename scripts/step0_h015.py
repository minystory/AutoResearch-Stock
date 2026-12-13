"""H-015 Step0 읽기전용 러너: ZLR 순추세 눌림목 전체 결합 카운트·진단 리포트.

IS 구간(2016-04-01~2023-12-31)만 사용하며 OOS는 열람하지 않고 원장에도
기록하지 않는다. 진입식 전체 결합 신호만 GO 근거로 세고, ADTV 미달·거래불가
신호는 "진단용 — GO 판정에 사용 금지" 라벨로만 리포트한다.
"""

from __future__ import annotations

import argparse
import hashlib
import math
import pickle
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import structlog

from src.collector.investor_flow import normalize_datetime_frame_index
from src.research.step0_diagnostics import (
    FixedHorizonResult,
    effective_flat_entries,
    fixed_horizon_returns,
    turnover_drag_estimate,
    yearly_distribution,
    zero_trade_years,
)
from src.research.zlr_signals import classic_cci, zlr_entry_bars

# IS 경계(동결). OOS(2024-01-01 이후)는 절대 읽지 않는다.
IS_START = date(2016, 4, 1)
IS_END = date(2023, 12, 31)
# 클래식 CCI 기간(동결).
CCI_PERIOD = 9
# ADTV 산정 창·하한(동결). 단위: 원.
ADTV_WINDOW = 20
ADTV_FLOOR = 2_000_000_000.0
# 신호 허용 최소 봉 위치(동결).
WARMUP_BARS = 30
# FLAT 가정 탐욕 진입 간격 상한(동결).
MAX_HOLD_DAYS = 20
# 왕복 비용(수수료 0.015%*2 + 슬리피지 0.20%*2, 동결).
ROUNDTRIP_COST = 0.0043
# 고정호라이즌 진단 기간(동결).
HORIZONS = (1, 3, 5, 10, 20)
# GO 최소 effective 건수(동결).
GO_MIN_EFFECTIVE = 60

DEFAULT_ETF_069500 = Path("data/shared_cache/krx_etf/069500.pkl")
DEFAULT_ETF_229200 = Path("data/shared_cache/krx_etf_stage0/229200.pkl")
DEFAULT_OUT = Path("docs/research/h015-step0-20261214.md")

PRICE_COLUMNS = ("open", "high", "low", "close", "volume")
# Step0 대상 ETF 종목 수(동결).
ETF_COUNT = 2
YEARS_PER_DAY = 365.25
DIAGNOSTIC_LABEL = "진단용 — GO 판정에 사용 금지"

logger = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class LoadedFrame:
    """정규화·IS 봉인을 마친 종목별 일봉과 데이터 지문."""

    code: str
    path: Path
    sha256: str
    raw_rows: int
    raw_first: pd.Timestamp
    raw_last: pd.Timestamp
    sealed: pd.DataFrame
    is_rows: int
    is_first: pd.Timestamp
    is_last: pd.Timestamp


@dataclass(frozen=True, slots=True)
class CodeStats:
    """단일 종목의 전체 결합 카운트·진단·고정호라이즌 결과."""

    loaded: LoadedFrame
    raw_days: tuple[pd.Timestamp, ...]
    effective_days: tuple[pd.Timestamp, ...]
    adtv_rejected_days: tuple[pd.Timestamp, ...]
    untradable_rejected_days: tuple[pd.Timestamp, ...]
    yearly: dict[int, int]
    zero_years: list[int]
    fixed: FixedHorizonResult


@dataclass(frozen=True, slots=True)
class Step0Analysis:
    """양 종목 통합 판정까지 포함한 Step0 분석 결과."""

    stats: tuple[CodeStats, ...]
    combined_effective_days: tuple[pd.Timestamp, ...]
    combined_yearly: dict[int, int]
    combined_zero_years: list[int]
    effective_total: int
    per_code_total: int
    years: float
    roundtrips_per_year: float
    turnover_drag: float
    per_code_roundtrips_per_year: float
    per_code_turnover_drag: float
    go: bool


def _sha256_file(path: Path) -> str:
    """파일 바이트의 SHA-256 다이제스트를 반환한다."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _load_etf_frame(code: str, path: Path) -> LoadedFrame:
    """ETF 일봉 피클을 적재·정규화하고 IS_END에서 봉인한다.

    IS_END 이후(OOS) 행이 하나라도 있으면 조용히 절단하지 않고 fail-closed로
    종료한다. IS 이전 예열 봉이 ``WARMUP_BARS`` 미만이어도 종료한다.
    """
    if not path.is_file():
        raise SystemExit(f"[H-015 Step0] ETF 피클이 없습니다: {path}")
    try:
        raw = pd.read_pickle(path)
    except (
        OSError,
        ValueError,
        TypeError,
        EOFError,
        ImportError,
        AttributeError,
        NotImplementedError,
        pickle.UnpicklingError,
    ) as exc:
        raise SystemExit(
            f"[H-015 Step0] ETF 피클 적재 실패: {path} ({type(exc).__name__}: {exc})"
        ) from exc
    if not isinstance(raw, pd.DataFrame):
        raise SystemExit(f"[H-015 Step0] DataFrame이 아닙니다: {path} ({type(raw).__name__})")
    missing = [name for name in PRICE_COLUMNS if name not in raw.columns]
    if missing:
        raise SystemExit(f"[H-015 Step0] 필수 컬럼 누락: {path} {missing}")
    normalized = normalize_datetime_frame_index(raw)
    if normalized.empty:
        raise SystemExit(f"[H-015 Step0] 유효한 날짜 인덱스가 없습니다: {path}")
    if normalized.index.max() > pd.Timestamp(IS_END):
        raise SystemExit(
            f"[H-015 Step0] IS_END({IS_END.isoformat()}) 이후 행이 포함된 피클은 "
            f"사용할 수 없습니다: {path} (마지막 날짜 {normalized.index.max().date()})"
        )
    sealed = normalized
    is_frame = sealed.loc[sealed.index >= pd.Timestamp(IS_START)]
    if is_frame.empty:
        raise SystemExit(f"[H-015 Step0] IS 구간 데이터가 없습니다: {path}")
    context_rows = len(sealed) - len(is_frame)
    if context_rows < WARMUP_BARS:
        raise SystemExit(
            f"[H-015 Step0] IS 이전 예열 봉이 부족합니다: {path} "
            f"(IS 이전 {context_rows}봉 < WARMUP_BARS {WARMUP_BARS})"
        )
    return LoadedFrame(
        code=code,
        path=path,
        sha256=_sha256_file(path),
        raw_rows=len(normalized),
        raw_first=pd.Timestamp(normalized.index[0]),
        raw_last=pd.Timestamp(normalized.index[-1]),
        sealed=sealed,
        is_rows=len(is_frame),
        is_first=pd.Timestamp(is_frame.index[0]),
        is_last=pd.Timestamp(is_frame.index[-1]),
    )


def _numeric_prices(frame: pd.DataFrame) -> pd.DataFrame:
    """OHLCV 컬럼을 float로 강제하고 숫자 아님은 NaN으로 바꾼다."""
    prices = frame.loc[:, list(PRICE_COLUMNS)].copy()
    for column in PRICE_COLUMNS:
        prices[column] = pd.to_numeric(prices[column], errors="coerce").astype(float)
    return prices


def _masked_days(index: pd.DatetimeIndex, mask: pd.Series) -> tuple[pd.Timestamp, ...]:
    """bool 마스크가 True인 행의 타임스탬프를 결정적 순서로 반환한다."""
    return tuple(pd.Timestamp(day) for day in index[mask.to_numpy(dtype=bool)])


def _evaluate_code(loaded: LoadedFrame) -> CodeStats:
    """단일 종목에 전체 결합 필터·이중 카운트·고정호라이즌 진단을 적용한다."""
    prices = _numeric_prices(loaded.sealed)
    typical = (prices["high"] + prices["low"] + prices["close"]) / 3.0
    cci = classic_cci(typical, CCI_PERIOD)
    zlr = zlr_entry_bars(cci)
    adtv = (prices["close"] * prices["volume"]).rolling(ADTV_WINDOW).mean()

    ohlc = prices[["open", "high", "low", "close"]].to_numpy(dtype=float)
    finite_ohlc = np.isfinite(ohlc).all(axis=1)
    tradable = (
        (prices["open"] > 0.0)
        & pd.Series(finite_ohlc, index=prices.index, dtype=bool)
        & (prices["volume"] > 0.0)
    )
    in_is = pd.Series(prices.index >= pd.Timestamp(IS_START), index=prices.index, dtype=bool)
    after_warmup = pd.Series(np.arange(len(prices)) >= WARMUP_BARS, index=prices.index, dtype=bool)
    eligible = zlr & tradable & in_is & after_warmup

    combined = eligible & (adtv >= ADTV_FLOOR)
    # ADTV가 NaN인 신호(NaN 비교는 False)도 하한 미달로 간주해 진단에 포함한다.
    adtv_rejected = eligible & ~(adtv >= ADTV_FLOOR)
    untradable_rejected = zlr & in_is & after_warmup & (adtv >= ADTV_FLOOR) & ~tradable

    raw_days = _masked_days(prices.index, combined)
    effective_days = tuple(
        effective_flat_entries(raw_days, calendar=prices.index, max_hold_days=MAX_HOLD_DAYS)
    )
    yearly = yearly_distribution(list(effective_days))
    fixed = fixed_horizon_returns(
        prices,
        [(day, loaded.code) for day in raw_days],
        HORIZONS,
    )
    return CodeStats(
        loaded=loaded,
        raw_days=raw_days,
        effective_days=effective_days,
        adtv_rejected_days=_masked_days(prices.index, adtv_rejected),
        untradable_rejected_days=_masked_days(prices.index, untradable_rejected),
        yearly=yearly,
        zero_years=zero_trade_years(yearly, IS_START.year, IS_END.year),
        fixed=fixed,
    )


def analyze(loaded_frames: Sequence[LoadedFrame]) -> Step0Analysis:
    """종목별 카운트와 통합 effective·회전율·GO 판정을 계산한다."""
    if len(loaded_frames) != ETF_COUNT:
        raise SystemExit(
            f"[H-015 Step0] 정확히 {ETF_COUNT}종목 필요: {len(loaded_frames)}종목이 전달되었습니다"
        )
    stats = tuple(_evaluate_code(loaded) for loaded in loaded_frames)
    combined_days = tuple(sorted({day for stat in stats for day in stat.effective_days}))
    combined_yearly = yearly_distribution(list(combined_days))
    combined_zero_years = zero_trade_years(combined_yearly, IS_START.year, IS_END.year)
    years = (IS_END - IS_START).days / YEARS_PER_DAY
    effective_total = len(combined_days)
    per_code_total = sum(len(stat.effective_days) for stat in stats)
    roundtrips_per_year = effective_total / years if years > 0.0 else float("nan")
    per_code_roundtrips_per_year = per_code_total / years if years > 0.0 else float("nan")
    return Step0Analysis(
        stats=stats,
        combined_effective_days=combined_days,
        combined_yearly=combined_yearly,
        combined_zero_years=combined_zero_years,
        effective_total=effective_total,
        per_code_total=per_code_total,
        years=years,
        roundtrips_per_year=roundtrips_per_year,
        turnover_drag=turnover_drag_estimate(roundtrips_per_year, ROUNDTRIP_COST),
        per_code_roundtrips_per_year=per_code_roundtrips_per_year,
        per_code_turnover_drag=turnover_drag_estimate(per_code_roundtrips_per_year, ROUNDTRIP_COST),
        go=effective_total >= GO_MIN_EFFECTIVE and not combined_zero_years,
    )


def _format_pct(value: float) -> str:
    """비율을 부호 있는 퍼센트 문자열로 만든다(non-finite는 n/a)."""
    if not math.isfinite(value):
        return "n/a"
    return f"{value * 100.0:+.4f}%"


def _format_years(years: Sequence[int]) -> str:
    """연도 목록을 문자열로 만든다(빈 목록은 없음)."""
    if not years:
        return "없음"
    return ", ".join(str(year) for year in years)


def _append_data_section(lines: list[str], analysis: Step0Analysis) -> None:
    """데이터 파일 지문·행수·기간 표를 추가한다."""
    lines.extend(
        [
            "",
            "## 1. 데이터 파일",
            "",
            "| 코드 | 경로 | SHA-256 |",
            "|---|---|---|",
        ]
    )
    for stat in analysis.stats:
        lines.append(f"| {stat.loaded.code} | `{stat.loaded.path}` | `{stat.loaded.sha256}` |")
    lines.extend(
        [
            "",
            "| 코드 | 정규화 행수 | 정규화 기간 | 봉인 행수(IS_END 이하) "
            "| IS 이전 컨텍스트 행수 | IS 유효 행수 | IS 기간 |",
            "|---|---|---|---|---|---|---|",
        ]
    )
    for stat in analysis.stats:
        loaded = stat.loaded
        lines.append(
            f"| {loaded.code} | {loaded.raw_rows} "
            f"| {loaded.raw_first.date()}~{loaded.raw_last.date()} "
            f"| {len(loaded.sealed)} | {len(loaded.sealed) - loaded.is_rows} "
            f"| {loaded.is_rows} | {loaded.is_first.date()}~{loaded.is_last.date()} |"
        )


def _append_constants_section(lines: list[str]) -> None:
    """동결 상수 전부를 표로 추가한다."""
    rows = (
        ("IS_START", IS_START.isoformat()),
        ("IS_END", IS_END.isoformat()),
        ("CCI_PERIOD", str(CCI_PERIOD)),
        ("ADTV_WINDOW", str(ADTV_WINDOW)),
        ("ADTV_FLOOR", f"{ADTV_FLOOR:,.0f} 원"),
        ("WARMUP_BARS", str(WARMUP_BARS)),
        ("MAX_HOLD_DAYS", str(MAX_HOLD_DAYS)),
        ("ROUNDTRIP_COST", f"{ROUNDTRIP_COST:.4f}"),
        ("HORIZONS", ", ".join(str(horizon) for horizon in HORIZONS)),
        ("GO_MIN_EFFECTIVE", str(GO_MIN_EFFECTIVE)),
    )
    lines.extend(
        [
            "",
            "## 2. 동결 상수",
            "",
            "| 상수 | 값 |",
            "|---|---|",
        ]
    )
    lines.extend(f"| {name} | {value} |" for name, value in rows)


def _append_rules_section(lines: list[str]) -> None:
    """계산 규칙 요약을 추가한다."""
    lines.extend(
        [
            "",
            "## 3. 계산 규칙",
            "",
            "- 전체 결합 신호(ALL): `zlr_entry_bars(cci9)` AND `adtv20 >= ADTV_FLOOR` "
            "AND 거래가능 AND 봉 위치 `>= WARMUP_BARS`, 신호일 ∈ IS.",
            "- 지표: `tp=(high+low+close)/3`, `cci9=classic_cci(tp, 9)`, "
            "`adtv20=(close*volume).rolling(20).mean()`.",
            "- `classic_cci`의 MD는 현재 창의 SMA 하나를 기준으로 창 안 모든 봉의 "
            "절대편차를 평균한 클래식 정의다. `MD == 0`(상수 창)이면 CCI는 0.0이다.",
            "- 거래가능 바(R4): `open > 0` AND OHLC 전부 유한 AND `volume > 0`. "
            "상한가 휴리스틱 없음.",
            "- IS_END 초과(OOS) 행이 하나라도 있으면 조용히 절단하지 않고 "
            "fail-closed로 종료한다. IS 이전 봉은 지표 예열에만 쓰고 신호로 세지 않으며, "
            "IS 이전 예열 봉이 `WARMUP_BARS` 미만이면 종료한다.",
            "- `effective_entry_count`는 raw 신호일을 FLAT 가정 탐욕 진입"
            f"(`max_hold_days={MAX_HOLD_DAYS}`)으로 채택한 수다.",
            "- 고정호라이즌 진입가는 신호 다음 거래일 시가다.",
        ]
    )


def _append_count_section(lines: list[str], analysis: Step0Analysis) -> None:
    """종목별 raw/effective 카운트와 진단 카운트 기계 판독 표를 추가한다."""
    first, second = analysis.stats
    lines.extend(
        [
            "",
            "## 4. 종목별 카운트 (기계 판독)",
            "",
            f"| 항목 | {first.loaded.code} | {second.loaded.code} |",
            "|---|---|---|",
            f"| raw_trigger_count | {len(first.raw_days)} | {len(second.raw_days)} |",
            f"| effective_entry_count | {len(first.effective_days)} "
            f"| {len(second.effective_days)} |",
            f"| adtv_rejected_count | {len(first.adtv_rejected_days)} "
            f"| {len(second.adtv_rejected_days)} |",
            f"| untradable_rejected_count | {len(first.untradable_rejected_days)} "
            f"| {len(second.untradable_rejected_days)} |",
            "",
            f"- 종목별 effective 합(중복 포함): {analysis.per_code_total} "
            f"({first.loaded.code} {len(first.effective_days)} + "
            f"{second.loaded.code} {len(second.effective_days)})",
            f"- 통합 effective_total(두 종목 일자 합집합, 중복일 1회): {analysis.effective_total}",
            f"- 중복(같은 날 양 종목 신호)으로 합집합에서 제거된 건수: "
            f"{analysis.per_code_total - analysis.effective_total}",
        ]
    )


def _append_diagnostic_section(lines: list[str], analysis: Step0Analysis) -> None:
    """R2 라벨이 붙은 ADTV·거래불가 진단 표를 추가한다."""
    first, second = analysis.stats
    lines.extend(
        [
            "",
            f"## 5. ADTV·거래가능 필터 진단 ({DIAGNOSTIC_LABEL})",
            "",
            "아래 수치는 필터 적용 전후를 보여주는 진단값이며 raw/effective/GO 판정에 "
            "포함되지 않는다.",
            "",
            f"| 항목 | {first.loaded.code} | {second.loaded.code} |",
            "|---|---|---|",
            f"| zlr+tradable AND adtv20 < floor | {len(first.adtv_rejected_days)} "
            f"| {len(second.adtv_rejected_days)} |",
            f"| zlr+adtv 통과 AND 거래불가 | {len(first.untradable_rejected_days)} "
            f"| {len(second.untradable_rejected_days)} |",
            "",
            "- zlr+tradable AND adtv20 < floor: ZLR 신호가 났고 거래는 가능하지만 "
            "20일 평균 거래대금이 하한 미달이라 raw에서 제외된 건수. ADTV가 NaN인 "
            "신호(비교 불가)도 하한 미달로 간주해 포함한다.",
            "- zlr+adtv 통과 AND 거래불가: ADTV는 통과했지만 `open <= 0`, 비유한 OHLC, "
            "`volume <= 0` 중 하나로 raw에서 제외된 건수.",
        ]
    )


def _append_yearly_section(lines: list[str], analysis: Step0Analysis) -> None:
    """연도 분포·무신호 연도 표를 추가한다."""
    first, second = analysis.stats
    lines.extend(
        [
            "",
            "## 6. 연도 분포·무신호 연도 (effective 일자 기준)",
            "",
            f"| 연도 | {first.loaded.code} | {second.loaded.code} | 통합(중복일 1회) |",
            "|---|---|---|---|",
        ]
    )
    for year in range(IS_START.year, IS_END.year + 1):
        lines.append(
            f"| {year} | {first.yearly.get(year, 0)} | {second.yearly.get(year, 0)} "
            f"| {analysis.combined_yearly.get(year, 0)} |"
        )
    lines.extend(
        [
            "",
            f"- {first.loaded.code} 무신호 연도: {_format_years(first.zero_years)}",
            f"- {second.loaded.code} 무신호 연도: {_format_years(second.zero_years)}",
            f"- 통합 무신호 연도: {_format_years(analysis.combined_zero_years)}",
        ]
    )


def _append_fixed_horizon_section(lines: list[str], analysis: Step0Analysis) -> None:
    """고정호라이즌 평균·중앙값 표를 추가한다."""
    first, second = analysis.stats
    lines.extend(
        [
            "",
            "## 7. 고정호라이즌 수익률 (진단 전용, 비용 미반영)",
            "",
            "진입가는 신호일 다음 거래일(D+1) 시가, 청산은 D+1+h 거래일 종가다. "
            "게이트가 아닌 진단값이다.",
            "표본은 effective가 아닌 raw 신호일 기준이며, 호라이즌별 표본 수는 h에 따라 "
            "다르다. IS 종료에 가까운 신호는 해당 호라이즌 표본에서 빠진다.",
            "",
            f"| horizon | {first.loaded.code} 평균 | {first.loaded.code} 중앙값 "
            f"| {second.loaded.code} 평균 | {second.loaded.code} 중앙값 |",
            "|---|---|---|---|---|",
        ]
    )
    for horizon in HORIZONS:
        lines.append(
            f"| t+{horizon} "
            f"| {_format_pct(first.fixed.mean_by_horizon[horizon])} "
            f"| {_format_pct(first.fixed.median_by_horizon[horizon])} "
            f"| {_format_pct(second.fixed.mean_by_horizon[horizon])} "
            f"| {_format_pct(second.fixed.median_by_horizon[horizon])} |"
        )


def _append_turnover_section(lines: list[str], analysis: Step0Analysis) -> None:
    """회전율·연간 비용 드래그 추정을 추가한다."""
    lines.extend(
        [
            "",
            "## 8. 회전율·비용 드래그",
            "",
            f"- years = (IS_END - IS_START).days / 365.25 = {analysis.years:.4f}",
            f"- 종목별 effective 합(중복 포함) = {analysis.per_code_total}",
            f"- 통합 effective_total(합집합) = {analysis.effective_total}",
            f"- roundtrips_per_year(종목별 합, 대표값) = {analysis.per_code_total} / "
            f"{analysis.years:.4f} = {analysis.per_code_roundtrips_per_year:.4f}",
            f"- roundtrips_per_year(통합 union, 참고) = {analysis.effective_total} / "
            f"{analysis.years:.4f} = {analysis.roundtrips_per_year:.4f}",
            f"- ROUNDTRIP_COST = {ROUNDTRIP_COST:.4f}",
            f"- turnover_drag_estimate(종목별 합, 대표값) = "
            f"{_format_pct(analysis.per_code_turnover_drag)} (연간 추정)",
            f"- turnover_drag_estimate(통합 union, 참고) = "
            f"{_format_pct(analysis.turnover_drag)} (연간 추정)",
        ]
    )


def _append_verdict_section(lines: list[str], analysis: Step0Analysis) -> None:
    """GO/NOGO 판정과 참고 지표를 추가한다."""
    first, second = analysis.stats
    count_ok = analysis.effective_total >= GO_MIN_EFFECTIVE
    zero_ok = not analysis.combined_zero_years
    lines.extend(
        [
            "",
            "## 9. GO/NOGO 판정",
            "",
            f"- 기준: effective_total >= {GO_MIN_EFFECTIVE} AND 통합 무신호 연도 0개.",
            f"- effective_total(통합 union): {analysis.effective_total} / {GO_MIN_EFFECTIVE} "
            f"→ {'충족' if count_ok else '미달'}.",
            f"- 참고: 종목별 effective 합(중복 포함) {analysis.per_code_total}, "
            f"중복 {analysis.per_code_total - analysis.effective_total}건.",
            f"- 통합 무신호 연도: {_format_years(analysis.combined_zero_years)} "
            f"→ {'충족' if zero_ok else '미달'}.",
            f"- 참고(자동 탈락 아님): t+5 평균 {first.loaded.code} "
            f"{_format_pct(first.fixed.mean_by_horizon[5])}, {second.loaded.code} "
            f"{_format_pct(second.fixed.mean_by_horizon[5])}, "
            f"ROUNDTRIP_COST {_format_pct(ROUNDTRIP_COST)}.",
            f"- 판정: **{'GO' if analysis.go else 'NOGO'}**",
            "",
            "OOS(2024-01-01 이후) 미열람, 원장 미기록.",
        ]
    )


def _render_report(analysis: Step0Analysis) -> str:
    """Step0 분석 결과를 마크다운 리포트 문자열로 렌더링한다."""
    verdict = "GO" if analysis.go else "NOGO"
    lines = [
        "# H-015 Step0 — ZLR 순추세 눌림목 전체 결합 카운트",
        "",
        "> CCI MD 정의 정정 반영(2026-12-14): MD는 현재 창 SMA 기준 창 안 절대편차 평균.",
        "",
        f"- 실행일: {datetime.now(tz=ZoneInfo('Asia/Seoul')).date().isoformat()}",
        f"- 판정: **{verdict}**",
        f"- 범위: IS {IS_START.isoformat()} ~ {IS_END.isoformat()} (OOS 미열람)",
        "- 원장 미기록: `docs/research/experiment_ledger.jsonl`을 수정하지 않았다.",
    ]
    _append_data_section(lines, analysis)
    _append_constants_section(lines)
    _append_rules_section(lines)
    _append_count_section(lines, analysis)
    _append_diagnostic_section(lines, analysis)
    _append_yearly_section(lines, analysis)
    _append_fixed_horizon_section(lines, analysis)
    _append_turnover_section(lines, analysis)
    _append_verdict_section(lines, analysis)
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    """H-015 Step0를 실행해 읽기전용 마크다운 리포트를 생성한다."""
    parser = argparse.ArgumentParser(
        prog="step0_h015",
        description="H-015 ZLR Step0 전체 결합 카운트 (IS 전용, 원장 미기록)",
    )
    parser.add_argument("--etf-069500", type=Path, default=DEFAULT_ETF_069500)
    parser.add_argument("--etf-229200", type=Path, default=DEFAULT_ETF_229200)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)

    loaded = (
        _load_etf_frame("069500", args.etf_069500),
        _load_etf_frame("229200", args.etf_229200),
    )
    analysis = analyze(loaded)
    report = _render_report(analysis)
    out_path: Path = args.out
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(report, encoding="utf-8")
    logger.info(
        "h015_step0_complete",
        out=str(out_path),
        effective_total=analysis.effective_total,
        zero_years=analysis.combined_zero_years,
        go=analysis.go,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
