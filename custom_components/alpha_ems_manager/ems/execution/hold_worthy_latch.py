"""Hysteresis on the financial hold last-slot ``worthy`` test (#5371).

Pure: no Home Assistant import. A hold window becomes worthy on the benefit
branch at ``enter`` and stays worthy for the same window while the benefit is
at least ``exit``. The latch is set only from the benefit branch, never from
``protects``.
"""

from __future__ import annotations

from typing import Any


def worthy_with_hysteresis(
    protects: bool,
    plan_benefit: Any,
    window_ok: bool,
    latched_window_end: Any,
    window_end: Any,
    enter: float,
    exit: float,
) -> tuple[bool, Any]:
    """Return ``(worthy, new_latch)`` for one evaluation."""
    benefit_ok = isinstance(plan_benefit, float)
    entered = bool(benefit_ok and plan_benefit >= enter and window_ok)
    if entered:
        return True, window_end
    held = bool(
        benefit_ok
        and window_end is not None
        and latched_window_end is not None
        and latched_window_end == window_end
        and plan_benefit >= exit
        and window_ok
    )
    return bool(protects) or held, (window_end if held else None)
