"""Track 2 Alpha Track A — 0-Trial Step0: 저회전 20일+ Mom6-1 + Flow20 + CoreRegime v2.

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
from datetime import datetime
from typing import Any

import numpy as np
import pandas as pd

_REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from src.regime.core_regime import CoreRegimeConfig, EngineRegime, evaluate_series  # noqa: E402

IS_END = pd.Timestamp("2023-12-31")
TRAIN_START = pd.Timestamp("2016-04-01")
TRAIN_END = pd.Timestamp("2020-12-31")
VAL_START = pd.Timestamp("2021-01-01")
VAL_END = pd.Timestamp("2023-12-31")

FEE_RATE = 0.00015
SLIP_RATE = 0.0020
SELL_TAX_BY_YEAR = {
    2016: 0.0030,
    2017: 0.0030,
    2018: 0.0030,
    2019: 0.0030,
    2020: 0.0025,
    2021: 0.0023,
    2022: 0.0023,
    2023: 0.0020,
}

OUT_JSON = _REPO_ROOT / "docs" / "research" / "step0-alpha-a-mom-flow-20261222.json"
OUT_MD = _REPO_ROOT / "docs" / "research" / "step0-alpha-a-mom-flow-20261222.md"


def _load_etf_is(code: str) -> pd.DataFrame:
    df = pd.read_pickle(_REPO_ROOT / "data" / "shared_cache" / "krx_etf" / f"{code}.pkl")
    df.index = pd.to_datetime(df.index).tz_localize(None).normalize()
    df = df.loc[df.index <= IS_END].sort_index()
    assert df.index.max() <= IS_END, f"OOS leaked in ETF {code}"
    return df


def _load_pit_shares(path: pathlib.Path) -> tuple[list[str], dict[str, list[tuple[pd.Timestamp, float]]]]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    seed_codes = [str(c).zfill(6) for c in raw["seed_codes"]]
    by_code: dict[str, list[tuple[pd.Timestamp, float]]] = defaultdict(list)
    for rec in raw["share_records"]:
        av = pd.Timestamp(rec["available_date"])
        if av > IS_END:
            continue
        sh = rec.get("common_shares")
        if sh is None or not math.isfinite(float(sh)) or float(sh) <= 0:
            continue
        by_code[str(rec["code"]).zfill(6)].append((av, float(sh)))
    for code in by_code:
        by_code[code].sort(key=lambda x: x[0])
    return seed_codes, by_code


def _load_pit_safety(path: pathlib.Path) -> dict[str, list[tuple[pd.Timestamp, bool]]]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    by_code: dict[str, list[tuple[pd.Timestamp, bool]]] = defaultdict(list)
    for rec in raw:
        av = pd.Timestamp(rec["available_date"])
        if av > IS_END:
            continue
        op = rec.get("operating_income")
        dr = rec.get("debt_ratio")
        ok = (
            op is not None
            and dr is not None
            and math.isfinite(float(op))
            and math.isfinite(float(dr))
            and float(op) > 0.0
            and 0.0 <= float(dr) <= 200.0
        )
        by_code[str(rec["code"]).zfill(6)].append((av, ok))
    for code in by_code:
        by_code[code].sort(key=lambda x: x[0])
    return by_code


def _load_flow_is(flow_dir: pathlib.Path, allowed_codes: set[str]) -> dict[str, pd.Series]:
    chunks: dict[str, list[pd.Series]] = defaultdict(list)
    for p in sorted(flow_dir.glob("*.pkl")):
        code = p.name.split("_")[0].zfill(6)
        if code not in allowed_codes:
            continue
        # 파일명 끝날짜가 IS 이전인지 우선 스킵 최적화
        df = pd.read_pickle(p)
        if df is None or len(df) == 0:
            continue
        idx = pd.to_datetime(df.index).tz_localize(None).normalize()
        df = df.copy()
        df.index = idx
        df = df.loc[df.index <= IS_END]
        if len(df) == 0:
            continue
        if "net_sum" in df.columns:
            s = pd.to_numeric(df["net_sum"], errors="coerce")
        else:
            s = pd.to_numeric(df["foreign_net"], errors="coerce").fillna(0.0) + pd.to_numeric(
                df["inst_net"], errors="coerce"
            ).fillna(0.0)
        chunks[code].append(s)
    out: dict[str, pd.Series] = {}
    for code, parts in chunks.items():
        merged = pd.concat(parts).sort_index()
        merged = merged[~merged.index.duplicated(keep="last")]
        out[code] = merged
    return out


def _asof_series(
    calendar: pd.DatetimeIndex,
    records: list[tuple[pd.Timestamp, float]],
) -> pd.Series:
    if not records:
        return pd.Series(np.nan, index=calendar, dtype=float)
    dates = pd.DatetimeIndex([r[0] for r in records])
    vals = np.array([r[1] for r in records], dtype=float)
    s = pd.Series(vals, index=dates)
    s = s[~s.index.duplicated(keep="last")]
    return s.reindex(calendar.union(s.index)).sort_index().ffill().reindex(calendar)


def _asof_bool_series(
    calendar: pd.DatetimeIndex,
    records: list[tuple[pd.Timestamp, bool]],
) -> pd.Series:
    if not records:
        return pd.Series(False, index=calendar, dtype=bool)
    dates = pd.DatetimeIndex([r[0] for r in records])
    vals = np.array([r[1] for r in records], dtype=bool)
    s = pd.Series(vals, index=dates)
    s = s[~s.index.duplicated(keep="last")]
    return s.reindex(calendar.union(s.index)).sort_index().ffill().reindex(calendar).fillna(False).astype(bool)


def _hac_t_stat(xs: np.ndarray, lag: int = 5) -> float:
    x = xs[np.isfinite(xs)]
    n = len(x)
    if n < 10:
        return 0.0
    mu = float(np.mean(x))
    xc = x - mu
    gamma0 = float(np.dot(xc, xc) / n)
    var = gamma0
    for k in range(1, min(lag, n - 1) + 1):
        w = 1.0 - k / (lag + 1.0)
        cov = float(np.dot(xc[k:], xc[:-k]) / n)
        var += 2.0 * w * cov
    se = math.sqrt(max(var, 1e-18) / n)
    return float(mu / se)


def _compute_metrics_from_daily(
    daily_rets: np.ndarray,
    bench_rets: np.ndarray,
) -> dict[str, float]:
    if len(daily_rets) < 5:
        return {"net_ret_pct": 0.0, "mdd_pct": 0.0, "sharpe": 0.0, "beta": 0.0, "alpha_t": 0.0, "excess_ret_pct": 0.0}
    eq = np.cumprod(1.0 + daily_rets)
    beq = np.cumprod(1.0 + bench_rets)
    net_ret = (eq[-1] - 1.0) * 100.0
    ex_ret = (eq[-1] - beq[-1]) * 100.0
    peaks = np.maximum.accumulate(eq)
    mdd = float(np.min(eq / peaks - 1.0) * 100.0)
    sd = float(np.std(daily_rets, ddof=1))
    sr = float(np.mean(daily_rets) / sd * math.sqrt(252.0)) if sd > 1e-12 else 0.0
    bv = float(np.var(bench_rets, ddof=1))
    beta = float(np.cov(daily_rets, bench_rets, ddof=1)[0, 1] / bv) if bv > 1e-12 else 0.0
    resid = daily_rets - beta * bench_rets
    rsd = float(np.std(resid, ddof=1))
    alpha_t = float(np.mean(resid) / rsd * math.sqrt(len(resid))) if rsd > 1e-12 else 0.0
    return {
        "net_ret_pct": round(net_ret, 2),
        "excess_ret_pct": round(ex_ret, 2),
        "mdd_pct": round(mdd, 2),
        "sharpe": round(sr, 2),
        "beta": round(beta, 2),
        "alpha_t": round(alpha_t, 2),
    }


def _rank_z(series: pd.Series) -> pd.Series:
    valid = series.dropna()
    if len(valid) < 5:
        return pd.Series(np.nan, index=series.index)
    r = valid.rank(pct=True)
    sd = float(r.std(ddof=0))
    if sd <= 1e-12:
        return pd.Series(0.0, index=valid.index).reindex(series.index)
    return ((r - r.mean()) / sd).reindex(series.index)


def _simulate_sleeve(
    calendar: pd.DatetimeIndex,
    close_df: pd.DataFrame,
    open_df: pd.DataFrame,
    score_df: pd.DataFrame,
    eligible_df: pd.DataFrame,
    vol60_df: pd.DataFrame,
    regime_scale: np.ndarray,
    bench_rets: np.ndarray,
    cash_rets: np.ndarray | None,
    *,
    start: pd.Timestamp,
    end: pd.Timestamp,
    cost_mult: float,
    rebal_every: int = 20,
    top_k: int = 10,
    buffer_rank: int = 20,
    seed: int | None = None,
    use_random_placebo: bool = False,
) -> dict[str, Any]:
    rng = np.random.default_rng(seed) if use_random_placebo else None
    mask = (calendar >= start) & (calendar <= end)
    idxs = np.flatnonzero(mask)
    if len(idxs) < 25:
        return {}

    close_np = close_df.to_numpy(dtype=float)
    open_np = open_df.to_numpy(dtype=float)
    codes = list(close_df.columns)
    code_to_col = {c: i for i, c in enumerate(codes)}

    init_cap = 50_000_000.0
    equity = init_cap
    weights: dict[str, float] = {}
    daily_rets: list[float] = []
    b_rets: list[float] = []
    sym_pnl: dict[str, float] = defaultdict(float)
    total_turnover = 0.0
    total_cost_krw = 0.0
    pos_pnl_sum = 0.0
    neg_pnl_sum = 0.0

    for k, i in enumerate(idxs):
        dt = calendar[i]
        prev_eq = equity
        # D-1 종가 기준 리밸런스 판단 -> D 시가 체결 가정(단순 벡터/포트폴리오 슬리브)
        if k == 0 or (k % rebal_every == 0):
            sig_i = i - 1
            if sig_i >= 0:
                elig_row = eligible_df.iloc[sig_i]
                cand_codes = [c for c in codes if bool(elig_row.iloc[code_to_col[c]])]
                scale = float(regime_scale[sig_i])
                new_weights: dict[str, float] = {}
                if scale > 0.0 and cand_codes:
                    if use_random_placebo and rng is not None:
                        pick_n = min(top_k, len(cand_codes))
                        picked = list(rng.choice(cand_codes, size=pick_n, replace=False))
                    else:
                        sc = score_df.iloc[sig_i][cand_codes].dropna().sort_values(ascending=False)
                        kept = [c for c in weights if c in sc.index and sc.index.get_loc(c) < buffer_rank]
                        picked = kept[:top_k]
                        for c in sc.index:
                            if len(picked) >= top_k:
                                break
                            if c not in picked:
                                picked.append(c)
                    if picked:
                        ivs = {}
                        for c in picked:
                            v = float(vol60_df.iloc[sig_i, code_to_col[c]])
                            ivs[c] = (1.0 / v) if (math.isfinite(v) and v > 1e-6) else 0.0
                        s_iv = sum(ivs.values())
                        if s_iv > 0:
                            new_weights = {c: (ivs[c] / s_iv) * scale for c in picked if ivs[c] > 0}
                # 회전율 및 실효 비용 차감
                all_syms = set(weights) | set(new_weights)
                sell_notional = 0.0
                buy_notional = 0.0
                for c in all_syms:
                    dw = new_weights.get(c, 0.0) - weights.get(c, 0.0)
                    if dw < 0:
                        sell_notional += abs(dw)
                    elif dw > 0:
                        buy_notional += dw
                tax = SELL_TAX_BY_YEAR.get(dt.year, 0.0020)
                cost_frac = (
                    buy_notional * (FEE_RATE + SLIP_RATE)
                    + sell_notional * (FEE_RATE + SLIP_RATE + tax)
                ) * cost_mult
                cost_krw = equity * cost_frac
                equity -= cost_krw
                total_cost_krw += cost_krw
                total_turnover += 0.5 * (buy_notional + sell_notional)
                weights = new_weights

        # 일간 수익률 (전일 종가 -> 당일 종가, 또는 리밸일 D 시가 체결 보정 생략 근사)
        eq_after_cost = equity
        port_ret = 0.0
        invested = sum(weights.values())
        for c, w in weights.items():
            col = code_to_col[c]
            p0 = close_np[i - 1, col] if i > 0 else np.nan
            p1 = close_np[i, col]
            if k % rebal_every == 0:
                # 리밸런스 당일은 시가->종가 수익률 반영
                p0 = open_np[i, col]
            if math.isfinite(p0) and math.isfinite(p1) and p0 > 0 and p1 > 0:
                r = p1 / p0 - 1.0
                pnl_c = eq_after_cost * w * r
                sym_pnl[c] += pnl_c
                port_ret += w * r
        cash_w = max(0.0, 1.0 - invested)
        if cash_rets is not None and cash_w > 0:
            port_ret += cash_w * float(cash_rets[i])
        equity = eq_after_cost * (1.0 + port_ret)
        daily_rets.append(equity / max(prev_eq, 1.0) - 1.0)
        b_rets.append(float(bench_rets[i]))

    dr = np.asarray(daily_rets, dtype=float)
    br = np.asarray(b_rets, dtype=float)
    years = max(len(dr) / 252.0, 0.01)
    for pnl in sym_pnl.values():
        if pnl > 0:
            pos_pnl_sum += pnl
        elif pnl < 0:
            neg_pnl_sum += abs(pnl)
    krw_pf = (pos_pnl_sum / neg_pnl_sum) if neg_pnl_sum > 0 else 0.0
    total_pos = sum(v for v in sym_pnl.values() if v > 0)
    top_share = (max(sym_pnl.values(), default=0.0) / total_pos * 100.0) if total_pos > 0 else 0.0
    out = _compute_metrics_from_daily(dr, br)
    out.update(
        {
            "krw_profit_factor": round(krw_pf, 2),
            "top_symbol_pnl_share_pct": round(top_share, 2),
            "annual_turnover": round(total_turnover / years, 2),
            "cost_drag_pct_yr": round((total_cost_krw / init_cap * 100.0) / years, 2),
            "daily_rets": daily_rets,
        }
    )
    return out


def main() -> None:
    bench = _load_etf_is("102110")
    cash_etf = _load_etf_is("130730")
    core_etfs = {c: _load_etf_is(c) for c in ("102110", "130730", "132030", "138230", "143850", "152380")}

    seed_codes, pit_shares = _load_pit_shares(_REPO_ROOT / "data" / "exports" / "pit_mcap_h005_is.json")
    pit_safety = _load_pit_safety(_REPO_ROOT / "data" / "exports" / "dart_pit_qmj_h005_is.json")
    flow_map = _load_flow_is(_REPO_ROOT / "data" / "flow_cache_oos", set(seed_codes))

    calendar = bench.index
    close_dict: dict[str, pd.Series] = {}
    open_dict: dict[str, pd.Series] = {}
    vol_dict: dict[str, pd.Series] = {}
    mcap_dict: dict[str, pd.Series] = {}
    safe_dict: dict[str, pd.Series] = {}
    flow20_dict: dict[str, pd.Series] = {}

    stocks_dir = _REPO_ROOT / "data" / "shared_cache" / "krx_stocks_v3"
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
        close_dict[code] = cl
        open_dict[code] = op
        vol_dict[code] = vo
        mcap_dict[code] = cl * sh
        safe_dict[code] = _asof_bool_series(calendar, pit_safety.get(code, []))
        fl = flow_map.get(code)
        if fl is not None:
            fl_al = fl.reindex(calendar).fillna(0.0)
            flow20_dict[code] = fl_al.rolling(20, min_periods=10).sum() / sh.replace(0.0, np.nan)
        else:
            flow20_dict[code] = pd.Series(np.nan, index=calendar, dtype=float)

    print(f"Loaded seed stocks: {len(close_dict)} (flow coverage: {sum(1 for s in flow20_dict.values() if s.notna().any())})")

    close_df = pd.DataFrame(close_dict, index=calendar)
    open_df = pd.DataFrame(open_dict, index=calendar)
    vol_df = pd.DataFrame(vol_dict, index=calendar)
    mcap_df = pd.DataFrame(mcap_dict, index=calendar)
    safe_df = pd.DataFrame(safe_dict, index=calendar).fillna(False).astype(bool)
    flow20_df = pd.DataFrame(flow20_dict, index=calendar)

    adtv20_df = (close_df * vol_df).rolling(20, min_periods=20).mean()
    mom6_1_df = close_df.shift(21) / close_df.shift(126) - 1.0
    ret_df = close_df.pct_change(fill_method=None)
    vol60_df = ret_df.rolling(60, min_periods=30).std()

    # PIT_MCap Top-150 & ADTV20 >= 20억 & DART 안전망
    mcap_rank_df = mcap_df.rank(axis=1, ascending=False, method="first")
    eligible_df = (mcap_rank_df <= 150) & (adtv20_df >= 2_000_000_000.0) & safe_df & (close_df > 0)

    # 횡단면 Rank Z-Score 결합 (eligible 종목 내)
    z_mom_df = pd.DataFrame(np.nan, index=calendar, columns=close_df.columns)
    z_flow_df = pd.DataFrame(np.nan, index=calendar, columns=close_df.columns)
    for i in range(len(calendar)):
        elig = eligible_df.iloc[i]
        if int(elig.sum()) < 10:
            continue
        z_mom_df.iloc[i] = _rank_z(mom6_1_df.iloc[i].where(elig))
        z_flow_df.iloc[i] = _rank_z(flow20_df.iloc[i].where(elig))
    score_df = 0.5 * z_mom_df + 0.5 * z_flow_df

    # prefix invariance 검증 (단일 날짜 절단 대조)
    check_dt = pd.Timestamp("2022-06-15")
    c_pos = calendar.get_indexer([check_dt], method="pad")[0]
    trunc_mom = close_df.iloc[: c_pos + 1].shift(21) / close_df.iloc[: c_pos + 1].shift(126) - 1.0
    diff_mom = float(np.nanmax(np.abs(trunc_mom.iloc[-1].to_numpy() - mom6_1_df.iloc[c_pos].to_numpy())))
    prefix_invariance_ok = math.isfinite(diff_mom) and diff_mom < 1e-12

    # CoreRegime v2 노출 스케일
    snaps = evaluate_series(bench, cfg=CoreRegimeConfig(enable_fast_reclaim=True))
    scale_map = {
        s.asof: (0.0 if s.state in (EngineRegime.BEAR, EngineRegime.CRISIS, EngineRegime.UNKNOWN) else float(s.max_gross_exposure))
        for s in snaps
    }
    regime_scale = np.array([scale_map.get(d.date(), 0.0) for d in calendar], dtype=float)

    bench_rets = bench["close"].pct_change().fillna(0.0).to_numpy(dtype=float)
    cash_rets = cash_etf["close"].reindex(calendar).ffill().pct_change().fillna(0.0).to_numpy(dtype=float)
    defended_proxy = pd.concat(
        [df["close"].reindex(calendar).ffill().pct_change().fillna(0.0) for df in core_etfs.values()],
        axis=1,
    ).mean(axis=1)

    # H20 Rank IC (HAC t) 비교: Mom6-1 / Flow20 / 결합
    fwd20 = close_df.shift(-20) / close_df - 1.0
    ic_mom, ic_flow, ic_comb = [], [], []
    for i in range(130, len(calendar) - 21, 5):
        elig = eligible_df.iloc[i]
        if int(elig.sum()) < 20:
            continue
        f20 = fwd20.iloc[i].where(elig)
        for arr, sc in ((ic_mom, mom6_1_df.iloc[i]), (ic_flow, flow20_df.iloc[i]), (ic_comb, score_df.iloc[i])):
            pair = pd.concat([sc.where(elig), f20], axis=1).dropna()
            if len(pair) >= 15:
                arr.append(float(pair.iloc[:, 0].rank().corr(pair.iloc[:, 1].rank())))
    ic_summary = {
        "mom_6_1": {"mean_ic": round(float(np.mean(ic_mom)), 4), "hac_t": round(_hac_t_stat(np.asarray(ic_mom)), 2), "n": len(ic_mom)},
        "flow_20": {"mean_ic": round(float(np.mean(ic_flow)), 4), "hac_t": round(_hac_t_stat(np.asarray(ic_flow)), 2), "n": len(ic_flow)},
        "combined_50_50": {"mean_ic": round(float(np.mean(ic_comb)), 4), "hac_t": round(_hac_t_stat(np.asarray(ic_comb)), 2), "n": len(ic_comb)},
    }

    report: dict[str, Any] = {
        "generated_at_kst": "2026-12-22",
        "oos_sealed": True,
        "zero_trial": True,
        "prefix_invariance_ok": prefix_invariance_ok,
        "seed_stocks_loaded": len(close_dict),
        "ic_h20": ic_summary,
        "splits": {},
    }

    for sp_name, st, en in (("is_train", TRAIN_START, TRAIN_END), ("is_val", VAL_START, VAL_END)):
        s1_pure = _simulate_sleeve(
            calendar, close_df, open_df, score_df, eligible_df, vol60_df, regime_scale, bench_rets, None,
            start=st, end=en, cost_mult=1.0
        )
        s2_pure = _simulate_sleeve(
            calendar, close_df, open_df, score_df, eligible_df, vol60_df, regime_scale, bench_rets, None,
            start=st, end=en, cost_mult=2.0
        )
        s1_cash = _simulate_sleeve(
            calendar, close_df, open_df, score_df, eligible_df, vol60_df, regime_scale, bench_rets, cash_rets,
            start=st, end=en, cost_mult=1.0
        )
        placebo_rets = []
        for sd in range(5):
            pr = _simulate_sleeve(
                calendar, close_df, open_df, score_df, eligible_df, vol60_df, regime_scale, bench_rets, None,
                start=st, end=en, cost_mult=1.0, seed=100 + sd, use_random_placebo=True
            )
            placebo_rets.append(pr["net_ret_pct"])
        mask = (calendar >= st) & (calendar <= en)
        eq_rets = pd.Series(s1_pure["daily_rets"], index=calendar[mask])
        corr_def = float(eq_rets.corr(defended_proxy.loc[mask]))
        for d in (s1_pure, s2_pure, s1_cash):
            d.pop("daily_rets", None)
        report["splits"][sp_name] = {
            "pure_1x": s1_pure,
            "pure_2x": s2_pure,
            "with_130730_1x": s1_cash,
            "placebo_median_ret_pct": round(float(np.median(placebo_rets)), 2),
            "corr_defended_core_proxy": round(corr_def, 3),
        }

    tr1, tr2 = report["splits"]["is_train"]["pure_1x"], report["splits"]["is_train"]["pure_2x"]
    vl1, vl2 = report["splits"]["is_val"]["pure_1x"], report["splits"]["is_val"]["pure_2x"]
    go = bool(
        tr2["net_ret_pct"] > 0
        and vl2["net_ret_pct"] > 0
        and tr1["sharpe"] >= 0.70
        and vl1["sharpe"] >= 0.70
        and tr1["top_symbol_pnl_share_pct"] <= 25.0
        and vl1["top_symbol_pnl_share_pct"] <= 25.0
        and tr1["net_ret_pct"] > report["splits"]["is_train"]["placebo_median_ret_pct"]
        and vl1["net_ret_pct"] > report["splits"]["is_val"]["placebo_median_ret_pct"]
        and tr1["krw_profit_factor"] >= 1.3
        and vl1["krw_profit_factor"] >= 1.3
    )
    report["verdict"] = "GO" if go else "NOGO"

    OUT_JSON.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    md = [
        "# Alpha Track A — Step0 진단 보고서 (`Mom6-1 + Flow20 + CoreRegime v2`)",
        "",
        f"- **작성일**: `2026-12-22 KST` | **0-Trial** | `OOS(2024+)` 봉인 | `prefix_invariance_ok={prefix_invariance_ok}`",
        f"- **판정**: **`{report['verdict']}`**",
        "",
        "## 1. H20 Rank IC (HAC t)",
        f"- `Mom_6_1`: IC `{ic_summary['mom_6_1']['mean_ic']}`, HAC t `{ic_summary['mom_6_1']['hac_t']}` (n={ic_summary['mom_6_1']['n']})",
        f"- `Flow20`: IC `{ic_summary['flow_20']['mean_ic']}`, HAC t `{ic_summary['flow_20']['hac_t']}` (n={ic_summary['flow_20']['n']})",
        f"- `Combined (0.5+0.5)`: IC `{ic_summary['combined_50_50']['mean_ic']}`, HAC t `{ic_summary['combined_50_50']['hac_t']}` (n={ic_summary['combined_50_50']['n']})",
        "",
        "## 2. IS-Train / IS-Val 성과표",
        "",
        "| 구간 | `1x` Ret% / MDD% / SR | `2x` Ret% / SR | KRW PF | Top편중% | 연회전율 | 비용드래그%/yr | `130730` 결합 Ret% | Placebo 중앙값% | `defended_core` 상관 |",
        "|:--|:--|:--|:--|:--|:--|:--|:--|:--|:--|",
        f"| `IS-Train` | `{tr1['net_ret_pct']:+.2f}% / {tr1['mdd_pct']:.2f}% / {tr1['sharpe']:+.2f}` | `{tr2['net_ret_pct']:+.2f}% / {tr2['sharpe']:+.2f}` | `{tr1['krw_profit_factor']}` | `{tr1['top_symbol_pnl_share_pct']}%` | `{tr1['annual_turnover']}` | `{tr1['cost_drag_pct_yr']}` | `{report['splits']['is_train']['with_130730_1x']['net_ret_pct']:+.2f}%` | `{report['splits']['is_train']['placebo_median_ret_pct']:+.2f}%` | `{report['splits']['is_train']['corr_defended_core_proxy']}` |",
        f"| `IS-Val` | `{vl1['net_ret_pct']:+.2f}% / {vl1['mdd_pct']:.2f}% / {vl1['sharpe']:+.2f}` | `{vl2['net_ret_pct']:+.2f}% / {vl2['sharpe']:+.2f}` | `{vl1['krw_profit_factor']}` | `{vl1['top_symbol_pnl_share_pct']}%` | `{vl1['annual_turnover']}` | `{vl1['cost_drag_pct_yr']}` | `{report['splits']['is_val']['with_130730_1x']['net_ret_pct']:+.2f}%` | `{report['splits']['is_val']['placebo_median_ret_pct']:+.2f}%` | `{report['splits']['is_val']['corr_defended_core_proxy']}` |",
    ]
    OUT_MD.write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"Track A verdict={report['verdict']} prefix_ok={prefix_invariance_ok}")
    print(f"Saved -> {OUT_MD}")


if __name__ == "__main__":
    main()
