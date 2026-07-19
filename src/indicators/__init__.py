"""
AutoResearchStock — Technical indicator calculation package.

All functions are pure (no I/O, no state) and operate on pandas DataFrames
with OHLCV columns. Every function returns a new pandas Series or DataFrame.

Indicators:
  - cci()       Commodity Channel Index (typical period=9)
  - adx()       Average Directional Index
  - atr()       Average True Range
  - ma()        Simple Moving Average (configurable period)
  - rsi()       Relative Strength Index
  - bb()        Bollinger Bands
  - macd()      Moving Average Convergence Divergence
"""
from __future__ import annotations

from src.indicators.technical import adx, atr, bb, cci, ma, macd, rsi

__all__ = ["cci", "adx", "atr", "ma", "rsi", "bb", "macd"]
