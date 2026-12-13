"""Repair issue for all price sources being down (notification only)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util

from ..const import DOMAIN
from ..ems_price_service import BURST_END_LOCAL

ISSUE_ID = "all_prices_unavailable"


class PriceNotice:
    """Pure bookkeeping: raised once, cleared as soon as prices cover again."""

    def __init__(self) -> None:
        self.raised = False

    def update(
        self, *, all_down: bool, covered: bool, burst_over: bool
    ) -> tuple[bool, bool]:
        """Return ``(create, delete)`` for one refresh with a real status.

        Raised only when every source failed, nothing stored covers today and
        the retry burst of the day is over, so one failed refresh never flaps.
        """
        if covered:
            if self.raised:
                self.raised = False
                return False, True
            return False, False
        if all_down and burst_over and not self.raised:
            self.raised = True
            return True, False
        return False, False


def sync_price_issue(coord: Any, now: datetime) -> None:
    """Raise or delete ``all_prices_unavailable``; a no-op without a status."""
    service = getattr(coord, "price_service", None)
    store = getattr(coord, "price_store", None)
    status = getattr(service, "last_status", None)
    if status is None or store is None:
        return
    local = now.astimezone(dt_util.get_default_time_zone())
    today = store.get_day(local.date())
    create, delete = coord.ems_price_notice.update(
        all_down=bool(status.all_sources_down),
        covered=today is not None and today.complete,
        burst_over=local.time() >= BURST_END_LOCAL,
    )
    if create:
        ir.async_create_issue(
            coord.hass,
            DOMAIN,
            ISSUE_ID,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_ID,
        )
    if delete:
        ir.async_delete_issue(coord.hass, DOMAIN, ISSUE_ID)
