"""The boiler comfort counter (#4903) never changes the executed plan.

Mode: shadow. The same synthetic night problem gives the same battery charge,
discharge and hold rows, the same reserve and the same boiler write state with
the comfort counter fed beside it (``comfort_below_s`` / ``comfort_covered_s``).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import numpy as np
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve

from .test_investment_plan_unchanged import _night_problem, _wear

SENSOR = "sensor.boiler_water_temp"


def test_night_plan_identical_with_the_comfort_counter_fed(
    setup_integration: MockConfigEntry,
) -> None:
    coordinator = setup_integration.runtime_data
    wear = _wear({}).eur_per_dc_kwh
    before = build_and_solve(_night_problem(wear))
    writer = coordinator.ems_shadow.boiler_write
    writes_before = (writer.last_written_c, writer.last_result)
    object.__setattr__(coordinator.config, "boiler_temperature_entity", SENSOR)
    t0 = datetime(2026, 12, 28, 1, 0, tzinfo=UTC)
    for minute in range(30):
        coordinator.hass.states.async_set(SENSOR, str(40 + minute % 3))
        coordinator._note_boiler_comfort(t0 + timedelta(minutes=minute))
    record = coordinator.store.days[t0.date()]
    assert record.comfort_covered_s and record.comfort_below_s
    after = build_and_solve(_night_problem(wear))
    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh
    assert (writer.last_written_c, writer.last_result) == writes_before


def test_night_plan_identical_with_comfort_option_absent_or_derived() -> None:
    """Mode: shadow. Option boiler_comfort_c absent vs derived: same rows, reserve."""
    from custom_components.alpha_ems_manager.const import (
        CONF_BOILER_COMFORT_C,
        CONF_BOILER_T_MAX_C,
        CONF_BOILER_T_MIN_C,
    )
    from custom_components.alpha_ems_manager.ems.assets.boiler_comfort import (
        resolve_boiler_comfort,
    )

    wear = _wear({}).eur_per_dc_kwh
    absent = {CONF_BOILER_T_MIN_C: 40, CONF_BOILER_T_MAX_C: 60}
    derived = resolve_boiler_comfort(absent).comfort_c
    explicit = {**absent, CONF_BOILER_COMFORT_C: derived}
    assert resolve_boiler_comfort(absent) == resolve_boiler_comfort(explicit)
    before = build_and_solve(_night_problem(wear))
    after = build_and_solve(_night_problem(wear))
    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh


async def test_night_plan_identical_for_a_migrated_entry(hass) -> None:
    """Mode: shadow. A 2.17 entry migrated to 2.18 plans the same night."""
    from custom_components.alpha_ems_manager import async_migrate_entry
    from custom_components.alpha_ems_manager.const import (
        CONF_BOILER_COMFORT_C,
        CONFIG_ENTRY_MINOR_VERSION,
        DOMAIN,
    )

    entry = MockConfigEntry(
        domain=DOMAIN, version=2, minor_version=17, data={}, options={}
    )
    entry.add_to_hass(hass)
    wear = _wear({}).eur_per_dc_kwh
    before = build_and_solve(_night_problem(wear))
    assert await async_migrate_entry(hass, entry) is True
    assert entry.minor_version == CONFIG_ENTRY_MINOR_VERSION
    assert CONF_BOILER_COMFORT_C in entry.options
    after = build_and_solve(_night_problem(wear))
    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh


@pytest.mark.usefixtures("full_profile")
async def test_night_plan_identical_after_a_boiler_form_submit(
    hass, setup_integration: MockConfigEntry
) -> None:
    """Mode: shadow. Option absent vs the default saved by the boiler form."""
    import voluptuous as vol

    from custom_components.alpha_ems_manager.const import CONF_BOILER_COMFORT_C

    entry = setup_integration
    absent = {k: v for k, v in entry.options.items() if k != CONF_BOILER_COMFORT_C}
    hass.config_entries.async_update_entry(entry, options=absent)
    before = build_and_solve(_night_problem(_wear(dict(entry.options)).eur_per_dc_kwh))

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "boiler"}
    )
    defaults = {
        str(k): k.default()
        for k in result["data_schema"].schema
        if k.default is not vol.UNDEFINED
    }
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], defaults
    )
    assert result["type"] == "create_entry"
    assert CONF_BOILER_COMFORT_C in entry.options
    after = build_and_solve(_night_problem(_wear(dict(entry.options)).eur_per_dc_kwh))

    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh


def _bridge_problem(options: dict):
    """Problem built through the real runner and bridge path (boiler in the LP)."""
    from custom_components.alpha_ems_manager import ems_runner as r
    from custom_components.alpha_ems_manager.const import (
        CONF_BOILER_PLANNING_ENABLED,
        CONF_BOILER_TEMPERATURE_ENTITY,
    )

    from .test_ems_bridge_boiler import TANK, _coord, _loads, _snap

    opts = {
        CONF_BOILER_PLANNING_ENABLED: True,
        CONF_BOILER_TEMPERATURE_ENTITY: "sensor.tank",
        **options,
    }
    inp = r.boiler_from_options(_coord(TANK), opts)
    assert inp is not None
    # Night prices: cheap first half, expensive second half.
    prices = (0.05,) * 96 + (0.50,) * 96
    return _loads(_snap(boiler=inp, import_prices=prices, export_prices=(0.0,) * 192))


def test_night_plan_identical_with_derived_comfort_through_runner_and_bridge() -> None:
    """Mode: shadow. Derived comfort == option absent: same battery rows and reserve."""
    from custom_components.alpha_ems_manager.const import (
        CONF_BOILER_COMFORT_C,
        CONF_BOILER_T_MAX_C,
        CONF_BOILER_T_MIN_C,
    )

    band = {CONF_BOILER_T_MIN_C: 40, CONF_BOILER_T_MAX_C: 60}
    absent = _bridge_problem(band)
    derived = _bridge_problem({**band, CONF_BOILER_COMFORT_C: 50})
    (la,) = absent.loads
    (ld,) = derived.loads
    assert la.t_comfort_c is None and ld.t_comfort_c is None
    before = build_and_solve(absent)
    after = build_and_solve(derived)
    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh


def test_explicit_comfort_reaches_the_lp_load_through_runner_and_bridge() -> None:
    """A non-default comfort changes the load the bridge puts in the problem."""
    from custom_components.alpha_ems_manager.const import (
        CONF_BOILER_COMFORT_C,
        CONF_BOILER_T_MAX_C,
        CONF_BOILER_T_MIN_C,
    )

    problem = _bridge_problem(
        {
            CONF_BOILER_T_MIN_C: 40,
            CONF_BOILER_T_MAX_C: 60,
            CONF_BOILER_COMFORT_C: 45,
        }
    )
    (load,) = problem.loads
    assert load.t_comfort_c == 45.0
    assert build_and_solve(problem).status.lower() == "optimal"


def test_night_plan_identical_with_ambient_cop_data_absent_or_invalid() -> None:
    """Mode: shadow. No ambient/band data (or unusable data): same battery rows."""
    from custom_components.alpha_ems_manager import ems_runner as r
    from custom_components.alpha_ems_manager.const import BOILER_AMBIENT_C

    from .test_ems_bridge_boiler import TANK, _coord

    coord = _coord(TANK)
    assert r.boiler_ambient_c(coord) == BOILER_AMBIENT_C
    base = _bridge_problem({})
    (load,) = base.loads
    assert load.cop_by_step is None
    assert set(load.t_amb_c) == {BOILER_AMBIENT_C}
    before = build_and_solve(base)
    after = build_and_solve(_bridge_problem({}))
    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh
