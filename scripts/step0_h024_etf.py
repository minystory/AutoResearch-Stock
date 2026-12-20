"""H-024 KRX 섹터·스타일 ETF Step0 읽기전용 진단(IS 봉인, 원장 미기록).

- 입력: `scripts/collect_h024_etf_step0.py`가 수집한 IS(`<= 2023-12-31`) ETF 일봉.
- 산출: 유동성·상장 이력·ADTV20 커버리지, 신호별 Rank IC(HAC t), 상위/하위
  고정호라이즌 스프레드, 회전비용 추정, 국면(분산·시장추세) 조건부 진단.
- OOS(`2024+`) 데이터는 적재 즉시 `SystemExit`로 차단하며 실험 원장에 기록하지 않는다.
"""

# ruff: noqa: PLR2004

from __future__ import annotations

import argparse
import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import structlog

from scripts.collect_h024_etf_step0 import CANDIDATES, EtfCandidate
from src.collector.investor_flow import normalize_datetime_frame_index

IS_START = date(2016, 8, 1)
IS_END = date(2023, 12, 31)
ADTV_FLOORS = (2_000_000_000.0, 3_000_000_000.0, 5_000_000_000.0)
ROUNDTRIP_COST = 2.0 * (0.00015 + 0.002)  # ETF 매도세 0.0% 포함 왕복 비용
MIN_HISTORY_BARS = 200
HORIZONS = (5, 20, 60)
TOP_K = 3
REBALANCE_DAYS = 20
DEFAULT_CACHE_DIR = Path("data/shared_cache/krx_etf_h024_is")
DEFAULT_BENCH = Path("data/shared_cache/krx_etf/102110.pkl")
DEFAULT_OUT_MD = Path("docs/research/h024-step0-20261220.md")
DEFAULT_OUT_JSON = Path("docs/research/h024-step0-20261220.json")
LOAD_EXCEPTIONS = (
    OSError,
    EOFError,
    ValueError,
    TypeError,
    KeyError,
    AttributeError,
    NotImplementedError,
)
logger = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class LiquidityRow:
    """후보 ETF 1종의 유동성·상장 이력 요약."""

    code: str
    name: str
    category: str
    rows: int
    first: str
    last: str
    missing_days: int
    adtv20_median_krw: float
    coverage_20eok: float
    coverage_30eok: float
    coverage_50eok: float


def _load_is_frame(path: Path, *, label: str) -> pd.DataFrame:
    if not path.is_file():
        raise SystemExit(f"[H-024 Step0] 파일 부재({label}): {path}")
    try:
        raw = pd.read_pickle(path)
    except LOAD_EXCEPTIONS as exc:
        raise SystemExit(f"[H-024 Step0] 피클 적재 실패({label}): {path} ({exc})") from exc
    if not isinstance(raw, pd.DataFrame) or raw.empty:
        raise SystemExit(f"[H-024 Step0] 유효하지 않은 DataFrame({label}): {path}")
    missing = [c for c in ("open", "high", "low", "close", "volume") if c not in raw.columns]
    if missing:
        raise SystemExit(f"[H-024 Step0] 필수 컬럼 누락({label}): {missing}")
    norm = normalize_datetime_frame_index(raw)
    if norm.empty:
        raise SystemExit(f"[H-024 Step0] 유효 날짜 없음({label}): {path}")
    if norm.index.max().date() > IS_END:
        raise SystemExit(
            f"[H-024 Step0] OOS 행 탐지({label}): {norm.index.max().date()} > {IS_END}"
        )
    out = norm.loc[:, ["open", "high", "low", "close", "volume"]].copy()
    for col in out.columns:
        out[col] = pd.to_numeric(out[col], errors="coerce").astype(float)
    return out[~out.index.duplicated(keep="last")].sort_index()


def load_candidate_frames(
    cache_dir: Path,
    *,
    candidates: Sequence[EtfCandidate] = CANDIDATES,
) -> tuple[dict[str, pd.DataFrame], dict[str, EtfCandidate]]:
    """후보 ETF IS 일봉을 적재하고 후보 메타데이터를 반환한다."""
    frames: dict[str, pd.DataFrame] = {}
    meta: dict[str, EtfCandidate] = {}
    for cand in candidates:
        path = cache_dir / f"{cand.code}.pkl"
        if not path.is_file():
            continue
        frames[cand.code] = _load_is_frame(path, label=cand.code)
        meta[cand.code] = cand
    if not frames:
        raise SystemExit(f"[H-024 Step0] 수집된 후보 ETF가 없습니다: {cache_dir}")
    return frames, meta


def liquidity_table(
    frames: Mapping[str, pd.DataFrame],
    meta: Mapping[str, EtfCandidate],
    bench_calendar: pd.DatetimeIndex,
) -> list[LiquidityRow]:
    """평가창 기준 ADTV20 커버리지와 상장 이력 요약을 계산한다."""
    rows: list[LiquidityRow] = []
    for code in sorted(frames):
        frame = frames[code]
        close = frame["close"].astype(float)
        volume = frame["volume"].astype(float)
        turnover = (close * volume).where(close > 0.0)
        adtv20 = turnover.rolling(20, min_periods=20).mean()
        eval_cal = bench_calendar[
            (bench_calendar >= pd.Timestamp(IS_START)) & (bench_calendar <= pd.Timestamp(IS_END))
        ]
        present = eval_cal.intersection(frame.index)
        adtv_eval = adtv20.reindex(present).dropna()
        n_cal = len(eval_cal)
        denom = max(n_cal, 1)
        cov = [
            float((adtv_eval.reindex(present) >= floor).fillna(False).sum()) / denom
            for floor in ADTV_FLOORS
        ]
        cand = meta[code]
        rows.append(
            LiquidityRow(
                code=code,
                name=cand.name,
                category=cand.category,
                rows=len(frame),
                first=frame.index.min().date().isoformat(),
                last=frame.index.max().date().isoformat(),
                missing_days=int(n_cal - len(present)),
                adtv20_median_krw=float(adtv_eval.median()) if len(adtv_eval) else 0.0,
                coverage_20eok=cov[0],
                coverage_30eok=cov[1],
                coverage_50eok=cov[2],
            )
        )
    return rows


def _newey_west_t(values: np.ndarray, *, lag: int = 5) -> tuple[float, float]:
    """평균의 Newey-West HAC 표준오차와 t-통계량을 계산한다."""
    clean = values[np.isfinite(values)]
    n = len(clean)
    if n < 3:
        return float("nan"), float("nan")
    mean = float(np.mean(clean))
    centered = clean - mean
    gamma0 = float(np.dot(centered, centered) / n)
    var = gamma0
    for k in range(1, min(lag, n - 1) + 1):
        weight = 1.0 - k / (lag + 1.0)
        gamma_k = float(np.dot(centered[k:], centered[:-k]) / n)
        var += 2.0 * weight * gamma_k
    if var <= 0.0 or not math.isfinite(var):
        return mean, float("nan")
    se = math.sqrt(var / n)
    return mean, mean / se if se > 0.0 else float("nan")


def _rank_ic_series(signal: pd.DataFrame, forward: pd.DataFrame) -> pd.Series:
    """일별 횡단면 Spearman Rank IC 시계열을 계산한다."""
    common_idx = signal.index.intersection(forward.index)
    ics: dict[pd.Timestamp, float] = {}
    for ts in common_idx:
        s = signal.loc[ts]
        f = forward.loc[ts]
        pair = pd.DataFrame({"s": s, "f": f}).dropna()
        if len(pair) < 5:
            continue
        if pair["s"].nunique() < 3 or pair["f"].nunique() < 3:
            continue
        ics[pd.Timestamp(ts)] = float(pair["s"].rank().corr(pair["f"].rank()))
    return pd.Series(ics, dtype=float).sort_index()


def _forward_returns(closes: pd.DataFrame, horizon: int) -> pd.DataFrame:
    return closes.shift(-horizon) / closes - 1.0


def _basket_spread(
    score: pd.DataFrame,
    forward_excess: pd.DataFrame,
    *,
    top_k: int = TOP_K,
    rebalance_days: int = REBALANCE_DAYS,
) -> tuple[float, float, float]:
    """리밸런스일 상위 K 평균 초과수익(평균·HAC t·연 회전율 추정)."""
    dates = score.index.intersection(forward_excess.index)
    selected_dates = dates[:: max(1, rebalance_days)]
    excess_vals: list[float] = []
    prev: set[str] = set()
    turnovers: list[float] = []
    for ts in selected_dates:
        row = score.loc[ts].dropna()
        if len(row) < top_k:
            continue
        top = list(row.nlargest(top_k).index)
        fwd = forward_excess.loc[ts].reindex(top).dropna()
        if fwd.empty:
            continue
        selected = set(fwd.index)
        if prev:
            turnovers.append(len(selected.symmetric_difference(prev)) / max(len(selected), 1))
        prev = selected
        excess_vals.append(float(fwd.mean()))
    arr = np.asarray(excess_vals, dtype=float)
    mean, t_stat = _newey_west_t(arr, lag=5)
    avg_turnover = float(np.mean(turnovers)) if turnovers else 0.0
    annual_turnover = avg_turnover * (252.0 / rebalance_days)
    return mean, t_stat, annual_turnover


def signal_diagnostics(
    frames: Mapping[str, pd.DataFrame],
    bench: pd.DataFrame,
    *,
    eligible: Sequence[str],
) -> dict[str, Any]:
    """IS 평가창에서 후보 신호별 Rank IC·상위 바스켓 스프레드·국면 조건부 진단."""
    calendar = bench.index[
        (bench.index >= pd.Timestamp(IS_START)) & (bench.index <= pd.Timestamp(IS_END))
    ]
    closes = pd.DataFrame(
        {code: frames[code]["close"].reindex(calendar).astype(float) for code in eligible}
    ).reindex(calendar)
    returns = closes.pct_change(fill_method=None)
    bench_close = bench["close"].astype(float).reindex(calendar)
    bench_fwd = {
        h: (bench_close.shift(-h) / bench_close - 1.0) for h in HORIZONS
    }

    signals: dict[str, pd.DataFrame] = {
        "mom_20": closes / closes.shift(20) - 1.0,
        "mom_60": closes / closes.shift(60) - 1.0,
        "mom_120": closes / closes.shift(120) - 1.0,
        "mom_252_skip21": closes / closes.shift(252) - 1.0,
        "riskadj_mom_60_vol20": (closes / closes.shift(60) - 1.0)
        / (returns.rolling(20, min_periods=20).std(ddof=1) * math.sqrt(252.0)),
        "riskadj_mom_126_vol60": (closes / closes.shift(126) - 1.0)
        / (returns.rolling(60, min_periods=60).std(ddof=1) * math.sqrt(252.0)),
        "rev_5": -(closes / closes.shift(5) - 1.0),
        "rev_20": -(closes / closes.shift(20) - 1.0),
    }
    if "mom_252_skip21" in signals:
        signals["mom_252_skip21"] = closes.shift(21) / closes.shift(252) - 1.0

    dispersion = signals["mom_60"].std(axis=1)
    disp_median = float(dispersion.median())
    market_ok = bench_close > bench_close.rolling(200, min_periods=200).mean()

    results: dict[str, Any] = {}
    for name, sig in signals.items():
        ic_by_h: dict[str, Any] = {}
        for h in HORIZONS:
            fwd = _forward_returns(closes, h)
            fwd_excess = fwd.sub(bench_fwd[h], axis=0)
            ic = _rank_ic_series(sig, fwd)
            mean_ic, t_ic = _newey_west_t(ic.to_numpy(dtype=float), lag=min(max(h, 5), 10))
            spread_mean, spread_t, turnover = _basket_spread(sig, fwd_excess)
            ic_by_h[str(h)] = {
                "rank_ic_mean": round(mean_ic, 4) if math.isfinite(mean_ic) else None,
                "rank_ic_t": round(t_ic, 2) if math.isfinite(t_ic) else None,
                "top3_excess_mean_pct": round(spread_mean * 100.0, 4)
                if math.isfinite(spread_mean)
                else None,
                "top3_excess_t": round(spread_t, 2) if math.isfinite(spread_t) else None,
                "annual_turnover_20d": round(turnover, 2),
                "turnover_cost_drag_pct": round(turnover * ROUNDTRIP_COST * 100.0, 3),
            }
        # 고분산/저분산 국면별 20일 Rank IC 평균
        fwd20 = _forward_returns(closes, 20)
        ic20 = _rank_ic_series(sig, fwd20)
        high_disp = ic20[dispersion.reindex(ic20.index) >= disp_median]
        low_disp = ic20[dispersion.reindex(ic20.index) < disp_median]
        bull_ic = ic20[market_ok.reindex(ic20.index).fillna(False)]
        bear_ic = ic20[~market_ok.reindex(ic20.index).fillna(False)]
        results[name] = {
            "horizons": ic_by_h,
            "ic20_high_dispersion": round(float(high_disp.mean()), 4) if len(high_disp) else None,
            "ic20_low_dispersion": round(float(low_disp.mean()), 4) if len(low_disp) else None,
            "ic20_bench_above_ma200": round(float(bull_ic.mean()), 4) if len(bull_ic) else None,
            "ic20_bench_below_ma200": round(float(bear_ic.mean()), 4) if len(bear_ic) else None,
        }
    return {
        "eval_start": IS_START.isoformat(),
        "eval_end": IS_END.isoformat(),
        "eval_days": len(calendar),
        "universe_count": len(eligible),
        "dispersion_median": round(disp_median, 4),
        "signals": results,
    }


def _write_markdown(
    out_md: Path,
    liquidity: Sequence[LiquidityRow],
    diagnostics: Mapping[str, Any] | None,
    *,
    eligible_universe: Sequence[str],
    decision: str,
) -> None:
    if diagnostics is None:
        lines = [
            "# H-024 KRX 섹터·스타일 ETF Step0 진단 (IS 봉인)",
            "",
            f"- 판정: **{decision}**",
            "- 사유: 후보 섹터·스타일 ETF 중 `H-011+` 필수 유동성 하한"
            "(`ADTV20 ≥ 20억 원` & IS 전 구간 100% 커버리지) 충족 종목 0종.",
            "- OOS `2024+` 미열람, 실험 원장 미기록(0-trial).",
            "",
        ]
    else:
        lines = [
            "# H-024 KRX 섹터·스타일 ETF Step0 진단 (IS 봉인)",
            "",
            f"- 판정: **{decision}**",
            f"- IS 평가창: `{diagnostics['eval_start']} ~ {diagnostics['eval_end']}` "
            f"(`{diagnostics['eval_days']}`거래일)",
            f"- 평가 유동성 유니버스: `{diagnostics['universe_count']}`종 "
            f"({', '.join(eligible_universe)})",
            "- OOS `2024+` 미열람, 실험 원장 미기록(0-trial).",
            "",
        ]
    lines += [
        "## 1. 유동성·상장 이력 (ADTV20 커버리지, IS 평가창)",
        "",
        "| 코드 | 이름 | 구분 | 행 | 상장/최초 | 마지막 | 결측일 | "
        "ADTV20 중앙(억원) | ≥20억 | ≥30억 | ≥50억 |",
        "|---|---|---|---:|---|---|---:|---:|---:|---:|---:|",
    ]
    for row in liquidity:
        lines.append(
            f"| {row.code} | {row.name} | {row.category} | {row.rows} | {row.first} | "
            f"{row.last} | {row.missing_days} | {row.adtv20_median_krw / 1e8:.1f} | "
            f"{row.coverage_20eok:.3f} | {row.coverage_30eok:.3f} | "
            f"{row.coverage_50eok:.3f} |"
        )
    if diagnostics is not None:
        lines += [
            "",
            "## 2. 신호별 진단 (IS 고정호라이즌, Rank IC / 상위3 초과수익)",
            "",
            "| 신호 | h | Rank IC | IC t(HAC) | 상위3 초과수익(%) | 초과 t | "
            "연 회전율 | 비용드래그(%/yr) |",
            "|---|---:|---:|---:|---:|---:|---:|---:|",
        ]
        for sig_name, sig_data in diagnostics["signals"].items():
            for h in HORIZONS:
                row = sig_data["horizons"][str(h)]
                lines.append(
                    f"| {sig_name} | {h} | {row['rank_ic_mean']} | {row['rank_ic_t']} | "
                    f"{row['top3_excess_mean_pct']} | {row['top3_excess_t']} | "
                    f"{row['annual_turnover_20d']} | {row['turnover_cost_drag_pct']} |"
                )
        lines += [
            "",
            "## 3. 국면 조건부 20일 Rank IC",
            "",
            "| 신호 | 고분산 | 저분산 | 벤치>MA200 | 벤치≤MA200 |",
            "|---|---:|---:|---:|---:|",
        ]
        for sig_name, sig_data in diagnostics["signals"].items():
            lines.append(
                f"| {sig_name} | {sig_data['ic20_high_dispersion']} | "
                f"{sig_data['ic20_low_dispersion']} | {sig_data['ic20_bench_above_ma200']} | "
                f"{sig_data['ic20_bench_below_ma200']} |"
            )
    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="H-024 ETF Step0 read-only diagnostics")
    parser.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE_DIR)
    parser.add_argument("--bench-file", type=Path, default=DEFAULT_BENCH)
    parser.add_argument("--out-md", type=Path, default=DEFAULT_OUT_MD)
    parser.add_argument("--out-json", type=Path, default=DEFAULT_OUT_JSON)
    parser.add_argument("--min-adtv-eok", type=float, default=20.0)
    return parser.parse_args(list(argv) if argv is not None else None)


def main(argv: Sequence[str] | None = None) -> None:
    args = _parse_args(argv)
    frames, meta = load_candidate_frames(args.cache_dir)
    bench = _load_is_frame(args.bench_file, label="102110")
    bench_calendar = bench.index
    liq = liquidity_table(frames, meta, bench_calendar)
    floor20 = float(args.min_adtv_eok) * 1e8
    eligible_rows = [
        r
        for r in liq
        if r.category in {"sector", "style"}
        and r.adtv20_median_krw >= floor20
        and r.coverage_20eok >= 0.999
    ]
    eligible = [r.code for r in eligible_rows]
    diagnostics: dict[str, Any] | None = None
    decision = "NOGO (유동성 하한 미충족)"
    if eligible:
        diagnostics = signal_diagnostics(frames, bench, eligible=eligible)
        decision = "GO (유동성 통과 · 신호 진단 별도 리뷰)"
    _write_markdown(
        args.out_md,
        liq,
        diagnostics,
        eligible_universe=eligible,
        decision=decision,
    )
    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(
        json.dumps(
            {
                "liquidity": [asdict(r) for r in liq],
                "eligible_universe": eligible,
                "decision": decision,
                "diagnostics": diagnostics,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    logger.info(
        "h024_step0_complete",
        eligible=len(eligible),
        decision=decision,
    )


if __name__ == "__main__":
    main()
