#!/usr/bin/env python
"""
AutoML Parameter Optimization using Optuna (Bayesian TPE).

Finds optimal parameters for CCI(9) Swing strategy efficiently.
TPE (Tree-structured Parzen Estimator) converges faster than grid search.

Usage:
    python scripts/optuna_optimize.py --stocks 10 --trials 50
    python scripts/optuna_optimize.py --stocks 20 --trials 100 --study study_v1
"""
from __future__ import annotations

import asyncio
import logging
import sys
from datetime import date
from pathlib import Path

import optuna
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
logging.basicConfig(level=logging.WARNING)
logger = logging.getLogger("optuna")

from src.backtest.engine import CostModel, run_backtest
from src.backtest.walk_forward import compute_extended_metrics
from scripts.run_real_backtest import fetch_historical_prices

optuna.logging.set_verbosity(optuna.logging.WARNING)


class BacktestObjective:
    """Optuna objective function wrapping the backtest engine."""

    def __init__(
        self,
        prices: dict[str, pd.DataFrame],
        universe: dict[date, list[str]],
        capital: int = 10_000_000,
    ):
        self._prices = prices
        self._universe = universe
        self._capital = capital

    def __call__(self, trial: optuna.Trial) -> float:
        params = {
            "cci_period": trial.suggest_int("cci_period", 5, 20),
            "sl_pct": trial.suggest_float("sl_pct", 0.01, 0.10, step=0.005),
            "tp_pct": trial.suggest_float("tp_pct", 0.05, 0.20, step=0.01),
            "hold_limit": trial.suggest_int("hold_limit", 5, 30, step=5),
            "trailing_atr_mult": trial.suggest_float("trailing_atr_mult", 1.5, 5.0, step=0.5),
            "risk_pct": trial.suggest_float("risk_pct", 0.005, 0.03, step=0.005),
        }

        output = run_backtest(
            self._prices, self._universe, capital=self._capital,
            cci_period=params["cci_period"],
            sl_pct=params["sl_pct"],
            tp_pct=params["tp_pct"],
            hold_limit=params["hold_limit"],
            trailing_atr_mult=params["trailing_atr_mult"],
            risk_pct=params["risk_pct"],
        )

        s = output.summary
        eq_values = [float(v) for v in output.equity_curve["equity"].values]
        ext = compute_extended_metrics(eq_values, output.trades)

        # Composite score: Sortino primary, penalize low trades
        if s.total_trades < 3:
            return -999.0

        score = ext.sortino_ratio * 0.5 + s.sharpe_ratio * 0.3 + (s.net_return_pct / 100) * 0.2

        trial.set_user_attr("net_return", s.net_return_pct)
        trial.set_user_attr("sharpe", s.sharpe_ratio)
        trial.set_user_attr("sortino", ext.sortino_ratio)
        trial.set_user_attr("mdd", s.max_drawdown_pct)
        trial.set_user_attr("trades", s.total_trades)

        return score


async def main(
    codes: list[str],
    capital: int = 10_000_000,
    start_date: date = date(2023, 1, 1),
    end_date: date = date(2024, 12, 31),
    n_trials: int = 50,
    study_name: str = "cci_swing_v1",
) -> int:
    print(f"Optuna Optimization: {n_trials} trials, {len(codes)} stocks")
    print(f"Period: {start_date} ~ {end_date}")
    print(f"Study: {study_name}")
    print("-" * 60)

    prices, universe = fetch_historical_prices(codes, start_date, end_date)
    objective = BacktestObjective(prices, universe, capital)

    study = optuna.create_study(
        study_name=study_name,
        direction="maximize",
        storage=f"sqlite:///output/{study_name}.db",
        load_if_exists=True,
    )

    study.optimize(objective, n_trials=n_trials, show_progress_bar=True)

    print("=" * 60)
    print("BEST PARAMETERS")
    print("=" * 60)
    best = study.best_params
    attrs = study.best_trial.user_attrs
    print(f"  CCI period        : {best['cci_period']}")
    print(f"  Stop-loss         : {best['sl_pct']:.1%}")
    print(f"  Take-profit       : {best['tp_pct']:.0%}")
    print(f"  Hold limit        : {best['hold_limit']} days")
    print(f"  Trailing ATR mult : {best['trailing_atr_mult']:.1f}")
    print(f"  Risk per trade    : {best['risk_pct']:.1%}")
    print(f"  ─────────────────────────────")
    print(f"  Net Return        : {attrs.get('net_return', 0):+.2f}%")
    print(f"  Sharpe            : {attrs.get('sharpe', 0):.2f}")
    print(f"  Sortino           : {attrs.get('sortino', 0):.2f}")
    print(f"  MDD               : {attrs.get('mdd', 0):+.2f}%")
    print(f"  Trades            : {attrs.get('trades', 0)}")
    print(f"  Best score        : {study.best_value:.4f}")
    print(f"  Trials completed  : {len(study.trials)}")

    # Show top 5 parameter importance
    try:
        importances = optuna.importance.get_param_importances(study)
        print("\nParameter Importance:")
        for name, imp in sorted(importances.items(), key=lambda x: -x[1])[:5]:
            print(f"  {name:20s}: {imp:.3f}")
    except Exception:
        pass

    return 0


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="Optuna hyperparameter optimization")
    p.add_argument("--stocks", type=int, default=10)
    p.add_argument("--trials", type=int, default=50)
    p.add_argument("--start", type=str, default="2023-01-01")
    p.add_argument("--end", type=str, default="2024-12-31")
    p.add_argument("--study", type=str, default="cci_swing_v1")

    args = p.parse_args()
    from scripts.run_real_backtest import DEFAULT_CODES
    codes = DEFAULT_CODES[:args.stocks]

    exit_code = asyncio.run(main(
        codes=codes, n_trials=args.trials,
        start_date=date.fromisoformat(args.start),
        end_date=date.fromisoformat(args.end),
        study_name=args.study,
    ))
    sys.exit(exit_code)
