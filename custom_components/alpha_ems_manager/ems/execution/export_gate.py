"""Pure predicate: may the planner plan battery-to-grid export?

No Home Assistant import. Only a *persistent, structural* refusal of a Live
``net_export`` closes the gate; per-quarter checks (quarter open, SoC, reserve
headroom, remaining allowance, power bounds) stay execution-only. Unknown is
open: a signal that is not readable (``None``) never closes the gate, because
execution fails closed on its own and counting unknown as closed would suppress
real exports whenever a read is momentarily unavailable.
"""

from __future__ import annotations

from collections.abc import Sequence

#: Mirrors ``CONTROL_MODE_ACTIVE``; kept literal so this module stays import-free.
_MODE_ACTIVE = "active"


def battery_export_plannable(
    *,
    mode: str | None,
    execution_enabled: bool | None,
    missing_entities: Sequence[str] | None,
    failsafe_available: bool | None,
    conflicting_feature: bool | None,
) -> bool:
    """Return False only when an Active-mode export is positively known refused.

    Off and Shadow are advisory, so they stay open. In Active the gate closes on
    execution disabled, a missing entity, no failsafe, or a conflicting feature.
    """
    if mode != _MODE_ACTIVE:
        return True
    if execution_enabled is False:
        return False
    if missing_entities:
        return False
    if failsafe_available is False:
        return False
    return conflicting_feature is not True
