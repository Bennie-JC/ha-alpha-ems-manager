"""Repair notice for a failed reserve floor enforcement.

Notification only: it creates and deletes one Home Assistant repair issue and
writes nothing to the device. The issue registry is not a write site of
``tests/test_ems_write_sites.py``. The issue is not fixable; the user is never
asked to act in the inverter app. The text carries the block reason as a plain
word, never the raw code.
"""

from __future__ import annotations

from typing import Any

from homeassistant.helpers import issue_registry as ir

from ..const import DOMAIN, RESERVE_ENFORCEMENT_ISSUE_ID
from ..ems.emergency_reserve.enforcement_status import (
    ENFORCEMENT_FAILED,
    REASON_WORDS,
    ReserveEnforcementStatus,
)


def sync_reserve_enforcement_issue(hass: Any, status: ReserveEnforcementStatus) -> None:
    """Raise the issue while ``status`` is failed, delete it otherwise."""
    if status.state == ENFORCEMENT_FAILED:
        ir.async_create_issue(
            hass,
            DOMAIN,
            RESERVE_ENFORCEMENT_ISSUE_ID,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=RESERVE_ENFORCEMENT_ISSUE_ID,
            translation_placeholders={
                "reason": REASON_WORDS.get(
                    status.block_reason or "", "an unknown fault"
                )
            },
        )
    else:
        ir.async_delete_issue(hass, DOMAIN, RESERVE_ENFORCEMENT_ISSUE_ID)
