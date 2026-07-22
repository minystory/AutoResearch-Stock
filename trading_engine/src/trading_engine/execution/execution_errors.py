"""Execution 예외.

03_EXECUTION_SIMULATOR.md §16, §22 근거.
"""

from __future__ import annotations


class ExecutionError(Exception):
    """Execution Simulator 기본 예외."""


class OrderRejectedError(ExecutionError):
    """주문이 거부됨 (잘못된 수량, 데이터 누락 등)."""


class DuplicateOrderError(ExecutionError):
    """동일 order_id가 이미 처리됨 (03_EXECUTION_SIMULATOR §25)."""


class MissingMarketDataError(ExecutionError):
    """체결에 필요한 시장 데이터 없음 (03_EXECUTION_SIMULATOR §16)."""
