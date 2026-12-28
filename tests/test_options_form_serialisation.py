"""Every options step must serialise as the frontend does and accept its defaults.

``async_show_form`` does not serialise the schema, so a value that cannot be
turned into JSON (such as ``vol.UNDEFINED`` in a ``suggested_value``) only fails
later, in the websocket handler, where the frontend shows an empty "Error".
"""

from __future__ import annotations

from typing import Any

import pytest
import voluptuous as vol
import voluptuous_serialize
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.json import json_dumps
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.config_flow import ADVANCED_MENU_STEPS
from custom_components.alpha_ems_manager.const import (
    CONF_BATTERY_CHARGE_ENERGY_ENTITY,
    CONF_BATTERY_DISCHARGE_ENERGY_ENTITY,
    CONF_FRANK_ENTRY_ID,
    CONF_SOLCAST_ENTRY_ID,
    DOMAIN_FRANK,
    DOMAIN_SOLCAST,
)

from .test_config_flow import open_options

STEPS = (
    "battery",
    "grid",
    "solar",
    "ev",
    "ev_vehicle",
    "boiler",
    "airco",
    "heating",
    "supplier",
    "supplier_advanced",
    "supplier_terms",
    "supplier_terms_next",
    "economics",
    "emergency",
    "outage_priorities",
    "control_mode",
    "control",
    "control_targets",
    "dashboard_rebuild",
    "preferences",
    "advanced_menu",
    "advanced",
    "energy",
)

#: Steps that show a menu or redirect instead of a form of their own, or whose
#: confirmation (default off) returns to the menu instead of saving.
NAVIGATION_STEPS = frozenset(
    {"advanced_menu", "heating", "ev_vehicle", "dashboard_rebuild"}
)

#: Steps that hand over to another form: ``heating`` and ``ev_vehicle`` are
#: aliases of the boiler and EV pages, and ``supplier_terms`` falls back to the
#: supplier page while no supplier is chosen.
REDIRECTS = {
    "heating": ("boiler",),
    "ev_vehicle": ("ev",),
    "supplier_terms": ("supplier_terms", "supplier"),
    "supplier_terms_next": ("supplier_terms_next", "supplier"),
}

SHAPES = ("frank_none", "two_frank_unstored", "no_solcast")


async def _apply_shape(hass: HomeAssistant, entry: MockConfigEntry, shape: str) -> None:
    options = dict(entry.options)
    if shape == "frank_none":
        options[CONF_FRANK_ENTRY_ID] = None
    elif shape == "two_frank_unstored":
        options.pop(CONF_FRANK_ENTRY_ID, None)
        for i in range(2):
            MockConfigEntry(
                domain=DOMAIN_FRANK, title=f"Frank {i}", unique_id=f"frank-{i}"
            ).add_to_hass(hass)
    elif shape == "no_solcast":
        options[CONF_SOLCAST_ENTRY_ID] = None
        for solcast in hass.config_entries.async_entries(DOMAIN_SOLCAST):
            await hass.config_entries.async_remove(solcast.entry_id)
    hass.config_entries.async_update_entry(entry, options=options)


async def _open(hass: HomeAssistant, entry_id: str, step: str) -> dict[str, Any]:
    """Open ``step`` through the menu when it is offered there, else directly.

    Which pages the menu offers depends on the discovered categories; the
    sub-pages (supplier terms, statutory values, ...) are only reachable from
    another form, so those are entered through the flow manager's step handler.
    """
    manager = hass.config_entries.options
    result = await manager.async_init(entry_id)
    offered = list(result.get("menu_options", []))
    if step in offered or step in ADVANCED_MENU_STEPS:
        manager.async_abort(result["flow_id"])
        return await open_options(hass, entry_id, step)
    flow = manager._progress[result["flow_id"]]
    return await manager._async_handle_step(flow, step, None)


def _serialise(result: dict[str, Any]) -> list[dict[str, Any]]:
    fields = voluptuous_serialize.convert(
        result["data_schema"], custom_serializer=cv.custom_serializer
    )
    json_dumps(fields)
    return fields


def _defaults(fields: list[dict[str, Any]]) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    for field in fields:
        if "default" in field:
            value = field["default"]
        else:
            value = (field.get("description") or {}).get("suggested_value")
        # The frontend drops empty fields instead of submitting them.
        if value not in (None, ""):
            payload[field["name"]] = value
    return payload


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("step", STEPS)
async def test_every_options_step_serialises_and_accepts_its_defaults(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    frank_config_entry: MockConfigEntry,
    step: str,
    shape: str,
) -> None:
    await _apply_shape(hass, setup_integration, shape)
    result = await _open(hass, setup_integration.entry_id, step)

    if result["type"] is FlowResultType.MENU:
        # Menu-only step: it opens, and its options are plain strings.
        json_dumps(result["menu_options"])
        assert step in NAVIGATION_STEPS
        return
    assert result["type"] is FlowResultType.FORM, (step, result)
    assert result["step_id"] in REDIRECTS.get(step, (step,))
    fields = _serialise(result)

    if step in NAVIGATION_STEPS:
        return
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], _defaults(fields)
    )
    assert not result.get("errors"), (step, result.get("errors"))
    assert result["type"] in (
        FlowResultType.CREATE_ENTRY,
        FlowResultType.FORM,
        FlowResultType.MENU,
    )
    if result["type"] is FlowResultType.FORM:
        _serialise(result)


def test_valid_default_never_returns_undefined() -> None:
    from custom_components.alpha_ems_manager.config_flow import _valid_default

    options = [{"value": "a", "label": "A"}]
    assert _valid_default("a", options) == "a"
    for stale in (None, "gone"):
        result = _valid_default(stale, options)
        assert result is None
        assert result is not vol.UNDEFINED


@pytest.mark.parametrize(
    "stored", [None, "", "sensor.battery_counter_that_no_longer_exists"]
)
async def test_advanced_step_with_battery_counters_serialises_and_submits(
    hass: HomeAssistant, setup_integration: MockConfigEntry, stored: str | None
) -> None:
    """Stored None, a cleared entity and a vanished entity all serialise."""
    options = dict(setup_integration.options)
    options[CONF_BATTERY_CHARGE_ENERGY_ENTITY] = stored
    options[CONF_BATTERY_DISCHARGE_ENERGY_ENTITY] = stored
    hass.config_entries.async_update_entry(setup_integration, options=options)
    result = await _open(hass, setup_integration.entry_id, "advanced")
    assert result["type"] is FlowResultType.FORM
    names = {str(key) for key in result["data_schema"].schema}
    assert {
        CONF_BATTERY_CHARGE_ENERGY_ENTITY,
        CONF_BATTERY_DISCHARGE_ENERGY_ENTITY,
    } <= names
    fields = _serialise(result)
    assert vol.UNDEFINED not in [
        (f.get("description") or {}).get("suggested_value") for f in fields
    ]
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], _defaults(fields)
    )
    assert not result.get("errors"), result.get("errors")
    if result["type"] is FlowResultType.FORM:
        _serialise(result)


@pytest.mark.parametrize(
    ("month", "day"),
    [(None, None), (7, None), (4, 31), (2, 30), ("x", 1), (7, 1)],
)
async def test_advanced_step_netting_period_stored_shapes_serialise_and_submit(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    month: Any,
    day: Any,
) -> None:
    """Cleared (None), partial and stale (31 April) pairs still serialise."""
    options = dict(setup_integration.options)
    options["netting_period_start_month"] = month
    options["netting_period_start_day"] = day
    hass.config_entries.async_update_entry(setup_integration, options=options)
    result = await _open(hass, setup_integration.entry_id, "advanced")
    assert result["type"] is FlowResultType.FORM
    fields = _serialise(result)
    shown = {
        f["name"]: (f.get("description") or {}).get("suggested_value")
        for f in fields
        if f["name"].startswith("netting_period_start_")
    }
    assert set(shown) == {"netting_period_start_month", "netting_period_start_day"}
    assert vol.UNDEFINED not in shown.values()
    if (month, day) != (7, 1):
        assert shown == {
            "netting_period_start_month": None,
            "netting_period_start_day": None,
        }
    else:
        assert shown == {
            "netting_period_start_month": 7,
            "netting_period_start_day": 1,
        }
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], _defaults(fields)
    )
    assert not result.get("errors"), result.get("errors")
    if result["type"] is FlowResultType.FORM:
        _serialise(result)


@pytest.mark.parametrize(
    ("step", "key"),
    [
        ("emergency", "emergency_winter_start_month"),
        ("emergency", "emergency_winter_end_month"),
        ("advanced", "battery_throughput_cost_eur_per_kwh"),
        ("economics", "battery_warranty_cycles"),
        ("economics", "battery_expected_life_cycles"),
    ],
)
@pytest.mark.parametrize(
    "stored", [None, 0.5, "abc", "x", 5.0, 10**9, True, float("nan")]
)
async def test_wear_and_winter_fields_serialise_and_submit_with_odd_stored_values(
    hass: HomeAssistant, setup_integration: MockConfigEntry, step: str, key: str, stored
) -> None:
    """A stored None or stale value never breaks serialising or submitting."""
    if key.startswith("emergency_winter") and stored is not None:
        pytest.skip("month keys have their own sanitiser")
    if key == "battery_throughput_cost_eur_per_kwh" and stored == 0.5:
        pytest.skip("0.5 is inside the throughput cost bounds")
    options = dict(setup_integration.options)
    options[key] = stored
    hass.config_entries.async_update_entry(setup_integration, options=options)
    result = await _open(hass, setup_integration.entry_id, step)
    assert result["type"] is FlowResultType.FORM
    assert key in {str(k) for k in result["data_schema"].schema}
    fields = _serialise(result)
    shown = {f["name"]: f for f in fields}[key].get("description", {})
    assert shown.get("suggested_value") is None
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], _defaults(fields)
    )
    assert not result.get("errors"), result.get("errors")
    assert result["type"] is FlowResultType.CREATE_ENTRY


@pytest.mark.parametrize(
    ("step", "key", "valid"),
    [
        ("economics", "battery_warranty_cycles", 4000),
        ("economics", "battery_expected_life_cycles", 6000),
        ("advanced", "battery_throughput_cost_eur_per_kwh", 0.02),
    ],
)
async def test_valid_stored_numeric_value_is_prefilled_unchanged(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    step: str,
    key: str,
    valid: float,
) -> None:
    options = dict(setup_integration.options)
    options[key] = valid
    hass.config_entries.async_update_entry(setup_integration, options=options)
    result = await _open(hass, setup_integration.entry_id, step)
    fields = _serialise(result)
    assert {f["name"]: f for f in fields}[key]["description"][
        "suggested_value"
    ] == valid


def test_sane_numeric_never_returns_undefined() -> None:
    from custom_components.alpha_ems_manager.config_flow import _sane_numeric

    sane = _sane_numeric(lambda key, default=None: "bad")
    for key in ("battery_warranty_cycles", "battery_throughput_cost_eur_per_kwh"):
        assert sane(key, None) is None
        assert sane(key, 3) == 3
    assert sane("unbounded_key") == "bad"
    assert _sane_numeric(lambda k, d=None: 0.5)("battery_warranty_cycles") is None


@pytest.mark.parametrize(
    "stored",
    [
        None,
        {},
        {"phase_1": "sensor.test_l1", "phase_2": "sensor.test_l2"},
        {
            "phase_1": "sensor.test_l1",
            "phase_2": "sensor.test_l2",
            "phase_3": "sensor.test_l3",
        },
        "sensor.test_not_a_mapping",
    ],
)
async def test_outage_priorities_phase_voltage_fields_serialise_and_submit(
    hass: HomeAssistant, setup_integration: MockConfigEntry, stored: Any
) -> None:
    """The phase-voltage selectors serialise, pre-filled from the stored mapping."""
    options = dict(setup_integration.options)
    if stored is not None:
        options["outage_detect_phase_voltages"] = stored
    hass.config_entries.async_update_entry(setup_integration, options=options)
    result = await _open(hass, setup_integration.entry_id, "outage_priorities")
    assert result["type"] is FlowResultType.FORM
    fields = _serialise(result)
    by_name = {f["name"]: f for f in fields}
    for n in (1, 2, 3):
        field = by_name[f"outage_phase_voltage_{n}"]
        assert field["selector"]["entity"]["device_class"] == ["voltage"]
        assert field["selector"]["entity"]["domain"] == ["sensor"]
        assert not field.get("required")
        suggested = (field.get("description") or {}).get("suggested_value")
        if isinstance(stored, dict) and f"phase_{n}" in stored:
            assert suggested == stored[f"phase_{n}"]
        else:
            assert suggested is None
    payload = _defaults(fields)
    if isinstance(stored, dict) and len(stored) == 2:
        # A partial stored mapping is shown as is and refused on submit.
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], payload
        )
        assert result["errors"] == {"base": "phase_voltages_incomplete"}
        _serialise(result)
    else:
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], payload
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_economics_form_with_only_the_legacy_key_changes_no_stored_key(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Only the legacy life key is stored: the form shows it and saving adds nothing."""
    options = dict(setup_integration.options)
    options.pop("battery_expected_life_cycles", None)
    options["battery_warranty_cycles"] = 4000
    hass.config_entries.async_update_entry(setup_integration, options=options)
    result = await _open(hass, setup_integration.entry_id, "economics")
    fields = _serialise(result)
    by_name = {f["name"]: f for f in fields}
    assert by_name["battery_warranty_cycles"]["description"]["suggested_value"] == 4000
    before = dict(setup_integration.options)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], _defaults(fields)
    )
    assert not result.get("errors"), result.get("errors")
    assert result["type"] is FlowResultType.CREATE_ENTRY
    after = dict(setup_integration.options)
    assert after["battery_warranty_cycles"] == 4000
    assert after.get("battery_expected_life_cycles") == before.get(
        "battery_expected_life_cycles"
    )


@pytest.mark.parametrize("stored", [None, "sensor.p1_l1"])
async def test_economics_phase_sensor_fields_serialise_and_submit(
    hass: HomeAssistant, setup_integration: MockConfigEntry, stored
) -> None:
    """The three optional phase sensors serialise with a None or a stored value."""
    keys = [f"grid_phase_power_entity_l{n}" for n in (1, 2, 3)]
    options = dict(setup_integration.options)
    options.update(dict.fromkeys(keys, stored))
    hass.config_entries.async_update_entry(setup_integration, options=options)
    result = await _open(hass, setup_integration.entry_id, "economics")
    names = {str(k) for k in result["data_schema"].schema}
    assert set(keys) <= names
    assert {f"clear_{key}" for key in keys} <= names
    fields = _serialise(result)
    by_name = {f["name"]: f for f in fields}
    for key in keys:
        shown = by_name[key].get("description", {}).get("suggested_value")
        assert shown == stored
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], _defaults(fields)
    )
    assert not result.get("errors"), result.get("errors")
    assert result["type"] is FlowResultType.CREATE_ENTRY
