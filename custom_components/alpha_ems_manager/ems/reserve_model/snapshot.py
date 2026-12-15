"""Per-step reserve snapshot following the single reserve rule.

* Emergency reserve OFF: the active floor is the manual minimum SoC.
* Emergency reserve ON (raised or not): the active floor is the active
  automatic level target (normal 30, winter 40, elevated 60, storm 80,
  announced 100 percent), capped at 100.
* The protection floor is always the lower bound: at least the fixed
  ``CONTROL_CUTOFF_MIN_PERCENT``, raised by ``protection_floor_percent`` (with
  the reserve ON: the manual minimum and the read-back inverter cutoff).
* A confirmed grid outage releases the reserved capacity down to the
  protection floor only; when the grid is back the level floor applies again.

Layers: ``physical`` is the protection floor, ``economic`` is the manual
minimum or the level target (reason ``manual_min`` / ``emergency_level``),
``outage`` is the release (reason ``outage_release``).

Unknown inputs give ``None`` with a reason, never 0.

Name clash: ``ems.reserve_model.snapshot.build_reserve_snapshot`` (this one)
and ``reserve.build_reserve_snapshot`` are different functions. The
coordinator imports the ``reserve.py`` one; this model is not wired into it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from ...const import CONTROL_CUTOFF_MAX_PERCENT, CONTROL_CUTOFF_MIN_PERCENT
from ..emergency_reserve.duration import backup_hours
from .rounding import rounded_cutoff_percent


class EmergencyState(StrEnum):
    """The three emergency-reserve states every floor must be tested over."""

    OFF = "off"
    ON_NOT_RAISED = "on_not_raised"
    ON_RAISED = "on_raised"


@dataclass(frozen=True, slots=True)
class PhysicalLayer:
    floor_percent: float | None
    source: str
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class EconomicLayer:
    floor_percent: float | None
    source: str
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class OutageLayer:
    active: bool
    floor_percent: float | None
    source: str
    reason: str | None = None
    #: Energy above the physical floor the critical load can draw, in kWh
    #: (discharge efficiency applied). ``None`` when an input is unknown.
    available_kwh: float | None = None
    #: Hours that energy carries the critical load (capped by the backup
    #: limit). ``None`` when an input is unknown, never 0.
    hours: float | None = None


@dataclass(frozen=True, slots=True)
class ReserveSnapshot:
    step_start: datetime | None
    physical: PhysicalLayer
    economic: EconomicLayer
    outage: OutageLayer
    active_floor_percent: float | None
    rounded_write_floor_percent: int | None
    usable_ac_kwh: float | None
    reason: str | None = None


def _known(value: float | None) -> bool:
    return value is not None and math.isfinite(value)


def _outage_energy(
    *,
    soc_percent: float | None,
    capacity_kwh: float | None,
    discharge_efficiency: float | None,
    physical_floor_percent: float,
    critical_load_kw: float | None,
    backup_max_kw: float | None,
) -> tuple[float | None, float | None, str | None]:
    """Energy and hours in an outage: SoC above the physical floor only.

    The economic reserve is released in an outage, so it never reduces this.
    Without a critical load (or any other input) nothing is shown.
    """
    if not _known(critical_load_kw) or critical_load_kw <= 0:  # type: ignore[operator]
        return None, None, "critical load unknown"
    if not (
        _known(soc_percent)
        and _known(capacity_kwh)
        and _known(discharge_efficiency)
        and capacity_kwh >= 0  # type: ignore[operator]
        and discharge_efficiency > 0  # type: ignore[operator]
    ):
        return None, None, "outage energy inputs unknown"
    floor_frac = physical_floor_percent / 100.0
    soc_frac = float(soc_percent) / 100.0  # type: ignore[arg-type]
    available = (
        max(0.0, soc_frac - floor_frac)
        * float(capacity_kwh)  # type: ignore[arg-type]
        * float(discharge_efficiency)  # type: ignore[arg-type]
    )
    hours = backup_hours(
        soc_frac=soc_frac,
        capacity_kwh=float(capacity_kwh),  # type: ignore[arg-type]
        physical_floor_frac=floor_frac,
        backup_load_kw=float(critical_load_kw),  # type: ignore[arg-type]
        discharge_efficiency=float(discharge_efficiency),  # type: ignore[arg-type]
        backup_max_kw=backup_max_kw,
    )
    return round(available, 3), hours, None


def build_reserve_snapshot(
    *,
    manual_min_percent: float | None,
    emergency_state: EmergencyState = EmergencyState.OFF,
    level_target_percent: float | None = None,
    outage_confirmed: bool = False,
    soc_percent: float | None = None,
    capacity_kwh: float | None = None,
    discharge_efficiency: float | None = None,
    critical_load_kw: float | None = None,
    backup_max_kw: float | None = None,
    step_start: datetime | None = None,
    protection_floor_percent: float | None = None,
) -> ReserveSnapshot:
    """Build the snapshot for one step.

    ``manual_min_percent`` is the user's minimum SoC and only counts when the
    emergency reserve is OFF. ``level_target_percent`` is the active automatic
    level target in percent and counts for both ON states. Both are raised to
    the protection floor; the target is capped at 100.

    ``protection_floor_percent`` lifts the protection floor above the fixed
    ``CONTROL_CUTOFF_MIN_PERCENT`` (the configured minimum and the read-back
    inverter cutoff); it never lowers it.
    """
    protection = float(CONTROL_CUTOFF_MIN_PERCENT)
    if _known(protection_floor_percent):
        protection = max(
            protection,
            min(float(CONTROL_CUTOFF_MAX_PERCENT), float(protection_floor_percent)),  # type: ignore[arg-type]
        )
    physical_layer = PhysicalLayer(protection, "protection_floor")

    reason: str | None = None
    if emergency_state is EmergencyState.OFF:
        source, value, missing = (
            "manual_min",
            manual_min_percent,
            "manual minimum unknown",
        )
    else:
        source, value, missing = (
            "emergency_level",
            level_target_percent,
            "emergency level target unknown",
        )
    if _known(value):
        floor = max(protection, min(float(CONTROL_CUTOFF_MAX_PERCENT), float(value)))  # type: ignore[arg-type]
        economic_layer = EconomicLayer(floor, source, source)
    else:
        floor = None
        reason = missing
        economic_layer = EconomicLayer(None, "unknown", missing)

    available_kwh, hours, outage_reason = _outage_energy(
        soc_percent=soc_percent,
        capacity_kwh=capacity_kwh,
        discharge_efficiency=discharge_efficiency,
        physical_floor_percent=protection,
        critical_load_kw=critical_load_kw,
        backup_max_kw=backup_max_kw,
    )
    if outage_confirmed:
        outage_layer = OutageLayer(
            True,
            protection,
            "protection_floor",
            "outage_release",
            available_kwh,
            hours,
        )
        active: float | None = protection
    else:
        outage_layer = OutageLayer(
            False, None, "none", outage_reason, available_kwh, hours
        )
        active = floor

    write_floor = None if active is None else rounded_cutoff_percent(active)

    usable: float | None = None
    if (
        write_floor is not None
        and _known(soc_percent)
        and _known(capacity_kwh)
        and _known(discharge_efficiency)
        and capacity_kwh >= 0  # type: ignore[operator]
        and discharge_efficiency > 0  # type: ignore[operator]
    ):
        above = max(0.0, float(soc_percent) - write_floor)  # type: ignore[arg-type]
        usable = above / 100.0 * float(capacity_kwh) * float(discharge_efficiency)  # type: ignore[arg-type]
    elif reason is None:
        reason = "usable energy inputs unknown"

    return ReserveSnapshot(
        step_start=step_start,
        physical=physical_layer,
        economic=economic_layer,
        outage=outage_layer,
        active_floor_percent=active,
        rounded_write_floor_percent=write_floor,
        usable_ac_kwh=usable,
        reason=reason,
    )
