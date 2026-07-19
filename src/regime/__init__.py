"""AutoResearchStock — Market regime detection package."""
from __future__ import annotations

from src.regime.state import MarketState, adapt_parameters, compute_atr_stop_distance

__all__ = ["MarketState", "adapt_parameters", "compute_atr_stop_distance"]
