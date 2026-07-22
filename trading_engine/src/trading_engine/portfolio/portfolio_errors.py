"""Portfolio Manager 예외.

02_PORTFOLIO_MANAGER.md §7.1, §9.1, §13 근거.
"""

from __future__ import annotations


class PortfolioError(Exception):
    """Portfolio 관리 기본 예외."""


class InsufficientCashError(PortfolioError):
    """현금 부족으로 거래 불가 (02_PORTFOLIO_MANAGER §13)."""


class InvalidPositionError(PortfolioError):
    """유효하지 않은 포지션 (수량 ≤ 0 등)."""


class ExcessiveSellError(PortfolioError):
    """보유 수량보다 많은 매도 요청 (02_PORTFOLIO_MANAGER §9.1)."""


class PositionNotFoundError(PortfolioError):
    """요청한 종목의 포지션이 존재하지 않음."""


class DuplicateFillError(PortfolioError):
    """동일 fill_id가 이미 처리됨 (중복 체결 차단)."""
