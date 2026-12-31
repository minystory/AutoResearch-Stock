"""AutoResearchStock — Kill Switch (Phase 2).

`src/core/settings.py`를 수정하지 않고 환경변수(`KILL_SWITCH`)와
파일 플래그(`.halt_trading`)로 즉시 신규 매수 차단 및 미체결 주문 취소를 수행한다.
"""

from __future__ import annotations

import logging
import os
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import httpx

from src.broker.base import BrokerAdapter, OrderStatusKind
from src.broker.kis.client import KISApiError

logger = logging.getLogger("autoresearchstock.executor.kill_switch")

Notifier = Callable[[str], bool]

_TRUTHY_VALUES = frozenset({"1", "true", "yes", "on"})


@dataclass
class KillSwitchResult:
    """Kill Switch 점검 및 강제 취소 실행 결과."""

    active: bool
    reason: str = ""
    canceled_order_ids: list[str] = field(default_factory=list)
    failed_order_ids: list[str] = field(default_factory=list)


class KillSwitch:
    """환경변수(`KILL_SWITCH`) + 파일 플래그(`.halt_trading`) 기반 긴급 정지 장치."""

    def __init__(
        self,
        flag_path: Path | None = None,
        *,
        env_var: str = "KILL_SWITCH",
        notifier: Notifier | None = None,
        extra_flag_paths: tuple[Path, ...] = (),
    ) -> None:
        self._flag_path = flag_path if flag_path is not None else Path(".halt_trading")
        self._extra_flag_paths = extra_flag_paths
        self._env_var = env_var
        self._notifier = notifier

    @property
    def flag_path(self) -> Path:
        return self._flag_path

    def is_active(self) -> tuple[bool, str]:
        """Kill Switch 활성화 여부와 사유를 반환한다."""
        raw_env = os.getenv(self._env_var, "").strip().lower()
        if raw_env in _TRUTHY_VALUES:
            return True, f"env:{self._env_var}={raw_env}"
        for path in (self._flag_path, *self._extra_flag_paths):
            if path.exists():
                try:
                    content = path.read_text(encoding="utf-8").strip()
                except OSError:
                    return True, f"file:{path.name}"
                detail = f"file:{path.name}"
                return True, f"{detail} ({content})" if content else detail
        return False, ""

    def trigger(self, reason: str) -> None:
        """플래그 파일을 원자적으로 생성해 긴급 정지를 발동한다."""
        self._flag_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._flag_path.with_name(
            f".{self._flag_path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
        )
        timestamp = datetime.now(UTC).isoformat()
        tmp.write_text(f"{timestamp} | {reason}\n", encoding="utf-8")
        tmp.replace(self._flag_path)
        logger.critical("KILL SWITCH TRIGGERED: %s", reason)
        self._notify(f"[KILL_SWITCH] 긴급 정지 발동: {reason}")

    def reset(self, *, approved: bool = False) -> bool:
        """운영자 승인 시 플래그 파일을 삭제한다 (환경변수 활성 시 False 반환)."""
        if not approved:
            logger.warning("KillSwitch reset rejected: approved=True required")
            return False
        if self._flag_path.exists():
            self._flag_path.unlink()
        raw_env = os.getenv(self._env_var, "").strip().lower()
        if raw_env in _TRUTHY_VALUES:
            logger.warning("KillSwitch flag removed, but %s is still set", self._env_var)
            return False
        logger.info("KillSwitch reset by operator approval")
        return True

    def _notify(self, message: str) -> None:
        if self._notifier is None:
            return
        try:
            self._notifier(message)
        except Exception:
            logger.exception("KillSwitch notifier callback failed")

    async def enforce(self, broker: BrokerAdapter) -> KillSwitchResult:
        """활성화 시 모든 미체결/부분체결 주문 취소를 시도하고 결과를 반환한다."""
        active, reason = self.is_active()
        if not active:
            return KillSwitchResult(active=False)

        canceled: list[str] = []
        failed: list[str] = []
        cancellable = {OrderStatusKind.PENDING, OrderStatusKind.PARTIAL}

        try:
            orders = await broker.get_today_orders()
        except (KISApiError, httpx.HTTPError, OSError):
            logger.exception("KillSwitch failed to fetch today's orders")
            self._notify(f"[KILL_SWITCH] 활성({reason}) — 미체결 주문 조회 실패")
            return KillSwitchResult(active=True, reason=reason)

        for order in orders:
            if order.status not in cancellable:
                continue
            try:
                ok = await broker.cancel_order(order.order_id)
            except (KISApiError, httpx.HTTPError, OSError):
                logger.exception("KillSwitch cancel failed for order %s", order.order_id)
                ok = False
            if ok:
                canceled.append(order.order_id)
            else:
                failed.append(order.order_id)

        msg = (
            f"[KILL_SWITCH] 활성({reason}) — 취소 {len(canceled)}건, "
            f"실패 {len(failed)}건"
        )
        logger.warning(msg)
        self._notify(msg)
        return KillSwitchResult(
            active=True,
            reason=reason,
            canceled_order_ids=canceled,
            failed_order_ids=failed,
        )
