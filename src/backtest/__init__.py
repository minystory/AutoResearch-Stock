"""
AutoResearchStock — Backtest engine package.

Modules:
  engine.py  — Core backtest loop, cost model, and metric computation
  report.py  — Markdown report generation from BacktestOutput
"""
from __future__ import annotations

from src.backtest.engine import CostModel, run_backtest
from src.backtest.summary import BacktestOutput, BacktestSummary, TradeRecord

__all__ = ["BacktestOutput", "BacktestSummary", "CostModel", "TradeRecord", "run_backtest"]
