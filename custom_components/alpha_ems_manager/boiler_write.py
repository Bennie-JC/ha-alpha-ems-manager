"""Pure write gate for the boiler setpoint.

Decides whether a boiler setpoint may be written. No Home Assistant imports, no
service call and no state: the caller passes the options and the ownership
decision, and (in a later release) performs the write itself.

Units: setpoint in degrees Celsius.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from . import const
from .const import (
    BOILER_SETPOINT_MAX_C,
    BOILER_SETPOINT_MIN_C,
    CONF_BOILER_CONTROL_ENABLED,
    CONF_BOILER_DEVICE,
    CONTROL_MODE_ACTIVE,
)
from .ems.execution.ownership import Decision

SKIPPED = "skipped"
INVALID = "invalid"
YIELD = "yield"
WRITE = "write"


@dataclass(frozen=True)
class BoilerWriteDecision:
    status: str
    reason: str | None = None


def boiler_write_decision(
    value_c: Any,
    options: Any,
    *,
    control_mode: str,
    ownership: Decision,
) -> BoilerWriteDecision:
    """Return SKIPPED, INVALID, YIELD or WRITE; the first matching rule wins."""
    if not const.BOILER_CONTROL_EXECUTION_AVAILABLE:
        return BoilerWriteDecision(SKIPPED, "gate_closed")
    if options.get(CONF_BOILER_CONTROL_ENABLED) is not True:
        return BoilerWriteDecision(SKIPPED, "gate_closed")
    if control_mode != CONTROL_MODE_ACTIVE:
        return BoilerWriteDecision(SKIPPED, "mode_not_active")
    device = options.get(CONF_BOILER_DEVICE)
    if not isinstance(device, str) or not device.strip():
        return BoilerWriteDecision(INVALID, "no_device")
    if (
        isinstance(value_c, bool)
        or not isinstance(value_c, int | float)
        or not math.isfinite(value_c)
        or not BOILER_SETPOINT_MIN_C <= value_c <= BOILER_SETPOINT_MAX_C
    ):
        return BoilerWriteDecision(INVALID, "bad_value")
    if ownership is Decision.YIELD:
        return BoilerWriteDecision(YIELD, "external_change")
    return BoilerWriteDecision(WRITE)
