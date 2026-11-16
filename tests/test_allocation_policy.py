import pandas as pd
import pytest

from src.portfolio.allocation import AllocatorConfig, FixedAllocationPolicy
from src.portfolio.risk import PortfolioRiskManager
from src.regime.state_machine import RegimePhase, RegimeStateMachine


def test_allocation_table_is_fixed() -> None:
    policy = FixedAllocationPolicy()
    strong = policy.target(RegimePhase.BULLISH_STRONG)
    assert strong.exposure == pytest.approx(0.70)
    assert strong.legs == {"growth": 0.40, "vcp": 0.30}
    assert sum(strong.legs.values()) == pytest.approx(strong.exposure)


def test_all_regimes_are_defined_and_avwap_is_absent() -> None:
    policy = FixedAllocationPolicy()
    for phase in RegimePhase:
        target = policy.target(phase)
        assert "avwap_pullback" not in target.legs
        assert sum(target.legs.values()) == pytest.approx(target.exposure)


def test_bearish_has_zero_exposure() -> None:
    assert FixedAllocationPolicy().target(RegimePhase.BEARISH).exposure == 0.0


def _market() -> pd.DataFrame:
    idx = pd.date_range("2024-01-01", periods=80, freq="D")
    close = [100.0] * 80
    return pd.DataFrame(
        {"open": close, "high": close, "low": close, "close": close, "volume": 1000},
        index=idx,
    )


def test_slots_per_leg_must_be_positive() -> None:
    with pytest.raises(ValueError):
        AllocatorConfig(
            market=_market(),
            policy=FixedAllocationPolicy(),
            machine=RegimeStateMachine(),
            risk_factory=PortfolioRiskManager,
            slots_per_leg=0,
        )
