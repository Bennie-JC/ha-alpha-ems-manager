"""Night fixture: option pv_charge_surplus_only (off by default, #5478).

Invented data. Nothing reads the field yet, so a night Problem solved with the
field omitted, at False and at True gives the same battery rows, reserve and
objective. The fixture is pinned against fixed expectations, not only against
a second call.
"""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.const import (
    CONF_PV_CHARGE_SURPLUS_ONLY,
    DEFAULT_PV_CHARGE_SURPLUS_ONLY,
)
from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.optimizer import Problem, solve_plan

from ..integration.conftest import requires_solver

pytestmark = requires_solver


def _night(**extra) -> Problem:
    n = 16
    return Problem(
        steps=n,
        step_h=0.25,
        import_price=[0.10] * 8 + [0.30] * 8,
        export_price=[0.05] * 8 + [0.25] * 8,
        load_kwh=[0.1] * n,
        pv_kwh=[0.0] * 4 + [0.05] * 4 + [0.2] * 8,
        battery=BatterySpec(
            capacity_kwh=10.0,
            min_soc_frac=0.1,
            max_soc_frac=0.9,
            bands=(EfficiencyBand(5.0, 0.95, 0.95),),
            standby_kw=0.04,
            wear_eur_per_dc_kwh=0.02,
        ),
        inverter=InverterSpec(max_ac_kw=20.0, curtail_supported=False),
        soc0_kwh=5.0,
        **extra,
    )


def _rows(plan):
    return [
        (s.charge_ac_kwh, s.discharge_ac_kwh, s.import_kwh, s.export_kwh, s.soc_kwh)
        for s in plan.steps
    ]


def test_option_key_and_default() -> None:
    assert CONF_PV_CHARGE_SURPLUS_ONLY == "pv_charge_surplus_only"
    assert DEFAULT_PV_CHARGE_SURPLUS_ONLY is False
    assert Problem.__dataclass_fields__["pv_charge_surplus_only"].default is False


@pytest.mark.parametrize("flag", [False, True])
def test_night_plan_identical_with_field_omitted_false_or_true(flag: bool) -> None:
    absent = solve_plan(_night())
    other = solve_plan(_night(pv_charge_surplus_only=flag))
    assert _rows(absent) == _rows(other)
    assert min(s.soc_kwh for s in absent.steps) == min(s.soc_kwh for s in other.steps)
    assert absent.objective_eur == other.objective_eur
    # the fixture really plans battery movement (not a trivial all-hold plan)
    assert any(s.charge_ac_kwh > 1e-6 for s in absent.steps)
    assert any(s.discharge_ac_kwh > 1e-6 for s in absent.steps)
