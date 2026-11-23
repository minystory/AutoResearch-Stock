"""Typed position-sizing seam over the vendored MIT position sizer.

Public entry point: :func:`size_position`. Pure function: no I/O, no globals.
The underlying engine is vendored unchanged from
``tradermonty/claude-trading-skills`` (see ``_vendor/NOTICE.md``).
"""

# ruff: noqa: PLR0913

from __future__ import annotations

from dataclasses import dataclass

from src.portfolio._vendor import position_sizer as _engine


@dataclass(frozen=True, slots=True)
class SizingResult:
    """Outcome of one long-entry sizing decision."""

    method: str
    shares: int | float
    position_value: float
    risk_dollars: float | None
    risk_pct: float | None
    risk_budget: float | None
    stop_price: float | None
    binding_constraint: str | None
    constraints: tuple[dict[str, object], ...]


def size_position(
    *,
    account_size: float,
    entry_price: float | None = None,
    stop_price: float | None = None,
    risk_pct: float | None = None,
    atr: float | None = None,
    atr_multiplier: float = 2.0,
    win_rate: float | None = None,
    avg_win: float | None = None,
    avg_loss: float | None = None,
    max_position_pct: float | None = None,
    max_sector_pct: float | None = None,
    current_sector_exposure: float = 0.0,
    fractional_shares: bool = False,
    share_precision: int = 4,
) -> SizingResult:
    """Size a long position with fixed-fractional, ATR, or half-Kelly risk.

    Args:
        account_size: Total account equity in quote currency (KRW).
        entry_price: Planned entry price. Required unless Kelly budget mode.
        stop_price: Technical stop below entry. Required when ``atr`` is absent.
        risk_pct: Percent of account risked per trade (e.g. ``1.0``).
        atr: Average true range; derives ``entry - atr_multiplier * atr`` stop.
        atr_multiplier: ATR stop multiple (default 2.0).
        win_rate: Historical hit rate; enables half-Kelly sizing.
        avg_win: Average winner size; required with ``win_rate``.
        avg_loss: Average loser size; required with ``win_rate``.
        max_position_pct: Maximum single-position weight in percent.
        max_sector_pct: Maximum sector weight in percent.
        current_sector_exposure: Existing sector weight in percent.
        fractional_shares: Floor to ``share_precision`` instead of whole shares.
        share_precision: Decimal places for fractional shares (0-8).

    Returns:
        :class:`SizingResult` with the recommended share count and risk totals.

    Raises:
        ValueError: On invalid or missing risk inputs.
    """
    _validate_inputs(
        entry_price=entry_price,
        stop_price=stop_price,
        risk_pct=risk_pct,
        atr=atr,
        win_rate=win_rate,
        avg_win=avg_win,
        avg_loss=avg_loss,
    )

    params = _engine.SizingParameters(
        account_size=account_size,
        entry_price=entry_price,
        stop_price=stop_price,
        risk_pct=risk_pct,
        atr=atr,
        atr_multiplier=atr_multiplier,
        win_rate=win_rate,
        avg_win=avg_win,
        avg_loss=avg_loss,
        max_position_pct=max_position_pct,
        max_sector_pct=max_sector_pct,
        sector=None,
        current_sector_exposure=current_sector_exposure,
        fractional_shares=fractional_shares,
        share_precision=share_precision,
    )
    raw = _engine.calculate_position(params)

    calculations = raw.get("calculations", {})
    if calculations.get("kelly") is not None:
        method = "kelly"
    elif calculations.get("atr_based") is not None:
        method = "atr_based"
    elif calculations.get("fixed_fractional") is not None:
        method = "fixed_fractional"
    else:
        method = "kelly_budget"

    constraints = tuple(dict(item) for item in raw.get("constraints_applied", []))

    return SizingResult(
        method=method,
        shares=raw.get("final_recommended_shares", 0),
        position_value=float(raw.get("final_position_value", 0.0)),
        risk_dollars=_optional_float(raw.get("final_risk_dollars")),
        risk_pct=_optional_float(raw.get("final_risk_pct")),
        risk_budget=_optional_float(raw.get("recommended_risk_budget")),
        stop_price=_optional_float(raw.get("parameters", {}).get("stop_price")),
        binding_constraint=raw.get("binding_constraint"),
        constraints=constraints,
    )


def _validate_inputs(
    *,
    entry_price: float | None,
    stop_price: float | None,
    risk_pct: float | None,
    atr: float | None,
    win_rate: float | None,
    avg_win: float | None,
    avg_loss: float | None,
) -> None:
    if win_rate is not None:
        if avg_win is None or avg_loss is None:
            raise ValueError("avg_win and avg_loss are required with win_rate")
        if entry_price is None:
            return  # Kelly budget mode: no share count without a price.
    if entry_price is None:
        raise ValueError("entry_price is required outside Kelly budget mode")
    if atr is None and stop_price is None:
        raise ValueError("stop_price or atr is required to size a position")
    if atr is not None and risk_pct is None:
        raise ValueError("risk_pct is required when sizing from atr")
    if atr is None and risk_pct is None and win_rate is None:
        raise ValueError("risk_pct is required when sizing from stop_price")


def _optional_float(value: object) -> float | None:
    if value is None:
        return None
    return float(value)  # type: ignore[arg-type]
