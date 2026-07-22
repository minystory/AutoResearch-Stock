"""Strategy Definition — 전략 구성 스키마.

11_STRATEGY_DEFINITION.md §7~§20 근거.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class UniverseDefinition:
    market: str = "KRX"
    symbols: list[str] = field(default_factory=list)
    min_price: float | None = None
    max_price: float | None = None


@dataclass
class StrategyParameters:
    entry_threshold: float = 0.60
    exit_threshold: float = 0.40
    stop_loss_pct: float = 0.02
    take_profit_pct: float = 0.05
    max_holding_days: int = 20


@dataclass
class StrategyDefinition:
    strategy_id: str
    version: str = "1.0.0"
    universe: UniverseDefinition = field(default_factory=UniverseDefinition)
    parameters: StrategyParameters = field(default_factory=StrategyParameters)


@dataclass
class StrategyExperiment:
    experiment_id: str
    strategy_id: str
    base_version: str
    change_description: str
    hypothesis: str
    parameters: dict = field(default_factory=dict)
    data_period: str = ""
    result: dict = field(default_factory=dict)
