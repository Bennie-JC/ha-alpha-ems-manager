"""EV charging versus outage management: one pure rule.

Outage management has priority over EV charging. EV charging is allowed only
while the outage state is ``normal``. In every other state (``suspected``,
``partial``, ``confirmed``, ``recovering``, ``flickering``) a charge start is
blocked, an active charge is stopped (the EV intent is off) and the LP plan
sees an EV load of zero. When the state returns to ``normal``, EV planning and
writes resume by themselves on the next LP solve.

The state is the previous refresh's published ``data["outage"]["state"]``, so
it lags one cycle; the outage confirm window and the write gates absorb that.
``None`` means outage detection is not configured: nothing changes then.
An unknown value is treated as not allowed (fail-safe).

The state is compared by its string value, so this module imports nothing.
"""

from __future__ import annotations

OUTAGE_STATE_NORMAL = "normal"

#: Reason shown in the EV shadow while the outage rule blocks the EV.
REASON_OUTAGE = "outage"


def ev_allowed_by_outage(outage_state: str | None) -> bool:
    """True when EV charging may run in this outage state."""
    if outage_state is None:
        return True
    return str(outage_state) == OUTAGE_STATE_NORMAL
