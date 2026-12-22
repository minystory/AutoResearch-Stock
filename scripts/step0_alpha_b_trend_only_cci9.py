"""Track 2 Alpha Track B — 0-Trial Step0: NORMAL_TREND 전용 + VCP + Flow과열배제 + CCI9.

읽기 전용 / IS 전용 (2016-04-01 ~ 2023-12-31) / OOS 2024+ 하드 차단 / 외부 API 0건.
experiment_ledger.jsonl 절대 무변경.
"""

# ruff: noqa: T201, PLR0912, PLR0913, PLR0915, PLR2004, DTZ001

from __future__ import annotations

import json
import math
import pathlib
import sys
from collections import defaultdict
from typing import Any

import numpy as np
import pandas as pd

_REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from src.regime.core_regime import CoreRegimeConfig, EngineRegime, evaluate_series  # noqa: E402
from step0_alpha_a_low_turnover_mom_flow import (  # noqa: E402
    FEE_RATE,
    IS_END,
    SELL_TAX_BY_YEAR,
    SLIP_RATE,
    TRAIN_END,
    TRAIN_START,
    VAL_END,
    VAL_START,
    _asof_series,
    _load_etf_is,
    _load_flow_is,
    _load_pit_shares,
)

OUT_JSON = _REPO_ROOT / "docs" / "research" / "step0-alpha-b-trend-cci9-20261222.json"
OUT_MD = _REPO_ROOT / "docs" / "research" / "step0-alpha-b-trend-cci9-20261222.md"


def _calc_cci(high: pd.Series, low: pd.Series, close: pd.Series, period: int = 9) -> pd.Series:
    tp = (high + low + close) / 3.0
    sma = tp.rolling(period, min_periods=period).mean()
    mad = tp.rolling(period, min_periods=period).apply(lambda x: np.mean(np.abs(x - np.mean(x))), raw=True)
    return (tp - sma) / (0.015 * mad.replace(0.0, np.nan))


def _calc_atr(high: pd.Series, low: pd.Series, close: pd.Series, period: int) -> pd.Series:
    pc = close.shift(1)
    tr = pd.concat([(high - low).abs(), (high - pc).abs(), (low - pc).abs()], axis=1).max(axis=1)
    return tr.rolling(period, min_periods=period).mean()


def main() -> None:
    bench = _load_etf_is("102110")
    calendar = bench.index
    b_open = bench["open"].reindex(calendar)
    b_close = bench["close"].reindex(calendar)

    snaps = evaluate_series(bench, cfg=CoreRegimeConfig(enable_fast_reclaim=True))
    trend_map = {s.asof: (s.state == EngineRegime.NORMAL_TREND) for s in snaps}
    trend_mask = np.array([trend_map.get(d.date(), False) for d in calendar], dtype=bool)

    seed_codes, pit_shares = _load_pit_shares(_REPO_ROOT / "data" / "exports" / "pit_mcap_h005_is.json")
    flow_map = _load_flow_is(_REPO_ROOT / "data" / "flow_cache_oos", set(seed_codes))

    stocks_dir = _REPO_ROOT / "data" / "shared_cache" / "krx_stocks_v3"
    data: dict[str, dict[str, pd.Series]] = {}
    for code in seed_codes:
        p = stocks_dir / f"{code}.pkl"
        if not p.exists():
            continue
        df = pd.read_pickle(p)
        idx = pd.to_datetime(df.index).tz_localize(None).normalize()
        df = df.copy()
        df.index = idx
        df = df.loc[df.index <= IS_END].sort_index()
        if len(df) < 150:
            continue
        cl = pd.to_numeric(df["close"], errors="coerce").reindex(calendar)
        op = pd.to_numeric(df["open"], errors="coerce").reindex(calendar)
        hi = pd.to_numeric(df["high"], errors="coerce").reindex(calendar)
        lo = pd.to_numeric(df["low"], errors="coerce").reindex(calendar)
        vo = pd.to_numeric(df["volume"], errors="coerce").reindex(calendar)
        sh = _asof_series(calendar, pit_shares.get(code, []))
        fl = flow_map.get(code)
        fl20 = (
            fl.reindex(calendar).fillna(0.0).rolling(20, min_periods=10).sum() / sh.replace(0.0, np.nan)
            if fl is not None
            else pd.Series(np.nan, index=calendar, dtype=float)
        )
        data[code] = {
            "open": op,
            "close": cl,
            "mcap": cl * sh,
            "adtv20": (cl * vo).rolling(20, min_periods=20).mean(),
            "ma20": cl.rolling(20, min_periods=20).mean(),
            "ma60": cl.rolling(60, min_periods=60).mean(),
            "atr14": _calc_atr(hi, lo, cl, 14),
            "atr60": _calc_atr(hi, lo, cl, 60),
            "cci9": _calc_cci(hi, lo, cl, 9),
            "flow20": fl20,
        }

    close_df = pd.DataFrame({c: v["close"] for c, v in data.items()}, index=calendar)
    open_df = pd.DataFrame({c: v["open"] for c, v in data.items()}, index=calendar)
    mcap_df = pd.DataFrame({c: v["mcap"] for c, v in data.items()}, index=calendar)
    adtv20_df = pd.DataFrame({c: v["adtv20"] for c, v in data.items()}, index=calendar)
    ma20_df = pd.DataFrame({c: v["ma20"] for c, v in data.items()}, index=calendar)
    ma60_df = pd.DataFrame({c: v["ma60"] for c, v in data.items()}, index=calendar)
    vcp_df = pd.DataFrame({c: v["atr14"] / v["atr60"].replace(0.0, np.nan) for c, v in data.items()}, index=calendar)
    cci9_df = pd.DataFrame({c: v["cci9"] for c, v in data.items()}, index=calendar)
    flow20_df = pd.DataFrame({c: v["flow20"] for c, v in data.items()}, index=calendar)

    # prefix invariance check
    c_pos = calendar.get_indexer([pd.Timestamp("2022-06-15")], method="pad")[0]
    first_code = next(iter(data))
    trunc_vcp = (
        data[first_code]["atr14"].iloc[: c_pos + 1] / data[first_code]["atr60"].iloc[: c_pos + 1].replace(0.0, np.nan)
    )
    prefix_ok = abs(float(trunc_vcp.iloc[-1]) - float(vcp_df[first_code].iloc[c_pos])) < 1e-12

    mcap_rank_df = mcap_df.rank(axis=1, ascending=False, method="first")
    flow_pct_df = flow20_df.where(mcap_rank_df <= 150).rank(axis=1, pct=True)

    # NORMAL_TREND + Top150 + ADTV20>=20억 + Close>MA60 + MA20>MA20[-5] + VCP<=0.90 + Flow20 상위20% 배제
    base_gate = (
        (mcap_rank_df <= 150)
        & (adtv20_df >= 2_000_000_000.0)
        & (close_df > ma60_df)
        & (ma20_df > ma20_df.shift(5))
        & (vcp_df <= 0.90)
        & (flow_pct_df.isna() | (flow_pct_df <= 0.80))
    )
    trig_cross100 = base_gate & (cci9_df.shift(1) <= -100.0) & (cci9_df > -100.0)
    trig_mid = base_gate & (cci9_df.shift(1) <= -50.0) & (cci9_df > -50.0) & (cci9_df <= 0.0)

    def _eval_trigger(trig_df: pd.DataFrame, label: str) -> dict[str, Any]:
        sigs: list[tuple[int, str]] = []
        yearly_cnt: dict[int, int] = defaultdict(int)
        for i in range(65, len(calendar) - 41):
            if not trend_mask[i]:
                continue
            row = trig_df.iloc[i]
            hits = list(row[row].index)
            for code in hits:
                sigs.append((i, code))
                yearly_cnt[int(calendar[i].year)] += 1

        horizons: dict[str, dict[str, float]] = {}
        for h in (10, 20, 40):
            raw_r, ex_r = [], []
            for i, code in sigs:
                p0 = float(open_df[code].iloc[i + 1])
                p1 = float(close_df[code].iloc[i + h])
                bp0 = float(b_open.iloc[i + 1])
                bp1 = float(b_close.iloc[i + h])
                if p0 > 0 and p1 > 0 and bp0 > 0 and bp1 > 0 and math.isfinite(p0) and math.isfinite(p1):
                    r = p1 / p0 - 1.0
                    br = bp1 / bp0 - 1.0
                    raw_r.append(r * 100.0)
                    ex_r.append((r - br) * 100.0)
            horizons[f"t+{h}"] = {
                "n": len(raw_r),
                "raw_mean_pct": round(float(np.mean(raw_r)), 2) if raw_r else 0.0,
                "raw_med_pct": round(float(np.median(raw_r)), 2) if raw_r else 0.0,
                "excess_mean_pct": round(float(np.mean(ex_r)), 2) if ex_r else 0.0,
                "excess_med_pct": round(float(np.median(ex_r)), 2) if ex_r else 0.0,
            }

        # 간단 고정 20일 비용 반영 시뮬레이션 (IS-Train / IS-Val, top_symbol_pnl_share, krw_pf)
        sim: dict[str, Any] = {}
        for sp_name, st, en in (("is_train", TRAIN_START, TRAIN_END), ("is_val", VAL_START, VAL_END)):
            for mult in (1.0, 2.0):
                sym_pnl: dict[str, float] = defaultdict(float)
                pos_s, neg_s = 0.0, 0.0
                rets_l: list[float] = []
                for i, code in sigs:
                    dt = calendar[i + 1]
                    if not (st <= dt <= en):
                        continue
                    p0 = float(open_df[code].iloc[i + 1])
                    p1 = float(close_df[code].iloc[i + 20])
                    if not (p0 > 0 and p1 > 0 and math.isfinite(p0) and math.isfinite(p1)):
                        continue
                    tax = SELL_TAX_BY_YEAR.get(dt.year, 0.0020)
                    rt_cost = (2 * FEE_RATE + 2 * SLIP_RATE + tax) * mult
                    r_net = (p1 / p0 - 1.0) - rt_cost
                    pnl = 10_000_000.0 * r_net
                    sym_pnl[code] += pnl
                    rets_l.append(r_net * 100.0)
                    if pnl > 0:
                        pos_s += pnl
                    elif pnl < 0:
                        neg_s += abs(pnl)
                total_pos = sum(v for v in sym_pnl.values() if v > 0)
                top_share = (max(sym_pnl.values(), default=0.0) / total_pos * 100.0) if total_pos > 0 else 0.0
                key = f"{sp_name}_{int(mult)}x"
                sim[key] = {
                    "n": len(rets_l),
                    "sum_pnl_krw": round(sum(sym_pnl.values()), 0),
                    "avg_net_ret_pct": round(float(np.mean(rets_l)), 2) if rets_l else 0.0,
                    "krw_profit_factor": round(pos_s / neg_s, 2) if neg_s > 0 else 0.0,
                    "top_symbol_pnl_share_pct": round(top_share, 2),
                }

        zero_years = [y for y in range(2016, 2024) if yearly_cnt.get(y, 0) == 0]
        return {
            "label": label,
            "total_signals": len(sigs),
            "yearly_counts": {str(y): yearly_cnt.get(y, 0) for y in range(2016, 2024)},
            "zero_signal_years": zero_years,
            "horizons": horizons,
            "sim_h20": sim,
        }

    r_cross100 = _eval_trigger(trig_cross100, "cci9_cross_minus100")
    r_mid = _eval_trigger(trig_mid, "cci9_minus50_to_0")

    go = bool(
        not r_cross100["zero_signal_years"]
        and r_cross100["horizons"]["t+20"]["excess_mean_pct"] > 0
        and r_cross100["sim_h20"]["is_train_2x"]["sum_pnl_krw"] > 0
        and r_cross100["sim_h20"]["is_val_2x"]["sum_pnl_krw"] > 0
        and r_cross100["sim_h20"]["is_train_1x"]["top_symbol_pnl_share_pct"] <= 25.0
        and r_cross100["sim_h20"]["is_val_1x"]["top_symbol_pnl_share_pct"] <= 25.0
    )

    payload = {
        "generated_at_kst": "2026-12-22",
        "oos_sealed": True,
        "zero_trial": True,
        "prefix_invariance_ok": prefix_ok,
        "normal_trend_days": int(trend_mask.sum()),
        "verdict": "GO" if go else "NOGO",
        "cci9_cross_minus100": r_cross100,
        "cci9_minus50_to_0": r_mid,
    }
    OUT_JSON.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    md = [
        "# Alpha Track B — Step0 진단 보고서 (`NORMAL_TREND + VCP + Flow과열배제 + CCI9`)",
        "",
        f"- **작성일**: `2026-12-22 KST` | **0-Trial** | `OOS(2024+)` 봉인 | `prefix_invariance_ok={prefix_ok}`",
        f"- **`NORMAL_TREND` 일수**: `{int(trend_mask.sum())}` | **판정**: **`{payload['verdict']}`**",
        "",
        "## 1. `CCI9 -100 상향 돌파` (`cci9_cross_minus100`)",
        f"- 총 신호: `{r_cross100['total_signals']}`건 | 연도별: `{r_cross100['yearly_counts']}` | 0신호 연도: `{r_cross100['zero_signal_years']}`",
        f"- 호라이즌: `t+10`={r_cross100['horizons']['t+10']} | `t+20`={r_cross100['horizons']['t+20']} | `t+40`={r_cross100['horizons']['t+40']}",
        f"- H20 `IS-Train`: `1x`={r_cross100['sim_h20']['is_train_1x']} | `2x`={r_cross100['sim_h20']['is_train_2x']}",
        f"- H20 `IS-Val`: `1x`={r_cross100['sim_h20']['is_val_1x']} | `2x`={r_cross100['sim_h20']['is_val_2x']}",
        "",
        "## 2. 대조군 `CCI9 -50..0` (`cci9_minus50_to_0`)",
        f"- 총 신호: `{r_mid['total_signals']}`건 | 연도별: `{r_mid['yearly_counts']}` | 0신호 연도: `{r_mid['zero_signal_years']}`",
        f"- 호라이즌: `t+10`={r_mid['horizons']['t+10']} | `t+20`={r_mid['horizons']['t+20']} | `t+40`={r_mid['horizons']['t+40']}",
        f"- H20 `IS-Train`: `1x`={r_mid['sim_h20']['is_train_1x']} | `2x`={r_mid['sim_h20']['is_train_2x']}",
        f"- H20 `IS-Val`: `1x`={r_mid['sim_h20']['is_val_1x']} | `2x`={r_mid['sim_h20']['is_val_2x']}",
    ]
    OUT_MD.write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"Track B verdict={payload['verdict']} prefix_ok={prefix_ok}")
    print(f"Saved -> {OUT_MD}")


if __name__ == "__main__":
    main()
