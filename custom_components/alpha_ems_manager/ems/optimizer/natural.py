"""What the inverter does by itself in a quarter without a battery command.

Pure model (no I/O, no clock, no Home Assistant import). In a quarter without
a battery command the inverter self-consumes. A plain LP hold counts as such a
quarter only when the executor cannot write the explicit hold (mode 2, power
0); with ``hold_executable`` the runner keeps it at 0 kW instead. In a natural
quarter the inverter self-consumes: a deficit (load > PV) is served from the
battery down
to the floor, a surplus (PV > load) charges the battery up to the ceiling and
the remainder is exported.

``floor_kwh`` is the EMS floor the LP and the writer use
(``capacity_kwh * min_soc_frac``), never ``effective_min_soc_percent``. The
inverter's own discharge cutoff is not modelled and never written; the EMS
floor sits at or above it.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from ..assets.battery import Segment


@dataclass(frozen=True)
class NaturalQuarter:
    """Battery AC flow, grid flow and end SoC of one natural quarter (kWh)."""

    discharge_ac_kwh: float
    charge_ac_kwh: float
    import_kwh: float
    export_kwh: float
    end_soc_kwh: float


def natural_quarter(
    *,
    load_kwh: float,
    pv_kwh: float,
    soc_kwh: float,
    floor_kwh: float,
    ceiling_kwh: float,
    standby_kw: float,
    step_h: float,
    charge_segments: Sequence[Segment],
    discharge_segments: Sequence[Segment],
) -> NaturalQuarter:
    """Return the inverter's own behaviour for one quarter without a command.

    Same energy balance as the LP: ``end = soc - standby*dt + eta_c*charge -
    discharge/eta_d``. Segments are filled from the first (most efficient) up,
    like the LP's cost order. Standby loss alone never takes the SoC below the
    floor. Below the floor nothing is discharged; above the ceiling nothing is
    charged (the surplus is exported).
    """
    load = max(0.0, load_kwh)
    pv = max(0.0, pv_kwh)
    base = max(0.0, soc_kwh - max(0.0, standby_kw) * step_h)
    if soc_kwh >= floor_kwh:
        # Standby loss alone never takes the SoC below the floor.
        base = max(base, floor_kwh)
    discharge = charge = 0.0
    soc = base
    if load > pv:
        left = load - pv
        for seg in discharge_segments:
            avail_dc = soc - floor_kwh
            if left <= 0.0 or avail_dc <= 0.0:
                break
            take = min(seg.max_ac_kwh, left, avail_dc * seg.eta_discharge)
            discharge += take
            left -= take
            soc -= take / seg.eta_discharge
    elif pv > load:
        left = pv - load
        for seg in charge_segments:
            room_dc = ceiling_kwh - soc
            if left <= 0.0 or room_dc <= 0.0:
                break
            take = min(seg.max_ac_kwh, left, room_dc / seg.eta_charge)
            charge += take
            left -= take
            soc += take * seg.eta_charge
    return NaturalQuarter(
        discharge_ac_kwh=discharge,
        charge_ac_kwh=charge,
        import_kwh=max(0.0, load - pv - discharge),
        export_kwh=max(0.0, pv - load - charge),
        end_soc_kwh=soc,
    )
