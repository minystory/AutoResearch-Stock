"""테스트 공통 설정."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from src.collector import KRX_GATE


@pytest.fixture(autouse=True)
def _disable_krx_gate() -> Iterator[None]:
    """테스트에서는 실제 KRX 호출 간격 대기를 끈다."""
    previous = KRX_GATE.enabled
    KRX_GATE.enabled = False
    yield
    KRX_GATE.enabled = previous
