"""0-Trial Step0 진단: `Mom_6_1` / `Flow20` 음(-)의 IC (역방향·반전) 다중 호라이즌 검증.

읽기 전용 / IS 전용 (2016-04-01 ~ 2023-12-31) / OOS 2024+ 하드 차단 / 외부 API 0건.
experiment_ledger.jsonl 절대 무변경.
"""

# ruff: noqa: T201, PLR0912, PLR0915, PLR2004, DTZ001

from __future__ import annotations

import json
import math
import pathlib
import sys
from typing import Any

import numpy as np
import pandas as pd

_REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))
_SCRIPTS_DIR = pathlib.Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from src.regime.core_regime import CoreRegimeConfig, EngineRegime, evaluate_series  # noqa: E402
from step0_alpha_a_low_turnover_mom_flow import (  # noqa: E402
    IS_END,
    TRAIN_END,
    TRAIN_START,
    VAL_END,
    VAL_START,
    _asof_bool_series,
    _asof_series,
    _hac_t_stat,
    _load_etf_is,
    _load_flow_is,
    _load_pit_safety,
    _load_pit_shares,
    _rank_z,
    _simulate_sleeve,
)

OUT_JSON = _REPO_ROOT / "docs" / "research" / "step0-alpha-reversal-ic-20261223.json"
OUT_MD = _REPO_ROOT / "docs" / "research" / "step0-alpha-reversal-ic-20261223.md"


def main() -> None:
    bench = _load_etf_is("102110")
    calendar = bench.index
    seed_codes, pit_shares = _load_pit_shares(
        _REPO_ROOT / "data" / "exports" / "pit_mcap_h005_is.json"
    )
    pit_safety = _load_pit_safety(_REPO_ROOT / "data" / "exports" / "dart_pit_qmj_h005_is.json")
    flow_map = _load_flow_is(_REPO_ROOT / "data" / "flow_cache_oos", set(seed_codes))

    stocks_dir = _REPO_ROOT / "data" / "shared_cache" / "krx_stocks_v3"
    close_dict, open_dict, vol_dict, mcap_dict, safe_dict, flow20_dict = {}, {}, {}, {}, {}, {}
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
        vo = pd.to_numeric(df["volume"], errors="coerce").reindex(calendar)
        sh = _asof_series(calendar, pit_shares.get(code, []))
        close_dict[code], open_dict[code], vol_dict[code] = cl, op, vo
        mcap_dict[code] = cl * sh
        safe_dict[code] = _asof_bool_series(calendar, pit_safety.get(code, []))
        fl = flow_map.get(code)
        flow20_dict[code] = (
            fl.reindex(calendar).fillna(0.0).rolling(20, min_periods=10).sum()
            / sh.replace(0.0, np.nan)
            if fl is not None
            else pd.Series(np.nan, index=calendar, dtype=float)
        )

    close_df = pd.DataFrame(close_dict, index=calendar)
    open_df = pd.DataFrame(open_dict, index=calendar)
    vol_df = pd.DataFrame(vol_dict, index=calendar)
    mcap_df = pd.DataFrame(mcap_dict, index=calendar)
    safe_df = pd.DataFrame(safe_dict, index=calendar).fillna(False).astype(bool)
    flow20_df = pd.DataFrame(flow20_dict, index=calendar)

    adtv20_df = (close_df * vol_df).rolling(20, min_periods=20).mean()
    mom6_1_df = close_df.shift(21) / close_df.shift(126) - 1.0
    vol60_df = close_df.pct_change(fill_method=None).rolling(60, min_periods=30).std()

    mcap_rank_df = mcap_df.rank(axis=1, ascending=False, method="first")
    eligible_df = (mcap_rank_df <= 150) & (adtv20_df >= 2_000_000_000.0) & safe_df & (close_df > 0)

    # 역방향(-Score) 횡단면 Rank Z-Score
    z_mom = pd.DataFrame(np.nan, index=calendar, columns=close_df.columns)
    z_flow = pd.DataFrame(np.nan, index=calendar, columns=close_df.columns)
    for i in range(len(calendar)):
        elig = eligible_df.iloc[i]
        if int(elig.sum()) < 10:
            continue
        z_mom.iloc[i] = _rank_z(mom6_1_df.iloc[i].where(elig))
        z_flow.iloc[i] = _rank_z(flow20_df.iloc[i].where(elig))
    rev_score_df = -0.5 * z_mom - 0.5 * z_flow

    # 다중 호라이즌 역방향 Rank IC 및 5분위 스프레드 (Q5_low - Q1_high)
    horizons: dict[str, Any] = {}
    for h in (5, 10, 20, 40):
        fwd = close_df.shift(-h) / close_df - 1.0
        ic_rev, spread = [], []
        for i in range(130, len(calendar) - h - 1, 5):
            elig = eligible_df.iloc[i]
            if int(elig.sum()) < 25:
                continue
            pair = pd.concat([rev_score_df.iloc[i].where(elig), fwd.iloc[i].where(elig)], axis=1).dropna()
            if len(pair) < 20:
                continue
            ic_rev.append(float(pair.iloc[:, 0].rank().corr(pair.iloc[:, 1].rank())))
            q = pd.qcut(pair.iloc[:, 0], 5, labels=False, duplicates="drop")
            if q.nunique() == 5:
                spread.append(float(pair.iloc[:, 1][q == 4].mean() - pair.iloc[:, 1][q == 0].mean()))
        horizons[f"H{h}"] = {
            "mean_rev_ic": round(float(np.mean(ic_rev)), 4) if ic_rev else 0.0,
            "hac_t": round(_hac_t_stat(np.asarray(ic_rev)), 2) if ic_rev else 0.0,
            "q5_minus_q1_pct": round(float(np.mean(spread)) * 100.0, 2) if spread else 0.0,
            "n": len(ic_rev),
        }

    # CoreRegime v2 기반 Long-only 역방향(-Score) 슬리브 시뮬레이션 (IS-Train / IS-Val)
    snaps = evaluate_series(bench, cfg=CoreRegimeConfig(enable_fast_reclaim=True))
    scale_map = {
        s.asof: (
            0.0
            if s.state in (EngineRegime.BEAR, EngineRegime.CRISIS, EngineRegime.UNKNOWN)
            else float(s.max_gross_exposure)
        )
        for s in snaps
    }
    regime_scale = np.array([scale_map.get(d.date(), 0.0) for d in calendar], dtype=float)
    bench_rets = bench["close"].pct_change().fillna(0.0).to_numpy(dtype=float)

    splits: dict[str, Any] = {}
    for sp_name, st, en in (("is_train", TRAIN_START, TRAIN_END), ("is_val", VAL_START, VAL_END)):
        s1 = _simulate_sleeve(
            calendar, close_df, open_df, rev_score_df, eligible_df, vol60_df,
            regime_scale, bench_rets, None, start=st, end=en, cost_mult=1.0,
        )
        s2 = _simulate_sleeve(
            calendar, close_df, open_df, rev_score_df, eligible_df, vol60_df,
            regime_scale, bench_rets, None, start=st, end=en, cost_mult=2.0,
        )
        for d in (s1, s2):
            d.pop("daily_rets", None)
        splits[sp_name] = {"rev_1x": s1, "rev_2x": s2}

    tr1, tr2 = splits["is_train"]["rev_1x"], splits["is_train"]["rev_2x"]
    vl1, vl2 = splits["is_val"]["rev_1x"], splits["is_val"]["rev_2x"]
    go = bool(
        tr2["net_ret_pct"] > 0
        and vl2["net_ret_pct"] > 0
        and tr1["sharpe"] >= 0.70
        and vl1["sharpe"] >= 0.70
        and tr1["krw_profit_factor"] >= 1.3
        and vl1["krw_profit_factor"] >= 1.3
        and math.isfinite(tr1["sharpe"])
    )
    payload = {
        "generated_at_kst": "2026-12-23",
        "oos_sealed": True,
        "zero_trial": True,
        "horizons": horizons,
        "splits": splits,
        "verdict": "GO" if go else "NOGO",
    }
    OUT_JSON.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    md = [
        "# 0-Trial Step0 — `Mom6-1 / Flow20` 역방향(`-IC`) 반전 진단 보고서",
        "",
        f"- **작성일**: `2026-12-23 KST` | **0-Trial** | `OOS(2024+)` 봉인 | **판정**: **`{payload['verdict']}`**",
        "",
        "## 1. 다중 호라이즌 역방향 Rank IC 및 5분위 스프레드 (`Q5_low - Q1_high`)",
        "",
        "| 호라이즌 | 평균 `-IC` | HAC t | `Q5-Q1` 평균(%) | 표본(n) |",
        "|:--|:--|:--|:--|:--|",
    ]
    for h_key, hv in horizons.items():
        md.append(f"| `{h_key}` | `{hv['mean_rev_ic']:+.4f}` | `{hv['hac_t']:+.2f}` | `{hv['q5_minus_q1_pct']:+.2f}%` | `{hv['n']}` |")
    md += [
        "",
        "## 2. Long-Only 역방향(`-Score`) 슬리브 성과 (`20d` 리밸런스, `CoreRegime v2`)",
        "",
        "| 구간 | `1x` Ret% / MDD% / SR | `2x` Ret% / SR | KRW PF | Top편중% | 연회전율 | 비용드래그%/yr |",
        "|:--|:--|:--|:--|:--|:--|:--|",
        f"| `IS-Train` | `{tr1['net_ret_pct']:+.2f}% / {tr1['mdd_pct']:.2f}% / {tr1['sharpe']:+.2f}` | `{tr2['net_ret_pct']:+.2f}% / {tr2['sharpe']:+.2f}` | `{tr1['krw_profit_factor']}` | `{tr1['top_symbol_pnl_share_pct']}%` | `{tr1['annual_turnover']}` | `{tr1['cost_drag_pct_yr']}` |",
        f"| `IS-Val` | `{vl1['net_ret_pct']:+.2f}% / {vl1['mdd_pct']:.2f}% / {vl1['sharpe']:+.2f}` | `{vl2['net_ret_pct']:+.2f}% / {vl2['sharpe']:+.2f}` | `{vl1['krw_profit_factor']}` | `{vl1['top_symbol_pnl_share_pct']}%` | `{vl1['annual_turnover']}` | `{vl1['cost_drag_pct_yr']}` |",
    ]
    OUT_MD.write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"Reversal IC verdict={payload['verdict']}")
    print(f"Saved -> {OUT_MD}")


if __name__ == "__main__":
    main()
