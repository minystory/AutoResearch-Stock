"""
AutoResearchStock — Deterministic rule engine for trade decisions.

The rule engine evaluates entry and exit conditions using pre-computed
technical indicators. It is fully deterministic — no ML, no LLM, no randomness.
All decisions follow the same logic in backtest and live trading.

Modules:
  entry.py  — 8 buy conditions
  exit.py   — 4 exit types (stop-loss, take-profit, time, trend-exhaustion)
"""
from __future__ import annotations
