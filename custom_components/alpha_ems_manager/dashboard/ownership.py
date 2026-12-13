"""Pure ownership decision for the managed dashboard (no Home Assistant imports).

The integration may only replace a dashboard it still owns. Ownership is proven
by hash: the hash of the config it last wrote is stored, and the live config
must still hash to exactly that value. Anything else means the user edited it
(or created a dashboard at that path themselves) and it is left alone.
"""

from __future__ import annotations

from enum import StrEnum


class DashboardAction(StrEnum):
    """What the sync should do with the dashboard."""

    INSTALL = "install"
    UPDATE = "update"
    UNCHANGED = "unchanged"
    OWNER_MODIFIED = "owner_modified"


def decide_dashboard_action(
    *,
    stored_hash: str | None,
    stored_version: str | None,
    live_hash: str | None,
    current_version: str,
) -> DashboardAction:
    """Return the action for the stored record, the live config and the version.

    ``live_hash`` is ``None`` when the dashboard has no config yet (absent or
    empty). A live config with no stored hash is never ours to replace.
    """
    if live_hash is None:
        return DashboardAction.INSTALL
    if stored_hash is None or live_hash != stored_hash:
        return DashboardAction.OWNER_MODIFIED
    if stored_version != current_version:
        return DashboardAction.UPDATE
    return DashboardAction.UNCHANGED
