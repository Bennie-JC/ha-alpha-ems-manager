"""One repair issue while the battery is owned manually or externally.

Notification only: it creates and deletes Home Assistant repair issues and writes
nothing to the device. The issue registry is not a write site of
``tests/test_ems_write_sites.py``, so the safety checklist does not change.
"""

from __future__ import annotations

from typing import Any

from homeassistant.helpers import issue_registry as ir

from ..const import BATTERY_OWNER_EXTERNAL, BATTERY_OWNER_MANUAL, DOMAIN

_OWNER_STATES = (BATTERY_OWNER_MANUAL, BATTERY_OWNER_EXTERNAL)
_LAST_KEY = f"{DOMAIN}_owner_issue_state"


def _issue_id(state: str) -> str:
    return f"battery_owner_{state}"


def sync_owner_issue(
    hass: Any, entry_id: str, owner_state: str, source: str | None
) -> None:
    """Make the repair issues match ``owner_state``.

    ``manual`` and ``external`` each own one issue id; any other state deletes both.
    Repeated calls with an unchanged state do nothing.
    """
    last: dict[str, str | None] = hass.data.setdefault(_LAST_KEY, {})
    wanted = owner_state if owner_state in _OWNER_STATES else None
    if last.get(entry_id) == wanted:
        return
    for state in _OWNER_STATES:
        if state != wanted:
            ir.async_delete_issue(hass, DOMAIN, _issue_id(state))
    if wanted is not None:
        ir.async_create_issue(
            hass,
            DOMAIN,
            _issue_id(wanted),
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="battery_owner",
            translation_placeholders={"state": wanted, "source": source or "-"},
        )
    last[entry_id] = wanted


def clear_owner_issues(hass: Any, entry_id: str) -> None:
    """Delete both issues and forget the last synced state (entry unload)."""
    hass.data.get(_LAST_KEY, {}).pop(entry_id, None)
    for state in _OWNER_STATES:
        ir.async_delete_issue(hass, DOMAIN, _issue_id(state))


OUTAGE_FAILSAFE_ISSUE_ID = "outage_failsafe"


def raise_outage_failsafe_issue(hass: Any, reason: str) -> None:
    """Raise the one repair issue for a latched outage failsafe."""
    ir.async_create_issue(
        hass,
        DOMAIN,
        OUTAGE_FAILSAFE_ISSUE_ID,
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key="outage_failsafe",
        translation_placeholders={"reason": reason},
    )


def clear_outage_failsafe_issue(hass: Any) -> None:
    """Delete the outage failsafe repair issue."""
    ir.async_delete_issue(hass, DOMAIN, OUTAGE_FAILSAFE_ISSUE_ID)
