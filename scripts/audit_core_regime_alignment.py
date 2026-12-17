"""1+2축 CoreRegimeEngine(102110 단독) v0 vs v1 IS 과거 데이터 정합성(%) 비교 감사 스크립트.

IS 구간(2016-04-01~2023-12-31)만 사용하며 OOS 초과 피클은 fail-closed로 중단한다.
원장(experiment_ledger.jsonl)에 기록하지 않고 v0(MA200 단독) 대비 v1(STRESS 18% 하한 +
MA60 조기 회복)의 오경보율, 재현율, 7대 장세 정합률, SR 스프레드를 대조 리포트한다.
"""

from __future__ import annotations

import argparse
import math
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
import structlog

from scripts.step0_core_regime import (
    DEFAULT_BENCH,
    DEFAULT_KQ150,
    MIN_BENCH_WARMUP,
    _load_is_ohlcv,
)
from src.regime.core_regime import (
    DEFAULT_CORE_REGIME_CONFIG,
    CoreRegimeConfig,
    evaluate_series,
)
from src.research.flow_tier_signals import IS_END, IS_START

DEFAULT_OUT = Path("docs/research/core-regime-alignment-20261217.md")
_DD_THRESHOLD = -0.10
_HV_HIGH_THRESHOLD = 0.20
_HORIZON_20 = 20
_HORIZON_60 = 60
_TRADING_DAYS_PER_YEAR = 252.0
_MIN_RET_SAMPLES = 2
_KQ150_MIN_WARMUP = 65
_PLATEAU_MIN_HV20 = (0.16, 0.18, 0.20)
_SPLIT_IS_MID = pd.Timestamp("2019-12-31")

V0_CONFIG = CoreRegimeConfig(stress_min_hv20=0.0, enable_fast_reclaim=False)
V2_CONFIG = DEFAULT_CORE_REGIME_CONFIG

logger = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class HistoricalEpisode:
    """사전 정의된 KRX 역사적 주요 장세 구간."""

    name: str
    start: str
    end: str
    expected_side: str  # "ON" | "DEFEND" | "MIXED"


EPISODES: tuple[HistoricalEpisode, ...] = (
    HistoricalEpisode("1. 2016-04~2017-11 반도체 호황 상승장", "2016-04-01", "2017-11-30", "ON"),
    HistoricalEpisode(
        "2. 2018-02~2018-12 미중분쟁·긴축 하락", "2018-02-01", "2018-12-28", "DEFEND"
    ),
    HistoricalEpisode("3. 2019-01~2019-12 반도체 둔화 박스권", "2019-01-02", "2019-12-30", "MIXED"),
    HistoricalEpisode("4. 2020-02~2020-03 코로나 급락장", "2020-02-20", "2020-03-23", "DEFEND"),
    HistoricalEpisode("5. 2020-04~2021-06 유동성 대세 상승장", "2020-04-01", "2021-06-30", "ON"),
    HistoricalEpisode("6. 2021-07~2022-09 금리인상 하락장", "2021-07-01", "2022-09-30", "DEFEND"),
    HistoricalEpisode("7. 2023-01~2023-12 회복·쏠림 박스권", "2023-01-02", "2023-12-28", "MIXED"),
)


def compute_confusion_percentages(
    actual_positive: Sequence[bool],
    predicted_positive: Sequence[bool],
) -> dict[str, float]:
    """이진 정답지 대비 예측의 정확도·정밀도·재현율·오경보율(%)을 계산한다."""
    if len(actual_positive) != len(predicted_positive) or not actual_positive:
        raise ValueError("actual_positive and predicted_positive must share non-zero length")
    act = np.asarray(actual_positive, dtype=bool)
    pred = np.asarray(predicted_positive, dtype=bool)

    tp = int(np.sum(act & pred))
    tn = int(np.sum((~act) & (~pred)))
    fp = int(np.sum((~act) & pred))
    fn = int(np.sum(act & (~pred)))

    total = len(act)
    act_pos = tp + fn
    act_neg = tn + fp
    pred_pos = tp + fp
    return {
        "total_days": float(total),
        "actual_pos_pct": (act_pos / total) * 100.0,
        "accuracy_pct": ((tp + tn) / total) * 100.0,
        "recall_pct": (tp / act_pos) * 100.0 if act_pos > 0 else float("nan"),
        "precision_pct": (tp / pred_pos) * 100.0 if pred_pos > 0 else float("nan"),
        "false_alarm_pct": (fp / act_neg) * 100.0 if act_neg > 0 else float("nan"),
        "specificity_pct": (tn / act_neg) * 100.0 if act_neg > 0 else float("nan"),
    }


def _build_is_frame(bench: pd.DataFrame, cfg: CoreRegimeConfig) -> pd.DataFrame:
    """설정별 D->D+1 인과 정렬된 IS 데이터프레임을 생성한다."""
    snaps = evaluate_series(bench, cfg=cfg, breadth_60=None)
    snap_df = pd.DataFrame(
        {
            "state": [s.state.value for s in snaps],
            "is_on": [s.allow_new_entry for s in snaps],
            "hv20": [s.hv20_ann for s in snaps],
            "exposure": [s.max_gross_exposure for s in snaps],
        },
        index=pd.DatetimeIndex([pd.Timestamp(s.asof) for s in snaps]),
    )
    snap_df["state_d1"] = snap_df["state"].shift(1)
    snap_df["is_on_d1"] = snap_df["is_on"].shift(1)
    snap_df["hv20_d1"] = snap_df["hv20"].shift(1)
    snap_df["exp_d1"] = snap_df["exposure"].shift(1)
    snap_df["close"] = bench["close"].reindex(snap_df.index)

    out = snap_df.loc[pd.Timestamp(IS_START) : pd.Timestamp(IS_END)].dropna(
        subset=["is_on_d1", "close"]
    )
    out = out.copy()
    out["is_on_d1"] = out["is_on_d1"].astype(bool)
    return out


@dataclass(frozen=True, slots=True)
class _AuditSummary:
    """단일 레짐 버전 정합성 감사 요약 지표."""

    accuracy_pct: float
    recall_pct: float
    precision_pct: float
    false_alarm_pct: float
    specificity_pct: float
    sr_spread: float
    off_cum_pct: float
    switches: int
    on_hit20: float
    on_hit60: float
    covid_def: str
    covid_on: str


def _summary_metrics(frame: pd.DataFrame) -> _AuditSummary:
    """혼동행렬, SR 스프레드, 전환 수, 전방 적중률, 코로나 복귀일을 계산한다."""
    close = frame["close"]
    dd = close / close.cummax() - 1.0
    in_dd = (dd <= _DD_THRESHOLD).tolist()
    cm = compute_confusion_percentages(in_dd, (~frame["is_on_d1"]).tolist())

    rets = close.pct_change().dropna()
    on_mask = frame["is_on_d1"].reindex(rets.index).fillna(False).astype(bool)
    r_on = rets[on_mask]
    r_off = rets[~on_mask]

    def _sr(s: pd.Series) -> tuple[float, float]:
        if len(s) < _MIN_RET_SAMPLES:
            return float("nan"), float("nan")
        ann = float(s.mean() * _TRADING_DAYS_PER_YEAR)
        vol = float(s.std(ddof=1) * math.sqrt(_TRADING_DAYS_PER_YEAR))
        return (ann / vol if vol > 0.0 else float("nan")), float((1.0 + s).prod() - 1.0)

    on_sr, _ = _sr(r_on)
    off_sr, off_cum = _sr(r_off)
    switches = int((frame["state_d1"] != frame["state_d1"].shift(1)).sum()) - 1

    fwd20 = close.shift(-_HORIZON_20) / close - 1.0
    fwd60 = close.shift(-_HORIZON_60) / close - 1.0
    on_m = frame["is_on_d1"]
    on_hit20 = float((fwd20[on_m].dropna() > 0.0).mean() * 100.0)
    on_hit60 = float((fwd60[on_m].dropna() > 0.0).mean() * 100.0)

    covid = frame.loc[pd.Timestamp("2020-02-19") : pd.Timestamp("2020-06-30")]
    first_def = covid.index[~covid["is_on_d1"]]
    post = frame.loc[pd.Timestamp("2020-03-24") : pd.Timestamp("2020-09-30")]
    first_on = post.index[post["is_on_d1"]]
    return _AuditSummary(
        accuracy_pct=cm["accuracy_pct"],
        recall_pct=cm["recall_pct"],
        precision_pct=cm["precision_pct"],
        false_alarm_pct=cm["false_alarm_pct"],
        specificity_pct=cm["specificity_pct"],
        sr_spread=on_sr - off_sr,
        off_cum_pct=off_cum * 100.0,
        switches=switches,
        on_hit20=on_hit20,
        on_hit60=on_hit60,
        covid_def=first_def[0].date().isoformat() if len(first_def) else "N/A",
        covid_on=first_on[0].date().isoformat() if len(first_on) else "N/A",
    )


def _comparison_lines(f0: pd.DataFrame, f1: pd.DataFrame) -> list[str]:
    """v0 대비 v1 비교표 및 역사적 7대 장세 구간 비교표를 생성한다."""
    m0 = _summary_metrics(f0)
    m1 = _summary_metrics(f1)

    lines = [
        "## 1. `v0` (기존) vs `v2` (STRESS 18% 하한 단독) 핵심 대조",
        "",
        "| 지표 | `v0` (기존 1+2축) | `v2` (STRESS 18% 하한) | 변화 (`v2 - v0`) |",
        "|---|---:|---:|---:|",
        (
            f"| **평상시 오경보율 (False Alarm)** | {m0.false_alarm_pct:.1f}% | "
            f"**{m1.false_alarm_pct:.1f}%** | "
            f"{m1.false_alarm_pct - m0.false_alarm_pct:+.1f}%p |"
        ),
        (
            f"| **정상장 보존율 (Specificity)** | {m0.specificity_pct:.1f}% | "
            f"**{m1.specificity_pct:.1f}%** | "
            f"{m1.specificity_pct - m0.specificity_pct:+.1f}%p |"
        ),
        (
            f"| **하락 방어 재현율 (Recall)** | {m0.recall_pct:.1f}% | "
            f"**{m1.recall_pct:.1f}%** | "
            f"{m1.recall_pct - m0.recall_pct:+.1f}%p |"
        ),
        (
            f"| **방어 정밀도 (Precision)** | {m0.precision_pct:.1f}% | "
            f"**{m1.precision_pct:.1f}%** | "
            f"{m1.precision_pct - m0.precision_pct:+.1f}%p |"
        ),
        (
            f"| **전체 정확도 (Accuracy)** | {m0.accuracy_pct:.1f}% | "
            f"**{m1.accuracy_pct:.1f}%** | "
            f"{m1.accuracy_pct - m0.accuracy_pct:+.1f}%p |"
        ),
        (
            f"| **`102110` SR 스프레드 (`On - Off`)** | {m0.sr_spread:+.2f} | "
            f"**{m1.sr_spread:+.2f}** | "
            f"{m1.sr_spread - m0.sr_spread:+.2f} |"
        ),
        (
            f"| **`Off` 구간 누적 (`102110`)** | {m0.off_cum_pct:+.2f}% | "
            f"**{m1.off_cum_pct:+.2f}%** | "
            f"{m1.off_cum_pct - m0.off_cum_pct:+.2f}%p |"
        ),
        (
            f"| **`ON` → 전방 20일 / 60일 상승률** | {m0.on_hit20:.1f}% / {m0.on_hit60:.1f}% "
            f"| **{m1.on_hit20:.1f}% / {m1.on_hit60:.1f}%** | "
            f"{m1.on_hit20 - m0.on_hit20:+.1f}%p / "
            f"{m1.on_hit60 - m0.on_hit60:+.1f}%p |"
        ),
        (
            f"| **상태 전환 총 횟수** | {m0.switches}회 | "
            f"**{m1.switches}회** | "
            f"{m1.switches - m0.switches:+d}회 |"
        ),
        (
            f"| **2020 코로나 방어 / 복귀일** | `{m0.covid_def}` / `{m0.covid_on}` | "
            f"`{m1.covid_def}` / **`{m1.covid_on}`** | - |"
        ),
        "",
        "## 2. 역사적 KRX 7대 장세 구간 정합성 비교 (%)",
        "",
        "| 구간 (`102110` 누적) | 기대 | `v0` 정합률 | `v2` 정합률 | `v2` ON / DEFEND |",
        "|---|:---:|---:|---:|---:|",
    ]
    for ep in EPISODES:
        s0 = f0.loc[pd.Timestamp(ep.start) : pd.Timestamp(ep.end)]
        s1 = f1.loc[pd.Timestamp(ep.start) : pd.Timestamp(ep.end)]
        if s0.empty or s1.empty:
            continue
        cum = float((s1["close"].iloc[-1] / s1["close"].iloc[0] - 1.0) * 100.0)
        on0, on1 = float(s0["is_on_d1"].mean() * 100.0), float(s1["is_on_d1"].mean() * 100.0)
        def0, def1 = 100.0 - on0, 100.0 - on1
        if ep.expected_side == "ON":
            r0, r1 = f"{on0:.1f}%", f"**{on1:.1f}%**"
        elif ep.expected_side == "DEFEND":
            r0, r1 = f"{def0:.1f}%", f"**{def1:.1f}%**"
        else:
            r0, r1 = "참고", "참고"
        lines.append(
            f"| {ep.name} (`{cum:+.1f}%`) | {ep.expected_side} | {r0} | {r1} | "
            f"{on1:.1f}% / {def1:.1f}% |"
        )
    return lines


def _plateau_lines(bench: pd.DataFrame) -> list[str]:
    """stress_min_hv20 주변값(16%/18%/20%)의 고원(Plateau) 안정성을 점검한다."""
    lines = [
        "",
        "## 3. `stress_min_hv20` 고원(Plateau) 점검 (`16% / 18% / 20%`)",
        "",
        "| `stress_min_hv20` | Accuracy (%) | False Alarm (%) | Recall (%) | Precision (%)"
        " | `102110` SR 스프레드 | 전환 횟수 |",
        "|---:|---:|---:|---:|---:|---:|---:|",
    ]
    accs: list[float] = []
    for hv_floor in _PLATEAU_MIN_HV20:
        cfg = CoreRegimeConfig(stress_min_hv20=hv_floor, enable_fast_reclaim=False)
        frame = _build_is_frame(bench, cfg)
        m = _summary_metrics(frame)
        accs.append(m.accuracy_pct)
        tag = "**18% (v2)**" if math.isclose(hv_floor, 0.18) else f"{hv_floor * 100:.0f}%"
        lines.append(
            f"| {tag} | {m.accuracy_pct:.1f}% | {m.false_alarm_pct:.1f}% | "
            f"{m.recall_pct:.1f}% | {m.precision_pct:.1f}% | "
            f"{m.sr_spread:+.2f} | {m.switches}회 |"
        )
    spread_acc = max(accs) - min(accs)
    lines.append("")
    lines.append(f"- 3개 임계값 간 `Accuracy` 편차: **`{spread_acc:.2f}%p`** (기준 `<= 2.0%p`)")
    return lines


def _cross_asset_lines(
    f0: pd.DataFrame,
    f2: pd.DataFrame,
    kq150: pd.DataFrame,
) -> list[str]:
    """102110 기반 레짐(v0 vs v2)의 229200(코스닥150) 교차 방어 정합성을 비교한다."""

    def _eval_kq(frame: pd.DataFrame) -> _AuditSummary:
        kq_sub = frame.copy()
        kq_sub["close"] = kq150["close"].reindex(frame.index)
        kq_sub = kq_sub.dropna(subset=["close"])
        return _summary_metrics(kq_sub)

    k0 = _eval_kq(f0)
    k2 = _eval_kq(f2)
    return [
        "",
        "## 4. `229200` (코스닥150) 교차 정합성 (`v0` vs `v2`)",
        "",
        "| 지표 (`229200` 기준) | `v0` | `v2` (`STRESS 18%` 하한) | 변화 (`v2 - v0`) |",
        "|---|---:|---:|---:|",
        (
            f"| **평상시 오경보율 (False Alarm)** | {k0.false_alarm_pct:.1f}% | "
            f"**{k2.false_alarm_pct:.1f}%** | {k2.false_alarm_pct - k0.false_alarm_pct:+.1f}%p |"
        ),
        (
            f"| **하락 방어 재현율 (Recall)** | {k0.recall_pct:.1f}% | "
            f"**{k2.recall_pct:.1f}%** | {k2.recall_pct - k0.recall_pct:+.1f}%p |"
        ),
        (
            f"| **전체 정확도 (Accuracy)** | {k0.accuracy_pct:.1f}% | "
            f"**{k2.accuracy_pct:.1f}%** | {k2.accuracy_pct - k0.accuracy_pct:+.1f}%p |"
        ),
        (
            f"| **`229200` SR 스프레드 (`On - Off`)** | {k0.sr_spread:+.2f} | "
            f"**{k2.sr_spread:+.2f}** | {k2.sr_spread - k0.sr_spread:+.2f} |"
        ),
        (
            f"| **`Off` 구간 누적 (`229200`)** | {k0.off_cum_pct:+.2f}% | "
            f"**{k2.off_cum_pct:+.2f}%** | {k2.off_cum_pct - k0.off_cum_pct:+.2f}%p |"
        ),
    ]


def _split_is_lines(f0: pd.DataFrame, f2: pd.DataFrame) -> list[str]:
    """IS 전반기(2016~2019) vs 후반기(2020~2023) 시간축 안정성을 비교한다."""
    halves = (
        ("전반기 (`2016-04 ~ 2019-12`)", f0.loc[:_SPLIT_IS_MID], f2.loc[:_SPLIT_IS_MID]),
        ("후반기 (`2020-01 ~ 2023-12`)", f0.loc[_SPLIT_IS_MID:], f2.loc[_SPLIT_IS_MID:]),
    )
    lines = [
        "",
        "## 5. 반분 IS (`2016~2019` vs `2020~2023`) 시간축 안정성",
        "",
        "| 구간 | 버전 | Accuracy (%) | False Alarm (%) | Recall (%) | `102110` SR 스프레드 |",
        "|---|---|---:|---:|---:|---:|",
    ]
    for label, sub0, sub2 in halves:
        if sub0.empty or sub2.empty:
            continue
        m0 = _summary_metrics(sub0)
        m2 = _summary_metrics(sub2)
        lines.append(
            f"| {label} | `v0` | {m0.accuracy_pct:.1f}% | {m0.false_alarm_pct:.1f}% | "
            f"{m0.recall_pct:.1f}% | {m0.sr_spread:+.2f} |"
        )
        lines.append(
            f"| {label} | **`v2`** | **{m2.accuracy_pct:.1f}%** | "
            f"**{m2.false_alarm_pct:.1f}%** | **{m2.recall_pct:.1f}%** | "
            f"**{m2.sr_spread:+.2f}** |"
        )
    return lines


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="1+2축 CoreRegimeEngine v0 vs v2 정합성(%) 감사")
    parser.add_argument("--bench", type=Path, default=DEFAULT_BENCH)
    parser.add_argument("--kq150", type=Path, default=DEFAULT_KQ150)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    return parser.parse_args(list(argv) if argv is not None else None)


def main(argv: Sequence[str] | None = None) -> None:
    """IS 전용 v0 vs v2 레짐 정합성(%) 평가를 실행하고 Markdown 리포트를 저장한다."""
    args = _parse_args(argv)
    bench = _load_is_ohlcv(args.bench, label="102110", min_warmup=MIN_BENCH_WARMUP)
    kq150 = _load_is_ohlcv(args.kq150, label="229200", min_warmup=_KQ150_MIN_WARMUP)
    f0 = _build_is_frame(bench, V0_CONFIG)
    f1 = _build_is_frame(bench, V2_CONFIG)

    lines = [
        "# 1+2축 KRX 기본 엔진 레짐(`CoreRegimeEngine`) 오경보 완화(`v0` vs `v2`) 평가 (%)",
        "",
        (
            f"- 대상: `102110` TIGER 200 단독 (`1+2축`, IS `{IS_START} ~ {IS_END}`, "
            "`0 trial`, OOS 미열람)"
        ),
        f"- 평가 표본: `{len(f1)}` 거래일 (`D`일 종가 판정 → `D+1`일 적용)",
        "",
    ]
    lines.extend(_comparison_lines(f0, f1))
    lines.extend(_plateau_lines(bench))
    lines.extend(_cross_asset_lines(f0, f1, kq150))
    lines.extend(_split_is_lines(f0, f1))

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    logger.info("core_regime_alignment_done", out=str(args.out))


if __name__ == "__main__":
    main()
