"""재진입 락아웃 상태 머신 (손절 직후 동일 방향 재진입 방지)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class ReentryLockout:
    """손절 시 armed, 해제 조건 충족 시 해제되는 단순 락."""

    armed: bool = False

    def on_stop(self) -> None:
        """손절 발생 시 호출."""
        self.armed = True

    def update(self, release: bool) -> bool:
        """해제 조건을 평가하고 현재 차단 여부를 돌려준다.

        Args:
            release: 호출자가 계산한 해제 조건 (예: 지표가 임계 회복).
                진입 허용이면 True이다.

        Returns:
            True이면 진입 차단, False이면 진입 허용.
        """
        if self.armed and release:
            self.armed = False
        return self.armed
