"""Net-return accounting against a no-battery baseline (pure, no Home Assistant).

Two "no battery" baselines exist in this package and they are not the same:

* ``baseline_step`` here curtails export when the export price is negative, so
  a household without a battery earns and pays nothing for that step.
* ``realized.realized_window`` counts ``max(0, production - load)`` as
  ``no_battery_export`` at any price, and adds revenue only when a sell price is
  present. A negative price therefore books negative revenue, and a missing
  price books kWh with no revenue (counted in
  ``counterfactual_intervals_missing_sell_price``).

The realized figures are sealed (write-once), so the difference is documented
and pinned by ``tests/test_beta53_energy_value.py`` rather than repaired.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, tzinfo
from typing import Literal

StepPrice = tuple[float, float]  # (import, export) EUR/kWh for one step

_CHECK_TOLERANCE_EUR = 0.01


@dataclass(frozen=True)
class StepFlow:
    """Realised flows of one step. ``soc_end_kwh`` is the SoC at the END of the step."""

    start: datetime
    dt_h: float
    load_kwh: float
    pv_kwh: float
    grid_import_kwh: float
    grid_export_kwh: float
    throughput_dc_kwh: float
    soc_end_kwh: float
    # DC energy discharged in the step; the wear basis of the LP. Required by
    # ``net_return``: there is no throughput fallback.
    discharge_dc_kwh: float | None = None
    # Load of the no-battery baseline on the P1 meter basis (AC side):
    # ``pv + import - export + battery discharge - battery charge``. ``None``
    # keeps the old behaviour: the baseline then uses ``load_kwh``.
    baseline_load_kwh: float | None = None


@dataclass(frozen=True)
class NetReturn:
    import_saving_eur: float
    export_gain_eur: float
    wear_eur: float
    soc_adjust_eur: float
    total_eur: float
    throughput_dc_kwh: float | None = None
    #: Quarters whose battery throughput is a SoC lower bound (a refresh gap
    #: without a usable measurement); ``None`` when there are none.
    estimated_quarters: int | None = None
    #: DC discharge kWh behind ``wear_eur`` (the wear basis); read-only.
    discharge_dc_kwh: float | None = None

    @property
    def realized_eur(self) -> float:
        """Import saving, export gain and wear: no revaluation of the SoC."""
        return self.import_saving_eur + self.export_gain_eur + self.wear_eur


@dataclass(frozen=True)
class PeriodReturn:
    net: NetReturn
    steps: int


def curtail_spilled_export(export_kwh: float, sell_price: float | None) -> float:
    """Return the no-battery export after the negative-sell-price curtailment.

    One rule for the sensor baseline (``baseline_step``) and the realised
    no-battery reference (``realized_window``): at a negative sell price the
    spilled export is curtailed to 0; at zero, positive or unknown prices it is
    returned unchanged.
    """
    if sell_price is not None and sell_price < 0:
        return 0.0
    return export_kwh


def baseline_step(flow: StepFlow, price: StepPrice) -> tuple[float, float]:
    """Return (import_kwh, export_kwh) without a battery (negative export curtails)."""
    load = flow.load_kwh if flow.baseline_load_kwh is None else flow.baseline_load_kwh
    net = load - flow.pv_kwh
    imp = max(0.0, net)
    exp = max(0.0, -net)
    return imp, curtail_spilled_export(exp, price[1])


def stored_value_eur_kwh(
    export_price: float,
    round_trip_efficiency_percent: float | None,
    terminal_slope_eur_kwh: float | None,
) -> float:
    """Per-kWh value of stored energy: price x one-way efficiency, capped.

    The export price is floored at zero and multiplied by the one-way
    efficiency (square root of the round trip); the plan's terminal slope caps
    it when known. The one figure values a gain and a loss alike, so day
    buckets telescope only while the rate stays constant; when the rate moves
    from day to day the opening stock is not revalued by ``net_return`` (see the
    ``price_revaluation_eur`` information term of the finance day row).
    """
    value = max(0.0, export_price)
    rt = round_trip_efficiency_percent
    if isinstance(rt, (int, float)) and math.isfinite(rt) and rt > 0:
        value *= math.sqrt(min(rt, 100.0) / 100.0)
    if isinstance(terminal_slope_eur_kwh, (int, float)) and math.isfinite(
        terminal_slope_eur_kwh
    ):
        value = min(value, terminal_slope_eur_kwh)
    return max(0.0, value)


def net_return(
    flows: Sequence[StepFlow],
    prices: Sequence[StepPrice],
    wear_eur_per_dc_kwh: float,
    soc_start_kwh: float,
    stored_value_eur_kwh: float,
) -> NetReturn:
    """Net return of the realised flows versus the no-battery baseline.

    ``stored_value_eur_kwh`` values the change in stored energy; it is an input.
    Wear is charged on DC discharge only (the LP's basis); a flow without
    ``discharge_dc_kwh`` raises ``ValueError``.
    """
    if len(flows) != len(prices):
        raise ValueError("flows and prices must have the same length")
    bases = [baseline_step(f, p) for f, p in zip(flows, prices, strict=True)]
    import_saving = math.fsum(
        p[0] * (b[0] - f.grid_import_kwh)
        for f, p, b in zip(flows, prices, bases, strict=True)
    )
    export_gain = math.fsum(
        p[1] * (f.grid_export_kwh - b[1])
        for f, p, b in zip(flows, prices, bases, strict=True)
    )
    throughput = math.fsum(f.throughput_dc_kwh for f in flows)
    wear_basis = math.fsum(_discharge_dc(f) for f in flows)
    wear = -wear_eur_per_dc_kwh * wear_basis
    soc_end = flows[-1].soc_end_kwh if flows else soc_start_kwh
    soc_adjust = (soc_end - soc_start_kwh) * stored_value_eur_kwh
    total = import_saving + export_gain + wear + soc_adjust

    cost_base = math.fsum(
        p[0] * b[0] - p[1] * b[1] for p, b in zip(prices, bases, strict=True)
    )
    cost_act = math.fsum(
        p[0] * f.grid_import_kwh - p[1] * f.grid_export_kwh
        for f, p in zip(flows, prices, strict=True)
    )
    independent = (cost_base - cost_act) + wear + soc_adjust
    if abs(independent - total) > _CHECK_TOLERANCE_EUR:
        raise ValueError(
            f"sum-of-parts check failed: {total:.4f} vs independent {independent:.4f}"
        )
    return NetReturn(
        import_saving,
        export_gain,
        wear,
        soc_adjust,
        total,
        throughput,
        discharge_dc_kwh=wear_basis,
    )


def _discharge_dc(flow: StepFlow) -> float:
    if flow.discharge_dc_kwh is None:
        raise ValueError("StepFlow.discharge_dc_kwh is required for the wear basis")
    return flow.discharge_dc_kwh


def battery_throughput_dc_kwh(charge_dc_kwh: float, discharge_dc_kwh: float) -> float:
    """Battery throughput, DC side: energy charged plus energy discharged.

    The one definition behind realtime and history. History only knows the SoC
    change of a step, so it passes the net change as charge or discharge; that
    is a lower bound of the realtime value (charge and discharge inside one
    step cancel out).
    """
    return abs(charge_dc_kwh) + abs(discharge_dc_kwh)


def throughput_from_soc_step(soc_start_kwh: float, soc_end_kwh: float) -> float:
    """Throughput of a step known only by its SoC change (history)."""
    delta = soc_end_kwh - soc_start_kwh
    return battery_throughput_dc_kwh(max(delta, 0.0), max(-delta, 0.0))


def equivalent_cycles(
    throughput_dc_kwh: float | None, capacity_kwh: float | None
) -> float | None:
    """Equivalent full cycles: throughput over twice the nominal capacity.

    Charge and discharge both count in the throughput, so one full cycle is
    ``2 * capacity_kwh``. ``None`` when an input is missing or the capacity is
    not positive.
    """
    if throughput_dc_kwh is None or capacity_kwh is None or capacity_kwh <= 0:
        return None
    return throughput_dc_kwh / (2 * capacity_kwh)


def aggregate(
    flows: Sequence[StepFlow],
    prices: Sequence[StepPrice],
    wear_eur_per_dc_kwh: float,
    soc_start_kwh: float,
    stored_value_eur_kwh: float,
    tz: tzinfo,
    period: Literal["day", "month"],
    stored_value_by_key: Mapping[str, float] | None = None,
) -> dict[str, PeriodReturn]:
    """Net return per local day (``YYYY-MM-DD``) or month (``YYYY-MM``) in ``tz``.

    Flows must be in chronological order; each bucket starts at the previous
    bucket's last ``soc_end_kwh`` so SoC adjustments chain (and telescope).
    ``stored_value_by_key`` overrides ``stored_value_eur_kwh`` for the buckets
    it names (a sealed day carries the rate of its own last price).
    """
    if period not in ("day", "month"):
        raise ValueError(f"unknown period: {period!r}")
    if len(flows) != len(prices):
        raise ValueError("flows and prices must have the same length")
    fmt = "%Y-%m-%d" if period == "day" else "%Y-%m"
    buckets: dict[str, tuple[list[StepFlow], list[StepPrice]]] = {}
    for flow, price in zip(flows, prices, strict=True):
        if flow.start.tzinfo is None:
            raise ValueError("StepFlow.start must be timezone-aware")
        key = flow.start.astimezone(tz).strftime(fmt)
        fl, pr = buckets.setdefault(key, ([], []))
        fl.append(flow)
        pr.append(price)
    result: dict[str, PeriodReturn] = {}
    soc = soc_start_kwh
    for key, (fl, pr) in buckets.items():
        rate = (stored_value_by_key or {}).get(key, stored_value_eur_kwh)
        net = net_return(fl, pr, wear_eur_per_dc_kwh, soc, rate)
        result[key] = PeriodReturn(net=net, steps=len(fl))
        soc = fl[-1].soc_end_kwh
    return result


def step_flow_to_dict(flow: StepFlow) -> dict[str, object]:
    """Return ``flow`` as a JSON-safe dict (the start as an ISO string)."""
    return {
        "start": flow.start.isoformat(),
        "dt_h": flow.dt_h,
        "load_kwh": flow.load_kwh,
        "pv_kwh": flow.pv_kwh,
        "grid_import_kwh": flow.grid_import_kwh,
        "grid_export_kwh": flow.grid_export_kwh,
        "throughput_dc_kwh": flow.throughput_dc_kwh,
        "soc_end_kwh": flow.soc_end_kwh,
        "discharge_dc_kwh": flow.discharge_dc_kwh,
        **(
            {}
            if flow.baseline_load_kwh is None
            else {"baseline_load_kwh": flow.baseline_load_kwh}
        ),
    }


def step_flow_from_dict(data: object) -> StepFlow:
    """Rebuild a ``StepFlow``; raise ``ValueError`` or ``TypeError`` when invalid."""
    if not isinstance(data, dict):
        raise TypeError("step flow must be a dict")
    start = datetime.fromisoformat(data["start"])
    if start.tzinfo is None:
        raise ValueError("step flow start has no timezone")
    numbers = []
    for name in (
        "dt_h",
        "load_kwh",
        "pv_kwh",
        "grid_import_kwh",
        "grid_export_kwh",
        "throughput_dc_kwh",
        "soc_end_kwh",
    ):
        value = data[name]
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise TypeError(f"step flow {name} must be a number")
        if not math.isfinite(value):
            raise ValueError(f"step flow {name} must be finite")
        numbers.append(float(value))
    discharge = data.get("discharge_dc_kwh")
    if discharge is not None:
        if isinstance(discharge, bool) or not isinstance(discharge, int | float):
            raise TypeError("step flow discharge_dc_kwh must be a number")
        if not math.isfinite(discharge):
            raise ValueError("step flow discharge_dc_kwh must be finite")
        discharge = float(discharge)
    baseline = data.get("baseline_load_kwh")
    if baseline is not None:
        if isinstance(baseline, bool) or not isinstance(baseline, int | float):
            raise TypeError("step flow baseline_load_kwh must be a number")
        if not math.isfinite(baseline):
            raise ValueError("step flow baseline_load_kwh must be finite")
        baseline = float(baseline)
    return StepFlow(
        start, *numbers, discharge_dc_kwh=discharge, baseline_load_kwh=baseline
    )
