"""Per-step reserve snapshot with a physical, an economic and an outage layer.

* physical: the hard floor the inverter and the LP never go below.
* economic: the soft, priced emergency reserve on top of it. It is the
  sized target (see ``ems.emergency_reserve.sizing.size_reserve``) and is
  only in force when the feature is on and the reserve is raised.
* outage: the floor that applies in a confirmed grid outage, which releases
  the reserve to the house and leaves the physical floor.

Unknown inputs give ``None`` with a reason, never 0.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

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
        has_backup=True,
        backup_max_kw=backup_max_kw,
    )
    return round(available, 3), hours, None


def build_reserve_snapshot(
    *,
    physical_floor_percent: float | None,
    emergency_state: EmergencyState = EmergencyState.OFF,
    economic_target_percent: float | None = None,
    outage_confirmed: bool = False,
    soc_percent: float | None = None,
    capacity_kwh: float | None = None,
    discharge_efficiency: float | None = None,
    critical_load_kw: float | None = None,
    backup_max_kw: float | None = None,
    step_start: datetime | None = None,
) -> ReserveSnapshot:
    """Build the snapshot for one step.

    ``economic_target_percent`` is the sized reserve for this step in percent
    (fraction of ``size_reserve`` times 100). It only counts when the state is
    ``ON_RAISED``; then the higher of it and the physical floor wins.
    """
    if not _known(physical_floor_percent):
        reason = "physical floor unknown"
        return ReserveSnapshot(
            step_start=step_start,
            physical=PhysicalLayer(None, "unknown", reason),
            economic=EconomicLayer(None, "unknown", reason),
            outage=OutageLayer(outage_confirmed, None, "unknown", reason),
            active_floor_percent=None,
            rounded_write_floor_percent=None,
            usable_ac_kwh=None,
            reason=reason,
        )
    physical = float(physical_floor_percent)  # type: ignore[arg-type]
    physical_layer = PhysicalLayer(physical, "configured_min_soc")

    reason: str | None = None
    if emergency_state is EmergencyState.ON_RAISED:
        if _known(economic_target_percent):
            economic = max(physical, float(economic_target_percent))  # type: ignore[arg-type]
            economic_layer = EconomicLayer(economic, "emergency_reserve")
        else:
            economic = physical
            reason = "economic target unknown"
            economic_layer = EconomicLayer(physical, "physical", reason)
    else:
        economic = physical
        economic_layer = EconomicLayer(physical, "physical", emergency_state.value)

    available_kwh, hours, outage_reason = _outage_energy(
        soc_percent=soc_percent,
        capacity_kwh=capacity_kwh,
        discharge_efficiency=discharge_efficiency,
        physical_floor_percent=physical,
        critical_load_kw=critical_load_kw,
        backup_max_kw=backup_max_kw,
    )
    outage_layer = OutageLayer(
        outage_confirmed,
        physical if outage_confirmed else None,
        "physical" if outage_confirmed else "none",
        outage_reason,
        available_kwh,
        hours,
    )

    active = economic
    # The device is only ever written from the physical floor in an outage,
    # otherwise from the active (economic) floor.
    write_source = physical if outage_confirmed else active
    write_floor = rounded_cutoff_percent(write_source)

    usable: float | None = None
    if (
        _known(soc_percent)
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
