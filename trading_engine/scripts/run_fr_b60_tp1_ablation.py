"""정본 FR+B60 기준 TP1·손절 패치(A/B/C) 변인 분리 IS 검증 러너.

사용:
  $env:PYTHONPATH="trading_engine/src;."
  .venv\\Scripts\\python.exe trading_engine/scripts/run_fr_b60_tp1_ablation.py

OOS(2024-01-01+)는 코드상 완전히 차단되어 있으며 열람하지 않는다.
"""

# ruff: noqa: T201, PLR0913, PLR0915, PLR2004, DTZ001

from __future__ import annotations

import hashlib
import json
import math
import subprocess
import sys
from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SCRIPTS_DIR = Path(__file__).resolve().parent
for _p in (str(_REPO_ROOT), str(_SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from run_cci_tuned_study import (  # noqa: E402
    DEFAULT_CAPITAL,
    IS_END,
    TRAIN_END,
    TRAIN_START,
    VAL_END,
    VAL_START,
    CoreRegimeGate,
    StockPanel,
    _build_entry_diagnostics,
    _compute_causal_breadth60_ew_all,
    _compute_metrics,
    _load_stock_panel,
    _market_state_from_regime,
    _should_lockout_on_close,
)
from trading_engine.backtest.engine import BacktestConfig, BacktestEngine, Trade  # noqa: E402
from trading_engine.execution.cost_model import KRX_SELL_TAX_BY_YEAR, CostModel  # noqa: E402
from trading_engine.execution.execution_models import ExecutionBar  # noqa: E402
from trading_engine.execution.execution_simulator import ExecutionSimulator  # noqa: E402
from trading_engine.portfolio.portfolio_manager import PortfolioManager  # noqa: E402
from trading_engine.portfolio.portfolio_snapshot import PortfolioSnapshot  # noqa: E402
from trading_engine.risk.risk_manager import RiskManager  # noqa: E402
from trading_engine.risk.risk_models import RiskConfig  # noqa: E402
from trading_engine.strategy.candidate_ranker import CandidateRanker  # noqa: E402
from trading_engine.strategy.cci_tuned import create_cci_tuned  # noqa: E402
from trading_engine.strategy.context import StrategyContext  # noqa: E402
from trading_engine.strategy.market_state import RegimeGate  # noqa: E402
from trading_engine.strategy.universe_selector import CciTunedUniverseSelector  # noqa: E402
from trading_engine.strategy_def.loader import (  # noqa: E402
    load_strategy_definition,
    strategy_definition_fingerprint,
    validate_strategy_definition,
)
from trading_engine.strategy_def.schemas import StrategyDefinition  # noqa: E402

_LEDGER_PATH = _REPO_ROOT / "docs" / "research" / "experiment_ledger.jsonl"
_PRESET_PATH = (
    _REPO_ROOT / "trading_engine" / "configs" / "strategies" / "cci_tuned_fr_b60_defensive.json"
)
_OUT_PATH = _REPO_ROOT / "trading_engine" / "reports" / "fr_b60_tp1_ablation_20261222.json"


def _tail_loss_stats(trades: list[Trade]) -> dict[str, float | int]:
    rets: list[float] = []
    for tr in trades:
        cost_basis = float(tr.entry_price * tr.entry_quantity)
        if cost_basis > 0:
            rets.append(float(tr.net_pnl) / cost_basis * 100.0)
    losses = [r for r in rets if r < 0]
    avg_loss = round(sum(losses) / len(losses), 2) if losses else 0.0
    min_loss = round(min(rets), 2) if rets else 0.0
    le_m10 = sum(1 for r in rets if r <= -10.0)
    return {"avg_loss_pct": avg_loss, "min_loss_pct": min_loss, "le_minus10_cnt": le_m10}


def _run_one(
    label: str,
    panel: StockPanel,
    timeline: list[datetime],
    defn: StrategyDefinition,
    regime_snapshots: dict[Any, Any],
    *,
    cost_mult: Decimal,
    gap_emergency_stop_pct: Decimal | None,
) -> dict[str, Any]:
    u = defn.universe
    c = defn.cci_tuning
    s = defn.sizing
    capital = DEFAULT_CAPITAL

    portfolio = PortfolioManager(capital)
    tax_map = {y: r * cost_mult for y, r in KRX_SELL_TAX_BY_YEAR.items()}
    cost_model = CostModel(
        fee_rate=Decimal("0.00015") * cost_mult,
        slippage_rate=Decimal("0.002") * cost_mult,
        sell_tax_by_year=tax_map,
    )
    execution = ExecutionSimulator(cost_model=cost_model)
    strategy = create_cci_tuned(c)
    risk = RiskManager(
        config=RiskConfig(
            max_position_pct=Decimal(str(s.max_position_pct)),
            max_order_pct=Decimal(str(s.max_position_pct)),
            max_total_invested_pct=Decimal(str(s.max_total_invested_pct)),
            min_cash_pct=Decimal(str(s.min_cash_pct)),
            max_positions=s.slot_count,
        )
    )
    engine = BacktestEngine(
        config=BacktestConfig(
            initial_capital=capital,
            start_date=timeline[0],
            end_date=timeline[-1],
            symbols=list(u.symbols),
            slot_count=s.slot_count,
        ),
        portfolio=portfolio,
        execution=execution,
        risk=risk,
    )

    ranker = CandidateRanker(defn.ranking)
    selector = CciTunedUniverseSelector.from_cache(u, panel.selector_cache)
    bar_index_by_ts = {ts: i for i, ts in enumerate(timeline)}
    entry_bar_idx: dict[str, int] = {}
    lockout_until_idx: dict[str, int] = {}
    fast_key = f"cci_{c.cci_fast_period}"
    slow_key = f"cci_{c.cci_slow_period}"

    def get_bar(symbol: str, ts: datetime) -> ExecutionBar:
        idx = panel.ts_to_idx.get(symbol, {}).get(ts)
        if idx is None:
            return ExecutionBar(
                symbol, ts, Decimal("0"), Decimal("0"), Decimal("0"), Decimal("0"), Decimal("0")
            )
        arr = panel.arrays[symbol]
        return ExecutionBar(
            symbol=symbol,
            timestamp=ts,
            open=Decimal(str(round(float(arr["open"][idx])))),
            high=Decimal(str(round(float(arr["high"][idx])))),
            low=Decimal(str(round(float(arr["low"][idx])))),
            close=Decimal(str(round(float(arr["close"][idx])))),
            volume=Decimal(str(round(float(arr["volume"][idx])))),
        )

    def get_prev_close(symbol: str, ts: datetime) -> Decimal | None:
        idx = panel.ts_to_idx.get(symbol, {}).get(ts)
        if idx is None or idx < 1:
            return None
        px = float(panel.arrays[symbol]["close"][idx - 1])
        return Decimal(str(round(px))) if px > 0 else None

    def get_regime(ts: datetime) -> CoreRegimeGate | None:
        return CoreRegimeGate(regime_snapshots.get(ts.date()))

    def on_trade_closed(trade: Trade) -> None:
        if _should_lockout_on_close(trade, c.stop_lockout_bars):
            exit_i = bar_index_by_ts.get(trade.exit_timestamp) if trade.exit_timestamp else None
            if exit_i is not None:
                lockout_until_idx[trade.symbol] = exit_i + c.stop_lockout_bars

    def get_signal(symbol: str, ts: datetime) -> Any:
        idx = panel.ts_to_idx.get(symbol, {}).get(ts)
        if idx is None or idx < 120:
            return None
        arr = panel.arrays[symbol]
        pos = portfolio.get_position(symbol)
        today_i = bar_index_by_ts[ts]
        if pos is not None:
            entry_bar_idx.setdefault(symbol, today_i)
            bars_held = today_i - entry_bar_idx[symbol]
        else:
            entry_bar_idx.pop(symbol, None)
            bars_held = 0

        fast_arr = arr[fast_key]
        lookback = max(1, c.oversold_lookback_bars)
        prev_slice = fast_arr[max(0, idx - lookback) : idx]
        valid_prev = prev_slice[np.isfinite(prev_slice)]
        recent_min = float(np.min(valid_prev)) if len(valid_prev) > 0 else None

        def _f(v: float) -> float | None:
            return float(v) if math.isfinite(v) else None

        entry_atr_val: float | None = None
        if pos is not None:
            entry_ts = getattr(pos, "entry_timestamp", None)
            entry_i = (
                panel.ts_to_idx.get(symbol, {}).get(entry_ts)
                if entry_ts is not None
                else None
            )
            if entry_i is not None:
                entry_atr_val = _f(arr["atr_pct"][entry_i])

        features = {
            "rsi_14": _f(arr["rsi_14"][idx]),
            "cci_20": _f(arr["cci_20"][idx]),
            "cci_9": _f(arr["cci_9"][idx]),
            "cci_9_prev": _f(arr["cci_9"][idx - 1]),
            "cci_fast": _f(fast_arr[idx]),
            "cci_fast_prev": _f(fast_arr[idx - 1]),
            "cci_fast_recent_min": recent_min,
            "cci_slow": _f(arr[slow_key][idx]),
            "atr_pct": _f(arr["atr_pct"][idx]),
            "entry_atr_pct": entry_atr_val,
            "close_ma20": _f(arr["close_ma20"][idx]),
            "close_ma60": _f(arr["close_ma60"][idx]),
            "volume_ratio_20": _f(arr["volume_ratio_20"][idx]),
            "close_position": _f(arr["close_position"][idx]),
            "body_pct": _f(arr["body_pct"][idx]),
        }
        snap = regime_snapshots.get(ts.date())
        ctx = StrategyContext(
            timestamp=ts,
            symbol=symbol,
            market_state=_market_state_from_regime(snap),
            position_held=pos is not None,
            bars_since_entry=bars_held,
            has_sufficient_history=True,
            features=features,
            entry_price=float(pos.average_entry_price) if pos is not None else 0.0,
            current_price=float(arr["close"][idx]),
            entry_timestamp=pos.entry_timestamp if pos is not None else None,
        )
        return strategy.on_bar(ctx)

    def get_universe(ts: datetime) -> list[str]:
        today_i = bar_index_by_ts[ts]
        stage1_syms, stage2_syms = selector.select_staged(ts)
        eligible = [
            sym for sym in stage2_syms if lockout_until_idx.get(sym, -1) <= today_i
        ]
        _, candidates = selector.extract_ranking_features(
            ts,
            stage1_syms,
            eligible,
            cci_fast_period=c.cci_fast_period,
            cci_slow_period=c.cci_slow_period,
        )
        if not candidates:
            return []
        return [str(sym) for sym in ranker.rank(candidates)]

    def get_order_qty(
        symbol: str,
        ts: datetime,
        bar: ExecutionBar,
        snap: PortfolioSnapshot,
        regime: RegimeGate | None,
    ) -> Decimal:
        px = bar.close if bar.close > 0 else bar.open
        if px <= 0:
            return Decimal("0")
        if regime is not None and (not regime.allow_new_entry or regime.max_gross_exposure <= 0):
            return Decimal("0")
        scale = (
            Decimal(str(min(1.0, max(0.0, regime.max_gross_exposure))))
            if regime is not None
            else Decimal("1")
        )
        idx = panel.ts_to_idx[symbol][ts]
        arr = panel.arrays[symbol]
        adtv_val = arr["adtv_20"][idx]
        atr_pct_val = arr["atr_pct"][idx]
        max_cash_budget = max(
            Decimal("0"), snap.cash - snap.equity * Decimal(str(s.min_cash_pct))
        )
        max_pos_budget = snap.equity * Decimal(str(s.max_position_pct))
        atr_eff = (
            float(atr_pct_val)
            if math.isfinite(atr_pct_val) and atr_pct_val > 0
            else s.min_stop_pct
        )
        stop_dist = max(c.atr_stop_mult * atr_eff, s.min_stop_pct)
        target_budget = snap.equity * Decimal(str(s.risk_per_trade_pct / stop_dist))
        part_cap = (
            Decimal(str(adtv_val * u.participation_cap))
            if math.isfinite(adtv_val) and adtv_val > 0
            else max_pos_budget
        )
        budget = min(target_budget, max_pos_budget, part_cap, max_cash_budget) * scale
        qty = int(budget / (px * Decimal("1.003")))
        return Decimal(max(0, qty))

    result = engine.run(
        timeline=timeline,
        get_bar=get_bar,
        get_signal=get_signal,
        get_regime=get_regime,
        get_universe=get_universe,
        get_order_qty=get_order_qty,
        max_daily_new_positions=s.max_daily_new_positions,
        get_prev_close=get_prev_close,
        on_trade_closed=on_trade_closed,
        enable_daily_mtm=True,
        gap_emergency_stop_pct=gap_emergency_stop_pct,
    )
    eq = [float(e.total_equity) for e in result.equity_curve]
    metrics = _compute_metrics(eq, result.trades, timeline, float(capital))
    diag = _build_entry_diagnostics(
        panel=panel,
        trades=result.trades,
        timeline=timeline,
        fast_key=fast_key,
        gap_skipped_count=int(result.universe_stats.get("gap_skipped_count", 0)),
    )
    tail = _tail_loss_stats(result.trades)
    final_prices = {
        p.symbol: p.current_price for p in portfolio.get_positions() if p.current_price > 0
    }
    violations = portfolio.verify_invariants(final_prices)
    return {
        "exp_id": label,
        "cost_mult": float(cost_mult),
        "fingerprint": strategy_definition_fingerprint(defn)[:12],
        **metrics,
        **tail,
        "tp1_cohort_net_pnl_sum": diag["tp1_cohort_net_pnl_sum"],
        "exit_reasons": diag["exit_reasons"],
        "invariants_ok": not violations,
    }


def _git_commit() -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"], cwd=_REPO_ROOT, text=True
        ).strip()
    except Exception:
        return "unknown"


def _append_ledger(entries: list[dict[str, Any]]) -> None:
    existing_lines = _LEDGER_PATH.read_text(encoding="utf-8").splitlines()
    max_trials = 0
    for line in existing_lines:
        if not line.strip():
            continue
        obj = json.loads(line)
        max_trials = max(max_trials, int(obj.get("n_trials", 0)))
    commit = _git_commit()
    with _LEDGER_PATH.open("a", encoding="utf-8") as f:
        for i, item in enumerate(entries, start=1):
            t = item["train_1x"]
            v = item["val_1x"]
            t2 = item["train_2x"]
            v2 = item["val_2x"]
            passed = bool(
                t["sharpe_ratio"] >= 0.50
                and v["sharpe_ratio"] >= 0.50
                and t2["total_return_pct"] > 0.0
                and v2["total_return_pct"] > 0.0
            )
            failures: list[str] = []
            if t["sharpe_ratio"] < 0.50:
                failures.append("is_train:sharpe<0.50")
            if v["sharpe_ratio"] < 0.50:
                failures.append("is_val:sharpe<0.50")
            if t2["total_return_pct"] <= 0.0:
                failures.append("is_train:cost_2x<=0")
            if v2["total_return_pct"] <= 0.0:
                failures.append("is_val:cost_2x<=0")
            rec = {
                "hypothesis_id": f"FR-B60-EXIT-{item['exp_id']}",
                "arm_name": f"fr_b60_{item['exp_id'].lower()}",
                "mode": "is_only",
                "stage1_passed": passed,
                "stage2_passed": False,
                "n_trials": max_trials + i,
                "git_commit": commit,
                "config_fingerprint": hashlib.sha256(
                    json.dumps(item["exp_id"] + t["fingerprint"], sort_keys=True).encode()
                ).hexdigest(),
                "is_train": {
                    "net_return_pct": t["total_return_pct"],
                    "max_drawdown_pct": t["max_drawdown_pct"],
                    "sharpe_ratio": t["sharpe_ratio"],
                    "cost_2x_ret_pct": t2["total_return_pct"],
                    "total_trades": t["trades"],
                    "tp1_cohort_net_pnl_sum": t["tp1_cohort_net_pnl_sum"],
                },
                "is_val": {
                    "net_return_pct": v["total_return_pct"],
                    "max_drawdown_pct": v["max_drawdown_pct"],
                    "sharpe_ratio": v["sharpe_ratio"],
                    "cost_2x_ret_pct": v2["total_return_pct"],
                    "total_trades": v["trades"],
                    "tp1_cohort_net_pnl_sum": v["tp1_cohort_net_pnl_sum"],
                },
                "failures": failures,
            }
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def main() -> None:
    from src.regime.core_regime import CoreRegimeConfig, evaluate_series  # noqa: PLC0415

    bench_path = _REPO_ROOT / "data" / "shared_cache" / "krx_etf" / "102110.pkl"
    bench = pd.read_pickle(bench_path)
    bench.index = pd.to_datetime(bench.index).tz_localize(None)
    if bench.index.max() > pd.Timestamp(IS_END):
        raise SystemExit("OOS detected in benchmark — blocked")

    panel = _load_stock_panel(
        _REPO_ROOT / "data" / "shared_cache" / "krx_stocks_v3",
        max_date=IS_END,
        allow_oos=False,
    )
    print(f"Loaded common stocks: {len(panel.raw_dfs)}")
    breadth_60 = _compute_causal_breadth60_ew_all(panel, bench.index, ma_window=60)
    snaps = evaluate_series(
        bench, cfg=CoreRegimeConfig(enable_fast_reclaim=True), breadth_60=breadth_60
    )
    regime_snapshots = {s.asof: s for s in snaps}

    all_dates = sorted(
        d.to_pydatetime()
        for d in bench.index
        if pd.Timestamp(TRAIN_START) <= d <= pd.Timestamp(VAL_END)
    )
    train_tl = [d for d in all_dates if TRAIN_START <= d <= TRAIN_END]
    val_tl = [d for d in all_dates if VAL_START <= d <= VAL_END]

    base = load_strategy_definition(_PRESET_PATH)
    e1 = replace(
        base,
        strategy_id="fr_b60_e1_tp1_raw",
        cci_tuning=replace(base.cci_tuning, tp1_sell_ratio=0.5, trail_atr_mult=2.0),
    )
    e2 = replace(
        e1,
        strategy_id="fr_b60_e2_tp1_guard",
        cci_tuning=replace(
            e1.cci_tuning, tp1_require_net_profit=True, tp1_cost_buffer_pct=0.008
        ),
    )
    e3 = replace(
        e2,
        strategy_id="fr_b60_e3_floor_time",
        cci_tuning=replace(
            e2.cci_tuning, trail_breakeven_floor=True, time_stop_only_before_tp1=True
        ),
    )
    e4 = replace(
        e3,
        strategy_id="fr_b60_e4_cap10",
        cci_tuning=replace(e3.cci_tuning, max_stop_loss_pct=0.10),
    )
    e5 = replace(
        e3,
        strategy_id="fr_b60_e5_cap08",
        cci_tuning=replace(e3.cci_tuning, max_stop_loss_pct=0.08),
    )

    specs: list[tuple[str, StrategyDefinition, Decimal | None]] = [
        ("E0_Base", base, None),
        ("E1_TP1_Raw", e1, None),
        ("E2_TP1_Guard", e2, None),
        ("E3_Floor_Time", e3, None),
        ("E4_Cap10", e4, Decimal("0.10")),
        ("E5_Cap08", e5, Decimal("0.08")),
    ]

    results: list[dict[str, Any]] = []
    for exp_id, defn, gap_cap in specs:
        validate_strategy_definition(defn)
        t1 = _run_one(exp_id, panel, train_tl, defn, regime_snapshots, cost_mult=Decimal("1"), gap_emergency_stop_pct=gap_cap)
        t2 = _run_one(exp_id, panel, train_tl, defn, regime_snapshots, cost_mult=Decimal("2"), gap_emergency_stop_pct=gap_cap)
        v1 = _run_one(exp_id, panel, val_tl, defn, regime_snapshots, cost_mult=Decimal("1"), gap_emergency_stop_pct=gap_cap)
        v2 = _run_one(exp_id, panel, val_tl, defn, regime_snapshots, cost_mult=Decimal("2"), gap_emergency_stop_pct=gap_cap)
        gate_ok = bool(
            t1["sharpe_ratio"] >= 0.50
            and v1["sharpe_ratio"] >= 0.50
            and t2["total_return_pct"] > 0.0
            and v2["total_return_pct"] > 0.0
        )
        results.append(
            {
                "exp_id": exp_id,
                "gate_pass": gate_ok,
                "train_1x": t1,
                "train_2x": t2,
                "val_1x": v1,
                "val_2x": v2,
            }
        )
        print(
            f"[{exp_id:<13}] "
            f"TR: {t1['total_return_pct']:+6.2f}% / MDD {t1['max_drawdown_pct']:5.2f}% / SR {t1['sharpe_ratio']:+5.2f} "
            f"(2x {t2['total_return_pct']:+6.2f}%) | "
            f"VL: {v1['total_return_pct']:+6.2f}% / MDD {v1['max_drawdown_pct']:5.2f}% / SR {v1['sharpe_ratio']:+5.2f} "
            f"(2x {v2['total_return_pct']:+6.2f}%) | GATE={'PASS' if gate_ok else 'FAIL'}"
        )

    payload = {
        "generated_at_kst": "2026-12-22",
        "oos_sealed": True,
        "preset": str(_PRESET_PATH.name),
        "train_period": f"{TRAIN_START.date()} ~ {TRAIN_END.date()}",
        "val_period": f"{VAL_START.date()} ~ {VAL_END.date()}",
        "results": results,
    }
    _OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    _OUT_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    _append_ledger(results)
    print(f"\nSaved ablation -> {_OUT_PATH}")
    print(f"Appended 6 IS-only entries -> {_LEDGER_PATH}")


if __name__ == "__main__":
    main()
