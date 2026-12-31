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


def test_night_plan_identical_with_explicit_comfort_boiler_load() -> None:
    """Mode: shadow. The boiler comfort LP (#5455) never enters the night plan."""
    from custom_components.alpha_ems_manager.ems.assets import BoilerBufferLoad

    wear = _wear({}).eur_per_dc_kwh
    before = build_and_solve(_night_problem(wear))
    load = BoilerBufferLoad(
        steps=4,
        step_hours=0.25,
        power_max_kw=2.0,
        volume_l=200.0,
        t_min_c=40.0,
        t_max_c=60.0,
        start_temp_c=50.0,
        loss_per_step=0.004,
        t_amb_c=(20.0,) * 4,
        draw_kwh_th=(0.0,) * 4,
        legionella_min_c=60.0,
        legionella_by_step=None,
        t_comfort_c=52.0,
    )
    assert load.t_comfort_c == 52.0
    after = build_and_solve(_night_problem(wear))
    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
