"""Pure write-or-yield rule for a controlled household device.

Decides whether the EMS may write to a device (EV charger, boiler, airco) or must
yield because another writer changed the value. No Home Assistant imports and no
persistence: the caller stores ``OwnershipState`` and the last written value.

Units: values in the device's own unit, time as aware datetimes.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum

#: Synthetic default; real values come from the caller's configuration.
DEFAULT_YIELD_FOR = timedelta(hours=4)


class Decision(Enum):
    WRITE = "write"
    YIELD = "yield"


@dataclass(frozen=True, slots=True)
class OwnershipState:
    """Yield window; ``None`` means the EMS is the owner."""

    yield_until: datetime | None = None


def decide(
    state: OwnershipState,
    written: float | None,
    read: float | None,
    now: datetime,
    yield_for: timedelta = DEFAULT_YIELD_FOR,
    *,
    tolerance: float,
) -> tuple[Decision, OwnershipState]:
    """Return WRITE or YIELD and the new state.

    ``written`` is the last value the EMS wrote (``None`` if none yet) and ``read``
    the value now on the device. A read further than ``tolerance`` from ``written``
    is an external change: yield for ``yield_for``. An open window yields without
    reading again; once it has passed, the EMS takes the device back and writes.
    """
    if tolerance < 0:
        raise ValueError("tolerance must be >= 0")
    if state.yield_until is not None:
        if now < state.yield_until:
            return Decision.YIELD, state
        return Decision.WRITE, OwnershipState()
    if written is None or read is None or abs(read - written) <= tolerance:
        return Decision.WRITE, state
    return Decision.YIELD, OwnershipState(now + yield_for)
