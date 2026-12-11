"""Repair issue for a degraded weather source chain (notification only)."""

from __future__ import annotations

from typing import Any

from homeassistant.helpers import issue_registry as ir

from ..const import DOMAIN

#: First fallback-chain step that counts as degraded (stored forecast).
DEGRADED_STEP = 3
#: Consecutive good planning rounds before the issue is deleted.
CLEAR_ROUNDS = 3
ISSUE_ID = "weather_degraded"


class WeatherNotice:
    """Pure bookkeeping: raised once, cleared after ``CLEAR_ROUNDS`` good rounds."""

    def __init__(self) -> None:
        self.raised = False
        self._good_rounds = 0

    def update(self, step: int) -> tuple[bool, bool]:
        """Return ``(create, delete)`` for one planning round with a real status."""
        if step >= DEGRADED_STEP:
            self._good_rounds = 0
            if not self.raised:
                self.raised = True
                return True, False
            return False, False
        if self.raised:
            self._good_rounds += 1
            if self._good_rounds >= CLEAR_ROUNDS:
                self.raised = False
                self._good_rounds = 0
                return False, True
        return False, False


def sync_weather_issue(coord: Any) -> None:
    """Raise or delete the ``weather_degraded`` issue; a no-op without a status."""
    status = getattr(getattr(coord, "weather", None), "status", None)
    if status is None:
        return
    create, delete = coord.ems_weather_notice.update(int(status.step))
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
