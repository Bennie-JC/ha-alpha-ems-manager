"""Shared helpers for LP scenario tests (invented data only).

The arrays follow the same shapes as the twin's price scenarios (spread,
midday dip) but are plain lists fed to the LP; the twin frames are not used.
"""

from __future__ import annotations

from collections.abc import Sequence

from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.optimizer import (
    Problem,
    TerminalValue,
    build_and_solve,
    terminal_from_scenarios,
)
from custom_components.alpha_ems_manager.ems.optimizer.model import RawSolution

DT = 0.25
STEPS_PER_DAY = 96
INV = InverterSpec(max_ac_kw=10.0, curtail_supported=False)


def battery(
    capacity_kwh: float = 8.0,
    min_soc_frac: float = 0.0,
    max_soc_frac: float = 1.0,
    wear: float = 0.02,
) -> BatterySpec:
    return BatterySpec(
        capacity_kwh=capacity_kwh,
        min_soc_frac=min_soc_frac,
        max_soc_frac=max_soc_frac,
        max_charge_kw=4.0,
        max_discharge_kw=4.0,
        bands=(EfficiencyBand(4.0, 0.95, 0.95),),
        wear_eur_per_dc_kwh=wear,
    )


def solve_lp(
    import_price: Sequence[float],
    export_price: Sequence[float],
    load_kwh: Sequence[float],
    pv_kwh: Sequence[float],
    bat: BatterySpec,
    soc0_kwh: float,
    terminal: TerminalValue | None = None,
) -> RawSolution:
    n = len(import_price)
    problem = Problem(
        steps=n,
        step_h=DT,
        import_price=list(import_price),
        export_price=list(export_price),
        load_kwh=list(load_kwh),
        pv_kwh=list(pv_kwh),
        battery=bat,
        inverter=INV,
        soc0_kwh=soc0_kwh,
        terminal=terminal,
    )
    sol = build_and_solve(problem)
    assert sol.status == "Optimal"
    return sol


def later_terminal(
    later_import: Sequence[float],
    later_export: Sequence[float],
    expected_load_kwh: float,
    expected_surplus_kwh: float,
    bat: BatterySpec,
) -> TerminalValue:
    return terminal_from_scenarios(
        later_import, later_export, expected_load_kwh, expected_surplus_kwh, bat
    )


# --- net return, variant solves and reference optima (P-378 part 3) ----------
from dataclasses import replace  # noqa: E402
from itertools import product  # noqa: E402


def make_problem(
    import_price: Sequence[float],
    export_price: Sequence[float],
    load_kwh: Sequence[float],
    pv_kwh: Sequence[float],
    bat: BatterySpec,
    soc0_kwh: float,
    terminal: TerminalValue | None = None,
    **extra,
) -> Problem:
    n = len(import_price)
    return Problem(
        steps=n,
        step_h=DT,
        import_price=list(import_price),
        export_price=list(export_price),
        load_kwh=list(load_kwh),
        pv_kwh=list(pv_kwh),
        battery=bat,
        inverter=extra.pop("inverter", INV),
        soc0_kwh=soc0_kwh,
        terminal=terminal,
        **extra,
    )


def net_return(sol: RawSolution) -> float:
    """Net financial return in EUR: the negated LP objective (terminal included)."""
    return -sol.objective


def relaxed_return(sol: RawSolution) -> float:
    """Net return of the relaxed LP (simultaneity allowed), before the exclusion."""
    if sol.relaxed_objective is None:
        return net_return(sol)
    return -sol.relaxed_objective


def no_battery(problem: Problem) -> RawSolution:
    """The same problem with the battery switched off (test-side variant)."""
    return build_and_solve(replace(problem, max_battery_ac_kw=0.0))


def simultaneous_quarters(sol: RawSolution, tol: float = 1e-6) -> list[int]:
    return [
        t
        for t, (c, d) in enumerate(
            zip(sol.charge_ac_kwh, sol.discharge_ac_kwh, strict=True)
        )
        if c > tol and d > tol
    ]


def resimulate_soc(problem: Problem, sol: RawSolution) -> list[float]:
    """DC SoC per step from the AC flows with the single-band efficiencies."""
    band = problem.battery.bands[0]
    soc, out = problem.soc0_kwh, []
    for c, d in zip(sol.charge_ac_kwh, sol.discharge_ac_kwh, strict=True):
        soc += band.eta_charge * c - d / band.eta_discharge
        out.append(soc)
    return out


def reference_binary(problem: Problem) -> float:
    """Best net return over every per-quarter charge/discharge binary assignment.

    Each assignment fixes one direction of every quarter to 0 (column upper
    bound ``P*b`` / ``P*(1-b)``) and solves the LP; valid for at most 6 quarters.
    """
    n = problem.steps
    assert n <= 6
    best = float("-inf")
    for bits in product((0, 1), repeat=n):
        zero = frozenset(
            ("discharge_ac" if b else "charge_ac", t) for t, b in enumerate(bits)
        )
        best = max(best, net_return(build_and_solve(problem, _zeroed=zero)))
    return best


def reference_grid(problem: Problem) -> float:
    """Exhaustive search over a grid of AC charge/discharge levels per quarter.

    No PV, no terminal, no loads, one efficiency band. A simultaneous pair is
    excluded by construction; a candidate outside the SoC bounds is discarded.
    """
    b = problem.battery
    band = b.bands[0]
    full = b.max_charge_kw * DT
    lo, hi = b.capacity_kwh * b.min_soc_frac, b.capacity_kwh * b.max_soc_frac
    assert all(v == 0 for v in problem.pv_kwh) and problem.terminal is None
    levels = {0.0, full / 2, full}
    levels |= {(hi - problem.soc0_kwh) / band.eta_charge, 0.0}
    levels |= {(problem.soc0_kwh - lo) * band.eta_discharge}
    levels = sorted(v for v in levels if 0 <= v <= full + 1e-12)
    pairs = [(c, 0.0) for c in levels] + [(0.0, d) for d in levels if d > 0]
    best = float("-inf")
    for combo in product(pairs, repeat=problem.steps):
        soc, ret, ok = problem.soc0_kwh, 0.0, True
        for t, (c, d) in enumerate(combo):
            soc += band.eta_charge * c - d / band.eta_discharge
            if soc < lo - 1e-9 or soc > hi + 1e-9:
                ok = False
                break
            net = problem.load_kwh[t] + c - d
            price = problem.import_price[t] if net > 0 else problem.export_price[t]
            ret += -net * price - b.wear_eur_per_dc_kwh * d / band.eta_discharge
        if ok:
            best = max(best, ret)
    return best
