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

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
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
    stored_value_eur_kwh: float = 0.0,
) -> NetReturn:
    """``NetReturn`` of plain self-consumption over the same flows and prices.

    ``stored_value_eur_kwh`` values the simulated change in battery content
    (``total_eur``); the default 0 keeps the realised-only behaviour.
    """
    simulated = simulate_self_consumption_flows(flows, battery, soc_start_kwh)
    return net_return(
        simulated, prices, wear_eur_per_dc_kwh, soc_start_kwh, stored_value_eur_kwh
    )


@dataclass(frozen=True)
class BaselineDay:
    """Plain self-consumption of one day: cash and cash plus SoC value."""

    realized_eur: float
    total_eur: float


def self_consumption_realised_by_day(
    flows: Sequence[StepFlow],
    prices: Sequence[StepPrice],
    battery: BatterySpec,
    soc_start_kwh: float,
    wear_eur_per_dc_kwh: float,
    tz: tzinfo,
    stored_value_eur_kwh: float = 0.0,
    stored_value_by_key: Mapping[str, float] | None = None,
) -> dict[str, BaselineDay]:
    """Plain self-consumption return per local day (``YYYY-MM-DD``).

    ``total_eur`` is ``realized_eur`` plus (simulated end SoC - measured start
    SoC of the day) x ``stored_value_eur_kwh``.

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
    result: dict[str, BaselineDay] = {}
    soc = soc_start_kwh
    for key, (fl, pr) in buckets.items():
        rate = (stored_value_by_key or {}).get(key, stored_value_eur_kwh)
        net = self_consumption_net_return(
            fl, pr, battery, soc, wear_eur_per_dc_kwh, rate
        )
        result[key] = BaselineDay(net.realized_eur, net.total_eur)
        soc = fl[-1].soc_end_kwh
    return result
