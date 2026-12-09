"""One effective trade hurdle in the base LP."""

from __future__ import annotations

import numpy as np
import pytest

from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.optimizer import (
    Problem,
    build_and_solve,
    effective_hurdle,
    explain,
)


def _bat(wear: float = 0.0) -> BatterySpec:
    return BatterySpec(
        capacity_kwh=10.0,
        min_soc_frac=0.0,
        max_soc_frac=1.0,
        bands=(EfficiencyBand(5.0, 0.95, 0.95),),
        wear_eur_per_dc_kwh=wear,
    )


def test_margins_are_not_stacked() -> None:
    assert effective_hurdle(0.0, 10.0, 0.04, 0.0, 1.0) == pytest.approx(0.04)
    assert effective_hurdle(0.5, 10.0, 0.04, 0.0, 1.0) == pytest.approx(0.05)


def test_wear_absorbs_the_margin() -> None:
    h = effective_hurdle(0.0, 10.0, 0.05, 0.06, 0.95)
    assert h == 0.0
    assert h + 0.06 * 0.95 == pytest.approx(0.057)
    h2 = effective_hurdle(0.0, 10.0, 0.10, 0.06, 0.95)
    assert h2 + 0.057 == pytest.approx(0.10)


def test_explain_names_the_binding_margin() -> None:
    assert explain(0.5, 10.0, 0.04, 0.0, 1.0) == "trade_gain"
    assert explain(0.0, 10.0, 0.04, 0.0, 1.0) == "grid_charge_margin"
    assert explain(0.0, 10.0, 0.05, 0.06, 0.95) == "wear"
    assert explain(0.0, 10.0, 0.0, 0.0, 0.95) == "none"


@pytest.mark.parametrize("bad", [(-1, 10, 0, 0, 1), (0, 0, 0, 0, 1), (0, 10, 0, 0, 0)])
def test_invalid_inputs_raise(bad) -> None:
    with pytest.raises(ValueError, match="must"):
        effective_hurdle(*bad)


# Cheap night step, then a step with a load the battery can serve. Charging
# 1 AC kWh at 0.10 and discharging it (eta 0.95 x 0.95) saves ~0.9025 x 0.30.
IMP = [0.10, 0.30]


def _solve_trade(hurdle):
    n = 2
    return build_and_solve(
        Problem(
            steps=n,
            step_h=1.0,
            import_price=IMP,
            export_price=[0.0] * n,
            load_kwh=[0.0, 2.0],
            pv_kwh=[0.0] * n,
            battery=_bat(0.0),
            inverter=InverterSpec(max_ac_kw=10.0, curtail_supported=False),
            soc0_kwh=0.0,
            hurdle_eur_kwh=hurdle,
        )
    )


def test_trade_runs_above_the_hurdle_and_not_below() -> None:
    # gain per charged AC kWh: 0.95*0.95*... ~ 0.2707 - 0.10 = 0.17
    assert _solve_trade(0.10).charge_ac_kwh.sum() > 0.5
    assert _solve_trade(0.20).charge_ac_kwh.sum() == pytest.approx(0.0, abs=1e-6)


def test_zero_hurdle_equals_no_margin_term() -> None:
    a, b = _solve_trade(0.0), _solve_trade(1e-12)
    assert np.allclose(a.charge_ac_kwh, b.charge_ac_kwh)
    assert a.objective == pytest.approx(b.objective, abs=1e-9)
    assert a.term_values["margin"] == 0.0


def test_pv_charging_carries_no_margin() -> None:
    # PV surplus is stored for a later load despite a huge hurdle.
    sol = build_and_solve(
        Problem(
            steps=2,
            step_h=1.0,
            import_price=[0.30, 0.30],
            export_price=[0.0, 0.0],
            load_kwh=[0.0, 1.5],
            pv_kwh=[2.0, 0.0],
            battery=_bat(0.0),
            inverter=InverterSpec(max_ac_kw=10.0, curtail_supported=False),
            soc0_kwh=0.0,
            hurdle_eur_kwh=5.0,
        )
    )
    assert sol.charge_ac_kwh[0] > 1.0
    assert sol.import_kwh[0] == pytest.approx(0.0, abs=1e-9)
    assert sol.term_values["margin"] == pytest.approx(0.0, abs=1e-9)


def test_margin_term_is_hurdle_times_grid_charge() -> None:
    sol = _solve_trade(0.10)
    assert sol.term_values["margin"] == pytest.approx(
        0.10 * sol.import_kwh[0], abs=1e-6
    )
