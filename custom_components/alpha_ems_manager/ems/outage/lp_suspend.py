"""When the LP must stand aside during an outage.

Pure code: no Home Assistant imports. While automatic control is effectively
on and an outage is confirmed (or the grid is recovering), the outage executor
owns the battery, so the LP writes nothing.
"""

from __future__ import annotations


def lp_suspended(
    *, auto_control_on: bool, outage_confirmed: bool, recovering: bool
) -> bool:
    """Return True only for auto control on and (confirmed outage or recovery)."""
    return auto_control_on is True and (outage_confirmed is True or recovering is True)
