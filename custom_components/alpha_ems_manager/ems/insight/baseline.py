"""Plain self-consumption rebuilt from measured flows (no plan, no LP type).

The measured load and PV of every step are replayed through a battery that
charges from PV surplus only and discharges for the load deficit: no grid
charging, no export arbitrage. It uses the same ``BatterySpec`` (efficiency
bands, standby loss) as the optimizer and is valued by the one accountant,
``accounting.net_return``, with the same wear basis (DC energy discharged), so
the two strategies differ only in their flows. Import and export limits and
curtailment are not modelled. Pure: no Home Assistant.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import tzinfo

from ..assets.battery import BatterySpec
from .accounting import NetReturn, StepFlow, StepPrice, net_return
from .self_consumption_compare import _split


def simulate_self_consumption_flows(
    flows: Sequence[StepFlow], battery: BatterySpec, soc_start_kwh: float
) -> list[StepFlow]:
    """Flows of plain self-consumption over the measured load and PV of ``flows``."""
    lo = battery.capacity_kwh * battery.min_soc_frac
    hi = battery.capacity_kwh * battery.max_soc_frac
    soc = min(max(soc_start_kwh, lo), hi)
    out: list[StepFlow] = []
    for flow in flows:
        dt = flow.dt_h
        csegs = battery.charge_segments(dt)
        dsegs = battery.discharge_segments(dt)
        pv = max(flow.pv_kwh, 0.0)
        load = max(flow.load_kwh, 0.0)
        soc = max(lo, soc - battery.standby_kw * dt)
        charge_dc = discharge_dc = 0.0
        imp = exp = 0.0
        if pv > load:
            surplus = pv - load
            charged_ac = 0.0
            for seg, part in zip(csegs, _split(csegs, surplus, None), strict=False):
                part = min(part, max(hi - soc, 0.0) / seg.eta_charge)
                soc += part * seg.eta_charge
                charge_dc += part * seg.eta_charge
                charged_ac += part
            exp = surplus - charged_ac
        else:
            deficit = load - pv
            discharged_ac = 0.0
            for seg, part in zip(dsegs, _split(dsegs, deficit, None), strict=False):
                part = min(part, max(soc - lo, 0.0) * seg.eta_discharge)
                soc -= part / seg.eta_discharge
                discharge_dc += part / seg.eta_discharge
                discharged_ac += part
            imp = deficit - discharged_ac
        out.append(
            StepFlow(
                flow.start,
                dt,
                flow.load_kwh,
                flow.pv_kwh,
                imp,
                exp,
                charge_dc + discharge_dc,
                soc,
                discharge_dc_kwh=discharge_dc,
            )
        )
    return out


def self_consumption_net_return(
    flows: Sequence[StepFlow],
    prices: Sequence[StepPrice],
    battery: BatterySpec,
    soc_start_kwh: float,
    wear_eur_per_dc_kwh: float,
) -> NetReturn:
    """``NetReturn`` of plain self-consumption over the same flows and prices."""
    simulated = simulate_self_consumption_flows(flows, battery, soc_start_kwh)
    # The SoC revaluation is not part of the realised return, so it is valued at 0.
    return net_return(simulated, prices, wear_eur_per_dc_kwh, soc_start_kwh, 0.0)


def self_consumption_realised_by_day(
    flows: Sequence[StepFlow],
    prices: Sequence[StepPrice],
    battery: BatterySpec,
    soc_start_kwh: float,
    wear_eur_per_dc_kwh: float,
    tz: tzinfo,
) -> dict[str, float]:
    """Realised self-consumption return per local day (``YYYY-MM-DD``).

    Every day starts at the measured SoC at the end of the previous day (the
    one chain ``accounting.aggregate`` uses), so a day never inherits the
    simulated battery state of another day.
    """
    buckets: dict[str, tuple[list[StepFlow], list[StepPrice]]] = {}
    for flow, price in zip(flows, prices, strict=True):
        key = flow.start.astimezone(tz).strftime("%Y-%m-%d")
        fl, pr = buckets.setdefault(key, ([], []))
        fl.append(flow)
        pr.append(price)
    result: dict[str, float] = {}
    soc = soc_start_kwh
    for key, (fl, pr) in buckets.items():
        net = self_consumption_net_return(fl, pr, battery, soc, wear_eur_per_dc_kwh)
        result[key] = net.realized_eur
        soc = fl[-1].soc_end_kwh
    return result
