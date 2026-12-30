"""Night fixture: the option planner_cap_rows_on_achievable_power is off by default.

Invented data. The same night Problem gives the same battery rows and reserve
whether the row-cap fields are absent or at their default, and the runner adds
nothing to the snapshot while the option is off (#5232).
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.const import (
    CONF_PLANNER_CAP_ROWS_ON_ACHIEVABLE_POWER,
    DEFAULT_PLANNER_CAP_ROWS_ON_ACHIEVABLE_POWER,
)
from custom_components.alpha_ems_manager.coordinator import SourceConfig
from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.insight.achievable_power import (
    AchievablePowerState,
)
from custom_components.alpha_ems_manager.ems.optimizer import Problem, solve_plan

from ..integration.conftest import requires_solver

pytestmark = requires_solver

NOW = datetime(2027, 1, 5, 22, 0, tzinfo=UTC)


def _night(**battery_extra) -> Problem:
    n = 16
    return Problem(
        steps=n,
        step_h=0.25,
        import_price=[0.10] * 8 + [0.30] * 8,
        export_price=[0.05] * 8 + [0.25] * 8,
        load_kwh=[0.1] * n,
        pv_kwh=[0.0] * n,
        battery=BatterySpec(
            capacity_kwh=10.0,
            min_soc_frac=0.1,
            max_soc_frac=0.9,
            bands=(EfficiencyBand(5.0, 0.95, 0.95),),
            standby_kw=0.04,
            wear_eur_per_dc_kwh=0.02,
            **battery_extra,
        ),
        inverter=InverterSpec(max_ac_kw=20.0, curtail_supported=False),
        soc0_kwh=5.0,
    )


def _rows(plan):
    return [
        (s.charge_ac_kwh, s.discharge_ac_kwh, s.import_kwh, s.export_kwh, s.soc_kwh)
        for s in plan.steps
    ]


def test_option_default_is_off() -> None:
    assert DEFAULT_PLANNER_CAP_ROWS_ON_ACHIEVABLE_POWER is False
    assert CONF_PLANNER_CAP_ROWS_ON_ACHIEVABLE_POWER == (
        "planner_cap_rows_on_achievable_power"
    )
    assert (
        SourceConfig.__dataclass_fields__[
            "planner_cap_rows_on_achievable_power"
        ].default
        is False
    )


def test_night_plan_identical_with_row_cap_fields_absent_or_default() -> None:
    absent = _night()
    default = _night(charge_row_cap_bands=(), discharge_row_cap_bands=())
    a, b = solve_plan(absent), solve_plan(default)
    assert _rows(a) == _rows(b)
    assert min(s.soc_kwh for s in a.steps) == min(s.soc_kwh for s in b.steps)


def test_night_snapshot_gets_no_cap_tables_with_the_default_option() -> None:
    cfg = SimpleNamespace(
        battery_max_charge_kw=5.0,
        battery_max_discharge_kw=5.0,
        battery_capacity_kwh=10.0,
        planner_cap_rows_on_achievable_power=(
            DEFAULT_PLANNER_CAP_ROWS_ON_ACHIEVABLE_POWER
        ),
    )
    coord = SimpleNamespace(achievable_power=AchievablePowerState(), config=cfg)
    assert ems_runner._row_cap_fields(coord, cfg, NOW) == {}
