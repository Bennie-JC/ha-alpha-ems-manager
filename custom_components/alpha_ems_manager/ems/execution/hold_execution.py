"""Read-only view of whether an admitted hold is moving the battery.

Pure: no Home Assistant import, no I/O, no clock. Diagnostics only (the stable
``execution.hold_execution`` block an external monitor reads); nothing here
plans, executes or writes.

A hold the EMS deliberately does not execute (``hold_not_executable`` or
``hold_not_executed_no_benefit`` or ``hold_not_executed_write_budget``)
leaves the inverter in self-consumption, so the battery covering the house
load is expected and not a deviation.
"""

from __future__ import annotations

import math
from typing import Any, Final

from ...const import (
    HOLD_NOT_EXECUTABLE,
    HOLD_NOT_EXECUTED_NO_BENEFIT,
    HOLD_NOT_EXECUTED_WRITE_BUDGET,
)
from .decision import QuarterDecision, is_hold_decision, readback_holds_soc

#: Tolerance (W) on discharge above the house load and on grid charging; the
#: monitor's 0.3 kW.
HOLD_LOAD_TOLERANCE_W: Final = 300.0
#: Hold reasons that mean "admitted, deliberately not executed".
DELIBERATE_SKIP_REASONS: Final = frozenset(
    {
        HOLD_NOT_EXECUTABLE,
        HOLD_NOT_EXECUTED_NO_BENEFIT,
        HOLD_NOT_EXECUTED_WRITE_BUDGET,
    }
)


def _watts(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None


def hold_execution_view(
    decision: QuarterDecision | None,
    battery_discharge_w: Any,
    battery_charge_w: Any,
    house_load_w: Any,
    grid_import_w: Any,
    reserve_readback_pct: Any = None,
    soc_pct: Any = None,
) -> dict[str, Any]:
    """Return the five stable ``hold_execution`` fields.

    ``hold_deviation`` needs known flows: unknown flows never raise it.
    ``reserve_not_binding`` is true for an admitted ``hold_not_executable``
    hold whose reserve read-back is below ``floor(SoC)`` (the reserve does not
    hold the battery); unknown read-back or SoC never raise it.
    """
    admitted = is_hold_decision(decision)
    reason = getattr(decision, "hold_reason", None) if admitted else None
    skipped = admitted and reason in DELIBERATE_SKIP_REASONS
    discharge = _watts(battery_discharge_w)
    charge = _watts(battery_charge_w)
    load = _watts(house_load_w)
    imported = _watts(grid_import_w)
    known = None not in (discharge, charge, load, imported)
    covers_only = False
    if known:
        grid_charge = min(charge, imported)  # type: ignore[type-var]
        covers_only = (
            discharge <= load + HOLD_LOAD_TOLERANCE_W  # type: ignore[operator]
            and grid_charge <= HOLD_LOAD_TOLERANCE_W
        )
    readback = _watts(reserve_readback_pct)
    soc = _watts(soc_pct)
    not_binding = bool(
        admitted
        and reason == HOLD_NOT_EXECUTABLE
        and readback is not None
        and soc is not None
        and not readback_holds_soc(readback, soc)
    )
    return {
        "hold_deliberately_not_executed": skipped,
        "hold_skip_reason": reason if isinstance(reason, str) else None,
        "battery_covers_load_only": covers_only,
        "hold_deviation": bool(admitted and known and not covers_only),
        "reserve_not_binding": not_binding,
    }
