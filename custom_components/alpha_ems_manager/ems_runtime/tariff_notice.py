"""Removal of the retired tariff repair issues (D-0314: no repair issues).

The EMS no longer raises ``tariffs_unconfirmed``, ``tariffs_unconfirmed_supplier``
or ``tariffs_unconfirmed_notice``. The tariff state stays visible through the
``tariff_gate`` and ``tariff_status_check`` diagnostics and the dashboard card.
Installs that still hold one of the issues from an older version lose it at setup.
"""

from __future__ import annotations

from typing import Any

from homeassistant.helpers import issue_registry as ir

from ..const import DOMAIN

#: Ids of the repair issues this module used to create.
RETIRED_ISSUE_IDS = (
    "tariffs_unconfirmed",
    "tariffs_unconfirmed_supplier",
    "tariffs_unconfirmed_notice",
    # Fixable registry issue of ``registry_notice``; its fix flow is gone too.
    "supplier_profile_unconfirmed",
)


def remove_retired_tariff_issues(hass: Any) -> None:
    """Delete leftovers of the retired tariff repair issues (a no-op when absent)."""
    for issue_id in RETIRED_ISSUE_IDS:
        ir.async_delete_issue(hass, DOMAIN, issue_id)
