"""Options flow Advanced page: read-only learned values and their overrides."""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest
import voluptuous as vol
import voluptuous_serialize
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.json import json_dumps
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.config_flow import _LEARNED_OVERRIDE_KEYS
from custom_components.alpha_ems_manager.const import (
    CONF_BATTERY_EFFICIENCY_OVERRIDE,
    CONF_BOILER_KWH_DAY_OVERRIDE,
    CONF_DAILY_HOUSE_LOAD_ENTITY,
    CONF_EV_KWH_DAY_OVERRIDE,
    CONF_GRID_IMPORT_ENERGY_ENTITY,
    CONF_NETTING_BASELINE_DATE,
    CONF_NETTING_BASELINE_KWH,
    CONF_NETTING_PERIOD_START_DAY,
    CONF_NETTING_PERIOD_START_MONTH,
    CONF_NETTING_YTD_BALANCE_KWH,
)
from custom_components.alpha_ems_manager.ems.tariffs.netting_period import (
    resolve_period_start,
)
from custom_components.alpha_ems_manager.ems_bridge import (
    resolve_coordinator_efficiency,
)
from custom_components.alpha_ems_manager.setup_profile import set_profile_provider

from .test_config_flow import open_options


@pytest.fixture(autouse=True)
def _reset_profile():
    yield
    set_profile_provider(None)


def _learned(round_trip: float | None, confidence: float | None) -> SimpleNamespace:
    conf = {} if confidence is None else {"round_trip": confidence}
    return SimpleNamespace(round_trip=round_trip, confidence=conf, windows_valid=6)


async def test_advanced_page_has_only_optional_fields(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    assert result["type"] is FlowResultType.FORM
    schema = result["data_schema"].schema
    assert {str(k) for k in schema if not str(k).startswith("clear_")} == {
        *_LEARNED_OVERRIDE_KEYS,
        "grid_source_override",
        "pv_source_override",
        # Meters moved here from the grid page (see ADVANCED_KEYS).
        "daily_house_load_entity",
        "grid_import_energy_entity",
        "grid_export_energy_entity",
        "inverter_grid_import_energy_entity",
        "inverter_grid_export_energy_entity",
        "battery_charge_energy_entity",
        "battery_discharge_energy_entity",
        "minimum_trade_gain_eur",
        "min_charge_net_benefit_eur",
        "grid_charge_margin_eur_per_kwh",
        "battery_throughput_cost_eur_per_kwh",
        "battery_export_margin_eur_per_kwh",
        "battery_hold_threshold_eur_per_kwh",
        "export_uncertainty_cap_eur_per_kwh",
        "own_price_source_order",
        "entsoe_token",
        "price_retention_days",
        "probe_hub",
        "probe_unit",
        "probe_interval",
        "managed_backup_reserve",
        "inverter_guards_reserve",
        "hold_value_worthy",
        "hold_value_cumulative",
        "terminal_outlook_net_load",
        "terminal_daytype_shadow",
        "estimated_price_cap",
        "tolerate_role_gaps",
        "financial_hold_hysteresis",
        "grid_margin_single_count",
        "pv_charge_surplus_only",
        "release_last_slot_without_night_charge",
        "reserve_slot_requires_grid_charge",
        "holiday_period_day_type",
        "export_campaign_min_kwh",
        "write_budget_constraint",
        "planner_cap_rows_on_achievable_power",
        "quarter_handover_continues",
        "planned_action_follows_model",
        "quarter_start_same_tick",
        "serialize_control_writes",
        "boiler_draw_lp_consistent",
        "evening_hold_probe",
        "planner_variant_shadow",
        "regret_gap_tolerant_issued",
        "regret_issued_min_coverage",
        "learned_base_subtract_airco",
        "learning_skip_infeasible_plan_days",
        "learning_skip_external",
    }
    assert all(type(marker).__name__ == "Optional" for marker in schema)


async def test_overrides_live_only_on_the_advanced_page(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await open_options(hass, setup_integration.entry_id, "battery")
    keys = {str(k) for k in result["data_schema"].schema}
    assert not keys & set(_LEARNED_OVERRIDE_KEYS)


async def test_learned_value_is_a_placeholder_not_a_field(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    setup_integration.runtime_data.learned_battery = _learned(0.92, 0.8)
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    assert result["description_placeholders"]["learned_efficiency"] == (
        "92.0 % (confidence 80%)"
    )
    assert "learned_efficiency" not in {str(k) for k in result["data_schema"].schema}


async def test_not_learned_yet_placeholder(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    setup_integration.runtime_data.learned_battery = None
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    assert result["description_placeholders"]["learned_efficiency"] == (
        "not learned yet"
    )


async def test_override_is_saved_wins_and_reaches_the_config(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    coordinator = setup_integration.runtime_data
    coordinator.learned_battery = _learned(0.92, 0.9)
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_BATTERY_EFFICIENCY_OVERRIDE: 80.0}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options[CONF_BATTERY_EFFICIENCY_OVERRIDE] == 80.0
    config = setup_integration.runtime_data.config
    assert config.battery_efficiency_override_percent == 80.0
    resolution = resolve_coordinator_efficiency(setup_integration.runtime_data)
    assert resolution.source == "override"
    assert resolution.value_pct == 80.0


async def test_cleared_override_is_stored_as_none_and_learned_wins(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration,
        options={
            **setup_integration.options,
            CONF_BATTERY_EFFICIENCY_OVERRIDE: 80.0,
            CONF_BOILER_KWH_DAY_OVERRIDE: 5.0,
            CONF_EV_KWH_DAY_OVERRIDE: 7.0,
        },
    )
    await hass.async_block_till_done()
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            **{f"clear_{key}": True for key in _LEARNED_OVERRIDE_KEYS},
        },
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    for key in _LEARNED_OVERRIDE_KEYS:
        assert setup_integration.options[key] is None
    coordinator: Any = setup_integration.runtime_data
    assert coordinator.config.battery_efficiency_override_percent is None
    coordinator.learned_battery = _learned(0.92, 0.9)
    assert resolve_coordinator_efficiency(coordinator).source == "learned"


async def test_saving_advanced_keeps_unrelated_options(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration,
        options={**setup_integration.options, "unrelated_key": "keep"},
    )
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_EV_KWH_DAY_OVERRIDE: 6.0}
    )
    assert setup_integration.options["unrelated_key"] == "keep"
    assert setup_integration.options[CONF_EV_KWH_DAY_OVERRIDE] == 6.0


async def test_empty_advanced_submit_keeps_meters_and_overrides(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    stored = {
        CONF_BATTERY_EFFICIENCY_OVERRIDE: 80.0,
        CONF_EV_KWH_DAY_OVERRIDE: 7.0,
        CONF_DAILY_HOUSE_LOAD_ENTITY: "sensor.daily_load",
        CONF_GRID_IMPORT_ENERGY_ENTITY: "sensor.import",
        "unrelated_key": "keep",
    }
    hass.config_entries.async_update_entry(
        setup_integration, options={**setup_integration.options, **stored}
    )
    await hass.async_block_till_done()
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    for key, value in stored.items():
        assert setup_integration.options[key] == value


async def test_only_cleared_meter_is_cleared_when_other_field_present(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration,
        options={
            **setup_integration.options,
            CONF_DAILY_HOUSE_LOAD_ENTITY: "sensor.daily_load",
        },
    )
    await hass.async_block_till_done()
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            f"clear_{CONF_DAILY_HOUSE_LOAD_ENTITY}": True,
        },
    )
    assert setup_integration.options[CONF_DAILY_HOUSE_LOAD_ENTITY] is None


async def test_advanced_form_serialises_like_the_frontend(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    json_dumps(
        voluptuous_serialize.convert(
            result["data_schema"], custom_serializer=cv.custom_serializer
        )
    )
    defaults = {
        str(k): k.default()
        for k in result["data_schema"].schema
        if k.default is not vol.UNDEFINED
    }
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], defaults
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_export_margin_field_defaults_and_saves(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    from custom_components.alpha_ems_manager.const import (
        CONF_BATTERY_EXPORT_MARGIN_EUR_PER_KWH,
    )

    result = await open_options(hass, setup_integration.entry_id, "advanced")
    keys = {str(k): k for k in result["data_schema"].schema}
    marker = keys[CONF_BATTERY_EXPORT_MARGIN_EUR_PER_KWH]
    assert marker.description["suggested_value"] == 0.02
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_BATTERY_EXPORT_MARGIN_EUR_PER_KWH: 0.0}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options[CONF_BATTERY_EXPORT_MARGIN_EUR_PER_KWH] == 0.0


async def test_quarter_handover_field_defaults_on(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """D-0509: the form offers the option on when nothing is stored."""
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    schema = {str(k): k for k in result["data_schema"].schema}
    marker = schema["quarter_handover_continues"]
    # The field carries its default (the form pre-fills it), not a suggestion.
    assert marker.default() is True


async def test_quarter_handover_false_is_stored_and_reaches_the_config(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"quarter_handover_continues": False}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["quarter_handover_continues"] is False
    assert setup_integration.runtime_data.config.quarter_handover_continues is False


async def test_learned_base_subtract_airco_defaults_off_and_saves(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """#5136: a checkbox on the advanced page, default off, stored as a bool."""
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    schema = {str(k): k for k in result["data_schema"].schema}
    assert schema["learned_base_subtract_airco"].default() is False
    assert "learned_base_subtract_airco" not in setup_integration.options
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"learned_base_subtract_airco": True}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["learned_base_subtract_airco"] is True


async def test_netting_ytd_balance_is_saved_and_reaches_the_config(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_NETTING_YTD_BALANCE_KWH: 250.0}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options[CONF_NETTING_YTD_BALANCE_KWH] == 250.0
    assert setup_integration.runtime_data.config.netting_ytd_balance_kwh == 250.0


@pytest.mark.parametrize("bad", [-1.0, "abc", -0.01])
async def test_netting_ytd_balance_rejects_negative_and_non_numeric(
    hass: HomeAssistant, setup_integration: MockConfigEntry, bad: Any
) -> None:
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    with pytest.raises(vol.Invalid):
        await hass.config_entries.options.async_configure(
            result["flow_id"], {CONF_NETTING_YTD_BALANCE_KWH: bad}
        )
    assert CONF_NETTING_YTD_BALANCE_KWH not in setup_integration.options


async def test_netting_ytd_balance_absent_keeps_and_clear_unsets(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration,
        options={**setup_integration.options, CONF_NETTING_YTD_BALANCE_KWH: 250.0},
    )
    await hass.async_block_till_done()
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_EV_KWH_DAY_OVERRIDE: 6.0}
    )
    await hass.async_block_till_done()
    assert setup_integration.options[CONF_NETTING_YTD_BALANCE_KWH] == 250.0
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    await hass.config_entries.options.async_configure(
        result["flow_id"], {f"clear_{CONF_NETTING_YTD_BALANCE_KWH}": True}
    )
    await hass.async_block_till_done()
    assert setup_integration.options[CONF_NETTING_YTD_BALANCE_KWH] is None
    assert setup_integration.runtime_data.config.netting_ytd_balance_kwh is None


async def test_netting_ytd_balance_form_serialises_like_the_frontend(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration,
        options={**setup_integration.options, CONF_NETTING_YTD_BALANCE_KWH: 250.0},
    )
    await hass.async_block_till_done()
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    out = voluptuous_serialize.convert(
        result["data_schema"], custom_serializer=cv.custom_serializer
    )
    json_dumps(out)
    field = next(f for f in out if f["name"] == CONF_NETTING_YTD_BALANCE_KWH)
    assert field["description"]["suggested_value"] == 250.0
    assert f"clear_{CONF_NETTING_YTD_BALANCE_KWH}" in {f["name"] for f in out}


async def test_netting_period_start_round_trips_and_reaches_the_config(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    config = setup_integration.runtime_data.config
    assert resolve_period_start(
        config.netting_period_start_month, config.netting_period_start_day
    ) == (1, 1, "default_calendar_year")
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {CONF_NETTING_PERIOD_START_MONTH: 7, CONF_NETTING_PERIOD_START_DAY: 1},
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options[CONF_NETTING_PERIOD_START_MONTH] == 7
    assert setup_integration.options[CONF_NETTING_PERIOD_START_DAY] == 1
    config = setup_integration.runtime_data.config
    assert (config.netting_period_start_month, config.netting_period_start_day) == (
        7,
        1,
    )
    assert resolve_period_start(
        config.netting_period_start_month, config.netting_period_start_day
    ) == (7, 1, "option")
    assert setup_integration.runtime_data.ledger.period_start == (7, 1)
    # The saved value comes back as the suggestion of the reopened form.
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    out = voluptuous_serialize.convert(
        result["data_schema"], custom_serializer=cv.custom_serializer
    )
    month = next(f for f in out if f["name"] == CONF_NETTING_PERIOD_START_MONTH)
    assert month["description"]["suggested_value"] == 7


@pytest.mark.parametrize(
    ("month", "day"), [(2, 30), (2, 29), (13, 1), (4, 31), (0, 1), (1, 0)]
)
async def test_netting_period_start_rejects_invalid_dates(
    hass: HomeAssistant, setup_integration: MockConfigEntry, month: int, day: int
) -> None:
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    try:
        result = await hass.config_entries.options.async_configure(
            result["flow_id"],
            {
                CONF_NETTING_PERIOD_START_MONTH: month,
                CONF_NETTING_PERIOD_START_DAY: day,
            },
        )
    except vol.Invalid:
        # Out of the selector range: refused by the schema itself.
        assert month in (0, 13) or day == 0
    else:
        assert result["type"] is FlowResultType.FORM
        assert result["errors"] == {
            CONF_NETTING_PERIOD_START_DAY: "netting_period_invalid_date"
        }
    assert CONF_NETTING_PERIOD_START_MONTH not in setup_integration.options


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_netting_period_error_is_translated(lang: str) -> None:
    import json
    from pathlib import Path

    path = Path(__file__).parent.parent / "custom_components" / "alpha_ems_manager"
    data = json.loads((path / "translations" / f"{lang}.json").read_text())
    assert data["options"]["error"]["netting_period_invalid_date"].strip()


async def test_netting_period_start_partial_pair_is_unset_and_not_an_error(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_NETTING_PERIOD_START_MONTH: 7}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    config = setup_integration.runtime_data.config
    assert resolve_period_start(
        config.netting_period_start_month, config.netting_period_start_day
    ) == (1, 1, "default_calendar_year")


async def test_netting_period_start_clear_unsets_both(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration,
        options={
            **setup_integration.options,
            CONF_NETTING_PERIOD_START_MONTH: 7,
            CONF_NETTING_PERIOD_START_DAY: 1,
        },
    )
    await hass.async_block_till_done()
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            f"clear_{CONF_NETTING_PERIOD_START_MONTH}": True,
            f"clear_{CONF_NETTING_PERIOD_START_DAY}": True,
        },
    )
    await hass.async_block_till_done()
    assert setup_integration.options[CONF_NETTING_PERIOD_START_MONTH] is None
    assert setup_integration.options[CONF_NETTING_PERIOD_START_DAY] is None
    assert setup_integration.runtime_data.config.netting_period_start_month is None


async def test_netting_period_start_creates_no_issue_or_notification(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    from homeassistant.helpers import issue_registry as ir

    before = set(ir.async_get(hass).issues)
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    await hass.config_entries.options.async_configure(
        result["flow_id"],
        {CONF_NETTING_PERIOD_START_MONTH: 7, CONF_NETTING_PERIOD_START_DAY: 1},
    )
    await hass.async_block_till_done()
    assert set(ir.async_get(hass).issues) == before
    assert not hass.states.async_all("persistent_notification")


async def test_advanced_step_keeps_wear_floor_when_absent_and_on_redaction(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The stored wear floor survives a save without it and a redaction marker."""
    key = "battery_throughput_cost_eur_per_kwh"
    hass.config_entries.async_update_entry(
        setup_integration, options={**setup_integration.options, key: 0.037}
    )
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    flow = hass.config_entries.options._progress[result["flow_id"]]
    schema = result["data_schema"]
    unrelated = {CONF_NETTING_PERIOD_START_MONTH: 7}
    assert flow._merge_page(unrelated, schema)[key] == 0.037
    assert flow._merge_page({**unrelated, key: "**REDACTED**"}, schema)[key] == 0.037
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], unrelated
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][key] == 0.037
    assert "clear_" + key not in result["data"]


def _baseline_date(days_ago: int) -> str:
    from homeassistant.util import dt as dt_util

    return (dt_util.now().date() - timedelta(days=days_ago)).isoformat()


async def _serialise(hass: HomeAssistant, entry: MockConfigEntry) -> list[dict]:
    result = await open_options(hass, entry.entry_id, "advanced")
    out = voluptuous_serialize.convert(
        result["data_schema"], custom_serializer=cv.custom_serializer
    )
    json_dumps(out)
    return out


@pytest.mark.parametrize(
    "stored",
    [
        {},
        {CONF_NETTING_BASELINE_KWH: 12.5, CONF_NETTING_BASELINE_DATE: "2026-12-01"},
        {CONF_NETTING_BASELINE_KWH: None, CONF_NETTING_BASELINE_DATE: None},
    ],
)
async def test_advanced_page_serialises_with_baseline(
    hass: HomeAssistant, setup_integration: MockConfigEntry, stored: dict
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration, options={**setup_integration.options, **stored}
    )
    await hass.async_block_till_done()
    out = await _serialise(hass, setup_integration)
    names = [f["name"] for f in out]
    kwh, date_ = CONF_NETTING_BASELINE_KWH, CONF_NETTING_BASELINE_DATE
    assert names.index(CONF_NETTING_YTD_BALANCE_KWH) < names.index(kwh)
    assert names.index(kwh) + 1 == names.index(date_)
    assert f"clear_{kwh}" in names and f"clear_{date_}" in names
    field = next(f for f in out if f["name"] == kwh)
    assert field["description"]["suggested_value"] == stored.get(kwh)
    # The serialised defaults submit without an error.
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY


@pytest.mark.parametrize(
    ("days_ago", "error"),
    [
        (-3, "netting_baseline_future_date"),
        (4000, "netting_baseline_before_period"),
    ],
)
async def test_baseline_invalid_date_error(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    days_ago: int | str,
    error: str,
) -> None:
    value = days_ago if isinstance(days_ago, str) else _baseline_date(days_ago)
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {CONF_NETTING_BASELINE_KWH: 10.0, CONF_NETTING_BASELINE_DATE: value},
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_NETTING_BASELINE_DATE: error}
    assert CONF_NETTING_BASELINE_DATE not in setup_integration.options


async def test_baseline_unparsable_date_is_rejected(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    with pytest.raises(InvalidData):
        await hass.config_entries.options.async_configure(
            result["flow_id"],
            {CONF_NETTING_BASELINE_KWH: 10.0, CONF_NETTING_BASELINE_DATE: "nope"},
        )
    assert CONF_NETTING_BASELINE_DATE not in setup_integration.options


@pytest.mark.parametrize(
    "submit",
    [
        {CONF_NETTING_BASELINE_KWH: 10.0},
        {CONF_NETTING_BASELINE_DATE: "2026-12-01"},
    ],
)
async def test_baseline_requires_both_fields(
    hass: HomeAssistant, setup_integration: MockConfigEntry, submit: dict
) -> None:
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], submit
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {
        CONF_NETTING_BASELINE_KWH: "netting_baseline_incomplete"
    }


async def test_baseline_valid_values_are_saved(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    day = _baseline_date(0)
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {CONF_NETTING_BASELINE_KWH: 10.0, CONF_NETTING_BASELINE_DATE: day},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options[CONF_NETTING_BASELINE_KWH] == 10.0
    assert setup_integration.options[CONF_NETTING_BASELINE_DATE] == day


async def test_baseline_clear_stores_none(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration,
        options={
            **setup_integration.options,
            CONF_NETTING_BASELINE_KWH: 10.0,
            CONF_NETTING_BASELINE_DATE: _baseline_date(0),
        },
    )
    await hass.async_block_till_done()
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            f"clear_{CONF_NETTING_BASELINE_KWH}": True,
            f"clear_{CONF_NETTING_BASELINE_DATE}": True,
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options[CONF_NETTING_BASELINE_KWH] is None
    assert setup_integration.options[CONF_NETTING_BASELINE_DATE] is None
    # Stored None round-trips through the serialised form.
    out = await _serialise(hass, setup_integration)
    assert f"clear_{CONF_NETTING_BASELINE_KWH}" in {f["name"] for f in out}


async def test_baseline_clearing_only_one_field_is_an_error(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration,
        options={
            **setup_integration.options,
            CONF_NETTING_BASELINE_KWH: 10.0,
            CONF_NETTING_BASELINE_DATE: _baseline_date(0),
        },
    )
    await hass.async_block_till_done()
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {f"clear_{CONF_NETTING_BASELINE_DATE}": True}
    )
    assert result["errors"] == {
        CONF_NETTING_BASELINE_KWH: "netting_baseline_incomplete"
    }


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_baseline_errors_are_translated(lang: str) -> None:
    import json
    from pathlib import Path

    path = Path(__file__).parent.parent / "custom_components" / "alpha_ems_manager"
    data = json.loads((path / "translations" / f"{lang}.json").read_text())
    for key in (
        "netting_baseline_invalid_date",
        "netting_baseline_future_date",
        "netting_baseline_before_period",
        "netting_baseline_incomplete",
    ):
        assert data["options"]["error"][key].strip()


async def test_planned_action_follows_model_defaults_off_and_is_stored(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """#4797: the field is offered off; on is stored and reaches the config."""
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    schema = {str(k): k for k in result["data_schema"].schema}
    assert schema["planned_action_follows_model"].default() is False
    assert setup_integration.runtime_data.config.planned_action_follows_model is False
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"planned_action_follows_model": True}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["planned_action_follows_model"] is True
    assert setup_integration.runtime_data.config.planned_action_follows_model is True


async def test_export_campaign_min_default_equals_runtime_default(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """#5171: the frozen form default is the runtime default (off)."""
    from custom_components.alpha_ems_manager.const import (
        CONF_EXPORT_CAMPAIGN_MIN_KWH,
        DEFAULT_EXPORT_CAMPAIGN_MIN_KWH,
    )

    result = await open_options(hass, setup_integration.entry_id, "advanced")
    marker = {str(k): k for k in result["data_schema"].schema}[
        CONF_EXPORT_CAMPAIGN_MIN_KWH
    ]
    assert marker.default() == DEFAULT_EXPORT_CAMPAIGN_MIN_KWH == 0.0
    json_dumps(
        voluptuous_serialize.convert(
            result["data_schema"], custom_serializer=cv.custom_serializer
        )
    )
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    await hass.async_block_till_done()
    assert setup_integration.options[CONF_EXPORT_CAMPAIGN_MIN_KWH] == 0.0
    assert setup_integration.runtime_data.config.export_campaign_min_kwh == 0.0


async def test_export_campaign_min_is_saved_and_reaches_the_config(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"export_campaign_min_kwh": 0.3}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["export_campaign_min_kwh"] == 0.3
    assert setup_integration.runtime_data.config.export_campaign_min_kwh == 0.3


async def test_learning_skip_infeasible_plan_days_defaults_off_and_saves(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """#5200: a checkbox on the advanced page, default off, stored as a bool."""
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    schema = {str(k): k for k in result["data_schema"].schema}
    assert schema["learning_skip_infeasible_plan_days"].default() is False
    assert "learning_skip_infeasible_plan_days" not in setup_integration.options
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"learning_skip_infeasible_plan_days": True}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["learning_skip_infeasible_plan_days"] is True


async def test_learning_skip_external_defaults_off_and_saves(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """#5243: a checkbox on the advanced page, default off, stored as a bool."""
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    schema = {str(k): k for k in result["data_schema"].schema}
    assert schema["learning_skip_external"].default() is False
    assert "learning_skip_external" not in setup_integration.options
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"learning_skip_external": True}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["learning_skip_external"] is True
