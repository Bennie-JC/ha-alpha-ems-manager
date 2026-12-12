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
