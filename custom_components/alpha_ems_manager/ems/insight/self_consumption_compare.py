"""LP plan versus plain self-consumption on the same battery model.

Plain self-consumption charges the battery from PV surplus only and
discharges it for the load deficit: no grid charging, no export arbitrage.
Both strategies are valued with one accountant that uses the optimizer's
model: efficiency bands (``BatterySpec`` segments, lowest band first), wear
per DC kWh discharged (``wear_eur_per_dc_kwh / eta_discharge`` per AC kWh, as
in ``optimizer.model._objective``) and the terminal value of the end energy
(``TerminalValue``). The end-SoC difference is therefore corrected inside each
net result, and ``end_soc_kwh`` is reported per strategy (an LP result is
only a bound under the same physics, so this is a comparison, not a bound).

Not modelled for the baseline: import/export limits, curtailment and
actuator limits other than ``max_battery_ac_kw``. Pure: no Home Assistant.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace

from ..assets.battery import BatterySpec, EfficiencyBand, Segment
from ..optimizer.model import Problem, RawSolution, build_and_solve
from ..planner.compare import soc_adjustment


@dataclass(frozen=True)
class Pessimism:
    """Sensitivity run: efficiencies scaled down, wear scaled up."""

    efficiency_factor: float = 0.95
    wear_factor: float = 1.5

    def __post_init__(self) -> None:
        if not 0.0 < self.efficiency_factor <= 1.0:
            raise ValueError("efficiency_factor must be in (0, 1]")
        if self.wear_factor < 1.0:
            raise ValueError("wear_factor must be >= 1")


@dataclass(frozen=True)
class StrategyResult:
    import_cost_eur: float
    export_revenue_eur: float
    wear_eur: float
    end_soc_kwh: float
    end_value_eur: float
    #: Net return in EUR: export revenue + end value - import cost - wear.
    net_eur: float
    charge_ac_kwh: float
    discharge_ac_kwh: float
    #: Full-cycle equivalents of the DC energy discharged.
    cycles: float


@dataclass(frozen=True)
class Comparison:
    lp: StrategyResult
    self_consumption: StrategyResult
    #: ``lp.net - self_consumption.net`` (end energy valued inside each net).
    lp_advantage_eur: float


@dataclass(frozen=True)
class SelfConsumptionComparison:
    nominal: Comparison
    pessimistic: Comparison
    pessimism: Pessimism


def pessimistic_battery(bat: BatterySpec, p: Pessimism) -> BatterySpec:
    bands = tuple(
        EfficiencyBand(
            b.upper_kw,
            b.eta_charge * p.efficiency_factor,
            b.eta_discharge * p.efficiency_factor,
        )
        for b in bat.bands
    )
    return replace(
        bat, bands=bands, wear_eur_per_dc_kwh=bat.wear_eur_per_dc_kwh * p.wear_factor
    )


def _end_value(problem: Problem, end_soc_kwh: float, fallback_eur_kwh: float) -> float:
    # The reference point stays the physical floor (``min_soc_frac``), not the
    # emergency floor: the LP measures its terminal value from the same
    # physical ``soc_lo`` (``optimizer.model``), so one end SoC is valued the
    # same way in both strategies.
    lo = problem.battery.capacity_kwh * problem.battery.min_soc_frac
    if problem.terminal is not None:
        return problem.terminal.value(end_soc_kwh - lo)
    return soc_adjustment(end_soc_kwh, lo, fallback_eur_kwh)


def _split(segs: Sequence[Segment], ac_kwh: float, cap: float | None) -> list[float]:
    """Spread an AC energy over the segments, lowest band first, within ``cap``."""
    out: list[float] = []
    room = cap
    for seg in segs:
        width = seg.max_ac_kwh if room is None else min(seg.max_ac_kwh, room)
        take = min(max(ac_kwh, 0.0), width)
        out.append(take)
        ac_kwh -= take
        if room is not None:
            room -= width
    return out


def _step_floors_kwh(problem: Problem) -> list[float]:
    """Per-step emergency floor in kWh, bounded like ``model._applied_floors``.

    ``max(lo, min(floor, max_soc, reach))`` where ``reach`` is the most SoC the
    reference can hold at the start of the step: its start SoC plus PV-only
    charging (it never grid-charges). Without ``emergency_floor_frac`` every
    step keeps the physical floor.
    """
    b = problem.battery
    lo, hi = b.capacity_kwh * b.min_soc_frac, b.capacity_kwh * b.max_soc_frac
    frac = problem.emergency_floor_frac
    if frac is None:
        return [lo] * problem.steps
    csegs, cap = b.charge_segments(problem.step_h), _cap_kwh(problem)
    reach = float(problem.soc0_kwh)
    out: list[float] = []
    for t in range(problem.steps):
        want = min(max(float(frac[t]), 0.0) * b.capacity_kwh, hi)
        out.append(max(lo, min(want, reach)))
        pv = max(float(problem.pv_kwh[t]), 0.0)
        gain = sum(
            part * seg.eta_charge
            for seg, part in zip(csegs, _split(csegs, pv, cap), strict=False)
        )
        reach = min(hi, reach + gain)
    return out


def _cap_kwh(problem: Problem) -> float | None:
    if problem.max_battery_ac_kw is None:
        return None
    return problem.max_battery_ac_kw * problem.step_h


def _result(
    problem: Problem,
    imports: Sequence[float],
    exports: Sequence[float],
    charge_ac: Sequence[float],
    discharge_ac: Sequence[float],
    end_soc_kwh: float,
    soc_value_eur_kwh: float,
) -> StrategyResult:
    imp = sum(p * e for p, e in zip(problem.import_price, imports, strict=True))
    exp = sum(p * e for p, e in zip(problem.export_price, exports, strict=True))
    end_value = _end_value(problem, end_soc_kwh, soc_value_eur_kwh)
    segs = problem.battery.discharge_segments(problem.step_h)
    cap = _cap_kwh(problem)
    dc_out = sum(
        part / seg.eta_discharge
        for d in discharge_ac
        for seg, part in zip(segs, _split(segs, d, cap), strict=False)
    )
    # wear_eur_per_dc_kwh / eta_discharge per AC kWh == wear per DC kWh out.
    wear = problem.battery.wear_eur_per_dc_kwh * dc_out
    return StrategyResult(
        import_cost_eur=imp,
        export_revenue_eur=exp,
        wear_eur=wear,
        end_soc_kwh=end_soc_kwh,
        end_value_eur=end_value,
        net_eur=exp + end_value - imp - wear,
        charge_ac_kwh=float(sum(charge_ac)),
        discharge_ac_kwh=float(sum(discharge_ac)),
        cycles=dc_out / problem.battery.capacity_kwh,
    )


def lp_result(
    problem: Problem, sol: RawSolution, soc_value_eur_kwh: float = 0.0
) -> StrategyResult:
    """Value an LP solution with the shared accountant (no hurdle, no spill)."""
    return _result(
        problem,
        [float(v) for v in sol.import_kwh],
        [float(v) for v in sol.export_kwh],
        [float(v) for v in sol.charge_ac_kwh],
        [float(v) for v in sol.discharge_ac_kwh],
        float(sol.end_soc_kwh),
        soc_value_eur_kwh,
    )


def simulate_self_consumption(
    problem: Problem,
    soc_value_eur_kwh: float = 0.0,
    flex_load_kwh: Sequence[float] | None = None,
) -> StrategyResult:
    """Charge from PV surplus, discharge for the deficit, never trade.

    ``flex_load_kwh`` is the per-step energy of the flexible loads (boiler,
    airco, EV), added to the base load. The reference takes the LP's chosen
    load schedule as given; ``None`` means no flexible load. Its length must
    equal ``problem.steps``, else ``ValueError``.
    """
    if flex_load_kwh is None:
        flex_load_kwh = [0.0] * problem.steps
    elif len(flex_load_kwh) != problem.steps:
        raise ValueError("flex_load_kwh length must equal problem.steps")
    b, dt = problem.battery, problem.step_h
    lo, hi = b.capacity_kwh * b.min_soc_frac, b.capacity_kwh * b.max_soc_frac
    csegs, dsegs = b.charge_segments(dt), b.discharge_segments(dt)
    cap = _cap_kwh(problem)
    inv_cap = problem.inverter.max_ac_kw * dt
    floors = _step_floors_kwh(problem)
    soc = problem.soc0_kwh
    imports: list[float] = []
    exports: list[float] = []
    charges: list[float] = []
    discharges: list[float] = []
    for load, flex, pv, floor in zip(
        problem.load_kwh, flex_load_kwh, problem.pv_kwh, floors, strict=True
    ):
        load = load + flex
        pv = max(pv, 0.0)
        # Never raise the SoC: clamp at the emergency floor only from at or
        # above it, else only down to the physical floor.
        soc = max(floor if soc >= floor else lo, soc - b.standby_kw * dt)
        charge = discharge = 0.0
        if pv > load:
            surplus = pv - load
            for seg, part in zip(csegs, _split(csegs, surplus, cap), strict=False):
                part = min(part, max(hi - soc, 0.0) / seg.eta_charge)
                soc += part * seg.eta_charge
                charge += part
            imports.append(0.0)
            exports.append(surplus - charge)
        else:
            deficit = load - pv
            deficit = min(deficit, max(inv_cap - min(pv, load), 0.0))
            for seg, part in zip(dsegs, _split(dsegs, deficit, cap), strict=False):
                part = min(part, max(soc - floor, 0.0) * seg.eta_discharge)
                soc -= part / seg.eta_discharge
                discharge += part
            imports.append(load - pv - discharge)
            exports.append(0.0)
        charges.append(charge)
        discharges.append(discharge)
    return _result(
        problem, imports, exports, charges, discharges, soc, soc_value_eur_kwh
    )


def _compare(
    problem: Problem, sol: RawSolution | None, soc_value_eur_kwh: float
) -> Comparison:
    if sol is None:
        sol = build_and_solve(problem)
    lp = lp_result(problem, sol, soc_value_eur_kwh)
    sc = simulate_self_consumption(problem, soc_value_eur_kwh)
    return Comparison(
        lp=lp, self_consumption=sc, lp_advantage_eur=lp.net_eur - sc.net_eur
    )


def compare_with_self_consumption(
    problem: Problem,
    lp_solution: RawSolution | None = None,
    *,
    pessimism: Pessimism | None = None,
    soc_value_eur_kwh: float = 0.0,
) -> SelfConsumptionComparison:
    """Compare the LP plan with plain self-consumption on the same inputs.

    ``lp_solution`` is the plan of ``problem`` (solved here when omitted). The
    pessimistic run re-solves the LP and re-simulates the baseline on a
    battery with lower efficiency and higher wear. Without a terminal value on
    ``problem`` the end energy above the minimum SoC is valued at
    ``soc_value_eur_kwh``.
    """
    p = pessimism or Pessimism()
    nominal = _compare(problem, lp_solution, soc_value_eur_kwh)
    worse = replace(problem, battery=pessimistic_battery(problem.battery, p))
    return SelfConsumptionComparison(
        nominal=nominal,
        pessimistic=_compare(worse, None, soc_value_eur_kwh),
        pessimism=p,
    )
