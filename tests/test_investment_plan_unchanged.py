"""PV, boiler and heat pump investment amounts are display-only.

They change neither the battery wear value nor the battery plan.
"""

from __future__ import annotations

import numpy as np
import pytest

from custom_components.alpha_ems_manager.const import (
    CONF_BOILER_INVESTMENT_EUR,
    CONF_HEAT_PUMP_INVESTMENT_EUR,
    CONF_PV_INVESTMENT_EUR,
)
from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.optimizer import (
    Problem,
    build_and_solve,
)
from custom_components.alpha_ems_manager.ems.optimizer.wear_derivation import (
    resolve_wear_dc,
)

N = 6
_DISPLAY_KEYS = (
    CONF_PV_INVESTMENT_EUR,
    CONF_BOILER_INVESTMENT_EUR,
    CONF_HEAT_PUMP_INVESTMENT_EUR,
)


def _wear(options):
    return resolve_wear_dc(options, 10.0, "system", 1.0, 1.0)


def _night_problem(wear: float) -> Problem:
    """Six-step night: evening-high, night-low prices, no PV."""
    return Problem(
        steps=N,
        step_h=1.0,
        import_price=[0.30, 0.05, 0.10, 0.60, 0.50, 0.55],
        export_price=[0.0] * N,
        load_kwh=[1.0] * N,
        pv_kwh=[0.0] * N,
        battery=BatterySpec(
            capacity_kwh=10.0,
            min_soc_frac=0.1,
            max_soc_frac=0.9,
            bands=(EfficiencyBand(5.0, 1.0, 1.0),),
            wear_eur_per_dc_kwh=wear,
        ),
        inverter=InverterSpec(max_ac_kw=10.0, curtail_supported=False),
        soc0_kwh=5.0,
        emergency_floor_frac=(0.2,) * N,
        block_arbitrage=False,
    )


@pytest.mark.parametrize("key", _DISPLAY_KEYS)
def test_wear_ignores_each_display_amount(key) -> None:
    unset = _wear({})
    set_ = _wear({key: 7000.0})
    assert set_.eur_per_dc_kwh == unset.eur_per_dc_kwh
    assert set_.source == unset.source
    assert set_.inputs == unset.inputs


def test_wear_ignores_all_display_amounts_together() -> None:
    options = dict.fromkeys(_DISPLAY_KEYS, 12345.0)
    assert _wear(options) == _wear({})


def test_battery_amount_still_feeds_wear() -> None:
    assert (
        _wear({"battery_investment_eur": 4000.0}).inputs["net_investment_eur"]
        != _wear({}).inputs["net_investment_eur"]
    )


def test_battery_plan_equal_with_and_without_display_amounts() -> None:
    options_off: dict = {}
    options_on = dict.fromkeys(_DISPLAY_KEYS, 9000.0)
    wear_off = _wear(options_off).eur_per_dc_kwh
    wear_on = _wear(options_on).eur_per_dc_kwh
    assert wear_off > 0.0
    a = build_and_solve(_night_problem(wear_off))
    b = build_and_solve(_night_problem(wear_on))
    assert float(a.charge_ac_kwh.sum()) > 0.0  # the fixture really plans charging
    assert np.array_equal(a.charge_ac_kwh, b.charge_ac_kwh)
    assert np.array_equal(a.discharge_ac_kwh, b.discharge_ac_kwh)
    assert np.array_equal(a.soc_kwh, b.soc_kwh)
    assert a.emergency_floor_kwh == b.emergency_floor_kwh
    assert a.physical_floor_kwh == b.physical_floor_kwh


def test_fixture_is_sensitive_to_the_wear_input() -> None:
    """Counter-proof: the LP does react to a different wear value."""
    base = build_and_solve(_night_problem(0.0))
    heavy = build_and_solve(_night_problem(5.0))
    assert float(base.charge_ac_kwh.sum()) > 0.0
    assert not np.array_equal(base.charge_ac_kwh, heavy.charge_ac_kwh)


def test_battery_plan_equal_before_and_after_payback_attributes_run() -> None:
    """Reporting the realised ROI never feeds back into the solved plan."""
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.net_return import SealedDay
    from custom_components.alpha_ems_manager.sensor_provider import (
        payback_attributes,
    )

    wear = _wear({}).eur_per_dc_kwh
    before = build_and_solve(_night_problem(wear))
    days = tuple(
        SealedDay(f"2026-03-{i + 1:02d}", 2.0, 0.0, -0.5, 0.0, 1.5, 96, 0.0, True)
        for i in range(30)
    )
    coord = SimpleNamespace(
        ems_shadow=SimpleNamespace(
            net_return=SimpleNamespace(
                sealed_days=lambda: days,
                no_soc_source=False,
                snapshot_fields=lambda: {"net_today": None},
            )
        ),
        config=SimpleNamespace(
            battery_investment_eur=6000.0,
            battery_subsidy_eur=0.0,
            other_one_time_credit_eur=0.0,
            battery_investment_date="2026-03-01",
        ),
    )
    attrs = payback_attributes(coord, "payback_battery")
    assert attrs["realised_net_saving_eur"] == pytest.approx(45.0)
    assert attrs["forecast"] is True
    assert attrs["forecast_reason"] is None
    after = build_and_solve(_night_problem(wear))
    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh


def test_battery_plan_equal_with_and_without_require_configured_option() -> None:
    """The finance-only option never reaches the wear derivation or the plan."""
    off = _wear({})
    on = _wear({"battery_investment_require_configured": True})
    assert on == off
    assert off.eur_per_dc_kwh > 0.0
    a = build_and_solve(_night_problem(off.eur_per_dc_kwh))
    b = build_and_solve(_night_problem(on.eur_per_dc_kwh))
    assert float(a.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(a.charge_ac_kwh, b.charge_ac_kwh)
    assert np.array_equal(a.discharge_ac_kwh, b.discharge_ac_kwh)
    assert np.array_equal(a.soc_kwh, b.soc_kwh)
    assert a.emergency_floor_kwh == b.emergency_floor_kwh
    assert a.physical_floor_kwh == b.physical_floor_kwh
