"""
AutoResearchStock — Backtest engine package.

Modules:
  engine.py  — Core backtest loop, cost model, and metric computation
  report.py  — Markdown report generation from BacktestOutput

Public names are resolved lazily (PEP 562) so submodules such as
``src.backtest.kr_guard`` can be imported without initializing the full
engine, which would otherwise create an import cycle with
``src.rule_engine``.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from src.backtest.engine import CostModel, run_backtest
    from src.backtest.summary import BacktestOutput, BacktestSummary, TradeRecord

__all__ = ["BacktestOutput", "BacktestSummary", "CostModel", "TradeRecord", "run_backtest"]

_ENGINE_NAMES = frozenset({"CostModel", "run_backtest"})
_SUMMARY_NAMES = frozenset({"BacktestOutput", "BacktestSummary", "TradeRecord"})


def __getattr__(name: str) -> Any:
    if name in _ENGINE_NAMES:
        from src.backtest import engine  # noqa: PLC0415

        return getattr(engine, name)
    if name in _SUMMARY_NAMES:
        from src.backtest import summary  # noqa: PLC0415

        return getattr(summary, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
