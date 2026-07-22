"""Risk Manager 예외."""

from __future__ import annotations


class RiskError(Exception):
    """Risk Manager 기본 예외."""


class RiskRejectedError(RiskError):
    """위험 검사 실패로 주문 거부."""
