"""Who steers the battery: the planner choice, separate from the control mode.

Pure module: it imports nothing from Home Assistant. The control mode
(off/shadow/active) is the permission to send; steering picks the planner.
"""

from __future__ import annotations

from enum import StrEnum


class Steering(StrEnum):
    """The planner that decides what the battery does."""

    LEGACY_DP = "legacy_dp"
    EMS_LP = "ems_lp"
    ALPHAESS_OWN = "alphaess_own"


DEFAULT_STEERING = Steering.LEGACY_DP


def parse_steering(raw: object) -> Steering:
    """Return the steering for ``raw``; anything unknown is ``legacy_dp``."""
    if isinstance(raw, Steering):
        return raw
    if isinstance(raw, str):
        try:
            return Steering(raw)
        except ValueError:
            pass
    return DEFAULT_STEERING
