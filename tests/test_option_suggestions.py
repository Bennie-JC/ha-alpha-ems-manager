"""Tests for the discovery-based option suggestions."""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.const import (
    CONF_BATTERY_CAPACITY_KWH,
    CONF_BATTERY_MAX_CHARGE_KW,
    CONF_BATTERY_MAX_DISCHARGE_KW,
    CONF_BATTERY_POWER_ENTITY,
    CONF_BATTERY_POWER_SIGN,
    CONF_BATTERY_SOC_ENTITY,
    CONF_DAILY_HOUSE_LOAD_ENTITY,
    CONF_GRID_EXPORT_ENERGY_ENTITY,
    CONF_GRID_POWER_ENTITY,
    CONF_GRID_POWER_SIGN,
    CONF_HOUSE_LOAD_ENTITY,
    CONF_PV_POWER_ENTITY,
)
from custom_components.alpha_ems_manager.ems.discovery.confidence import (
    Confidence,
    Source,
    discovered,
)
from custom_components.alpha_ems_manager.ems.discovery.profile import (
    BatteryInfo,
    GridMeterInfo,
    HouseLoadInfo,
    InstallationProfile,
    PvInfo,
)
from custom_components.alpha_ems_manager.option_suggestions import (
    async_read_history,
    sign_history_entities,
    suggest_battery_options,
    suggest_grid_energy_options,
    suggest_signs,
    suggest_source_options,
)

from .test_config_flow import open_options

SRC = Source("test", "battery.synthetic")


def _d(value: float, conf: Confidence = Confidence.CERTAIN, **kw: Any):
    return discovered(value, conf, SRC, **kw)


def _profile(*batteries: BatteryInfo) -> InstallationProfile:
    return InstallationProfile(batteries=batteries)


FULL = BatteryInfo(
    ref="b1",
    capacity_kwh_net=_d(10.0),
    max_charge_kw=_d(5.0),
    max_discharge_kw=_d(4.0),
)


def test_full_profile_is_suggested() -> None:
    assert suggest_battery_options(_profile(FULL), {}, {}) == {
        CONF_BATTERY_CAPACITY_KWH: 10.0,
        CONF_BATTERY_MAX_CHARGE_KW: 5.0,
        CONF_BATTERY_MAX_DISCHARGE_KW: 4.0,
    }


def test_partial_profile_suggests_only_found_values() -> None:
    battery = BatteryInfo(ref="b1", capacity_kwh_net=_d(7.0))
    assert suggest_battery_options(_profile(battery), {}, {}) == {
        CONF_BATTERY_CAPACITY_KWH: 7.0
    }


def test_nothing_found_gives_nothing() -> None:
    assert suggest_battery_options(InstallationProfile(), {}, {}) == {}
    assert suggest_battery_options(None, {}, {}) == {}


def test_stored_values_and_explicit_none_win() -> None:
    result = suggest_battery_options(
        _profile(FULL),
        {CONF_BATTERY_CAPACITY_KWH: None},
        {CONF_BATTERY_MAX_CHARGE_KW: 3.0},
    )
    assert result == {CONF_BATTERY_MAX_DISCHARGE_KW: 4.0}


def test_only_auto_accepted_values_are_suggested() -> None:
    battery = BatteryInfo(
        ref="b1",
        capacity_kwh_net=_d(10.0, needs_confirmation=True),
        max_charge_kw=_d(5.0, Confidence.LIKELY, safety_critical=True),
        max_discharge_kw=_d(4.0, Confidence.LIKELY),
    )
    assert suggest_battery_options(_profile(battery), {}, {}) == {
        CONF_BATTERY_MAX_DISCHARGE_KW: 4.0
    }


def test_zero_systems_give_nothing() -> None:
    assert suggest_battery_options(_profile(), {}, {}) == {}


def test_one_system_is_suggested_from_that_system() -> None:
    battery = BatteryInfo(ref="b1", capacity_kwh_net=_d(5.0), soc_entity=_d("sensor.a"))
    assert suggest_battery_options(_profile(battery), {}, {}) == {
        CONF_BATTERY_CAPACITY_KWH: 5.0
    }


def test_two_systems_are_never_summed() -> None:
    second = BatteryInfo(ref="b2", capacity_kwh_net=_d(5.0))
    assert suggest_battery_options(_profile(FULL, second), {}, {}) == {}


def test_unconfirmed_system_does_not_count_as_accepted() -> None:
    unsure = BatteryInfo(
        ref="b2",
        capacity_kwh_net=_d(5.0),
        soc_entity=_d("sensor.b", Confidence.UNCERTAIN, needs_confirmation=True),
    )
    assert suggest_battery_options(_profile(unsure), {}, {}) == {}
    assert suggest_battery_options(_profile(FULL, unsure), {}, {}) == {
        CONF_BATTERY_CAPACITY_KWH: 10.0,
        CONF_BATTERY_MAX_CHARGE_KW: 5.0,
        CONF_BATTERY_MAX_DISCHARGE_KW: 4.0,
    }


CLASSIFY = "custom_components.alpha_ems_manager.ems.discovery.classify.run_classifiers"


def _never_stored(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Drop the hardware keys the shared fixture stores, as on an upgraded install."""
    keys = (
        CONF_BATTERY_CAPACITY_KWH,
        CONF_BATTERY_MAX_CHARGE_KW,
        CONF_BATTERY_MAX_DISCHARGE_KW,
    )
    hass.config_entries.async_update_entry(
        entry,
        data={k: v for k, v in entry.data.items() if k not in keys},
        options={k: v for k, v in entry.options.items() if k not in keys},
    )


def _fields(result: dict[str, Any]) -> dict[str, Any]:
    return {
        str(m): (m.description or {}).get("suggested_value")
        for m in result["data_schema"].schema
    }


async def test_form_shows_suggestions_and_writes_nothing(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    entry = setup_integration
    _never_stored(hass, entry)
    before = dict(entry.options)
    with patch(CLASSIFY, return_value=_profile(FULL)):
        result = await open_options(hass, entry.entry_id, "battery")
    fields = _fields(result)
    assert fields[CONF_BATTERY_CAPACITY_KWH] == 10.0
    assert fields[CONF_BATTERY_MAX_CHARGE_KW] == 5.0
    assert fields[CONF_BATTERY_MAX_DISCHARGE_KW] == 4.0
    assert dict(entry.options) == before


async def test_stored_none_is_not_overridden_in_the_form(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    entry = setup_integration
    _never_stored(hass, entry)
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_BATTERY_CAPACITY_KWH: None}
    )
    with patch(CLASSIFY, return_value=_profile(FULL)):
        result = await open_options(hass, entry.entry_id, "battery")
    fields = _fields(result)
    assert fields[CONF_BATTERY_CAPACITY_KWH] is None
    assert fields[CONF_BATTERY_MAX_CHARGE_KW] == 5.0


async def test_discovery_failure_renders_form_without_suggestions(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    _never_stored(hass, setup_integration)
    with patch(CLASSIFY, side_effect=RuntimeError("boom")):
        result = await open_options(hass, setup_integration.entry_id, "battery")
    assert result["type"] is FlowResultType.FORM
    fields = _fields(result)
    assert fields[CONF_BATTERY_CAPACITY_KWH] is None
    assert fields[CONF_BATTERY_MAX_CHARGE_KW] is None


async def test_stored_value_in_entry_data_beats_the_suggestion(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    _never_stored(hass, setup_integration)
    hass.config_entries.async_update_entry(
        setup_integration,
        data={**setup_integration.data, CONF_BATTERY_MAX_CHARGE_KW: 3.0},
    )
    with patch(CLASSIFY, return_value=_profile(FULL)):
        result = await open_options(hass, setup_integration.entry_id, "battery")
    assert _fields(result)[CONF_BATTERY_MAX_CHARGE_KW] == 3.0


# --- power sign suggestions -------------------------------------------------

BAT_P, BAT_SOC = "sensor.bat_power", "sensor.bat_soc"
GRID_P, PV_P, LOAD_P = "sensor.grid", "sensor.pv", "sensor.load"
ENTITIES = {
    CONF_BATTERY_POWER_ENTITY: BAT_P,
    CONF_BATTERY_SOC_ENTITY: BAT_SOC,
    CONF_GRID_POWER_ENTITY: GRID_P,
    CONF_PV_POWER_ENTITY: PV_P,
    CONF_HOUSE_LOAD_ENTITY: LOAD_P,
}


def _battery_history(sign: float, peak: float = 3000.0) -> dict:
    """Alternating charge/discharge blocks; SoC follows the real direction."""
    power, soc, level = [], [], 50.0
    for i in range(60):
        real = peak if (i // 10) % 2 == 0 else -peak  # real charge when positive
        t = i * 60.0
        power.append((t, real * sign))
        soc.append((t, level))
        level += 0.02 * (1 if real > 0 else -1) * (abs(real) / 3000.0 or 1)
    return {BAT_P: ("W", power), BAT_SOC: (None, soc)}


def _grid_history(import_sign: float) -> dict:
    """PV surplus swings; real export is positive surplus."""
    pv, load, grid = [], [], []
    for i in range(60):
        t = i * 60.0
        surplus = 2000.0 * (1 if (i // 10) % 2 == 0 else -1)
        pv.append((t, 2500.0 if surplus > 0 else 500.0))
        load.append((t, 500.0 if surplus > 0 else 2500.0))
        grid.append((t, -surplus * import_sign))
    return {GRID_P: ("W", grid), PV_P: ("W", pv), LOAD_P: ("W", load)}


def test_battery_charging_positive_is_suggested() -> None:
    found = suggest_signs(None, ENTITIES, {}, _battery_history(1.0))
    assert [(s.key, s.value, s.basis) for s in found] == [
        (CONF_BATTERY_POWER_SIGN, "positive_is_charge", "history")
    ]


def test_battery_charging_negative_is_suggested() -> None:
    found = suggest_signs(None, ENTITIES, {}, _battery_history(-1.0))
    assert [s.value for s in found] == ["negative_is_charge"]


def test_idle_battery_gives_no_suggestion() -> None:
    assert suggest_signs(None, ENTITIES, {}, _battery_history(1.0, peak=20.0)) == []


def test_missing_history_gives_no_suggestion() -> None:
    assert suggest_signs(None, ENTITIES, {}, {}) == []
    history = _battery_history(1.0)
    del history[BAT_SOC]
    assert suggest_signs(None, ENTITIES, {}, history) == []


def test_grid_sign_comes_from_history() -> None:
    found = suggest_signs(None, ENTITIES, {}, _grid_history(1.0))
    assert [(s.key, s.value) for s in found] == [
        (CONF_GRID_POWER_SIGN, "positive_is_import")
    ]
    found = suggest_signs(None, ENTITIES, {}, _grid_history(-1.0))
    assert [s.value for s in found] == ["negative_is_import"]


def test_accepted_discovered_grid_sign_is_suggested() -> None:
    meter = GridMeterInfo(ref="g", sign_convention=_d("export_positive"))
    found = suggest_signs(InstallationProfile(grid_meter=meter), ENTITIES, {}, {})
    assert [(s.value, s.basis) for s in found] == [("negative_is_import", "discovery")]


def test_uncertain_discovered_grid_sign_is_not_suggested() -> None:
    meter = GridMeterInfo(
        ref="g",
        sign_convention=_d(
            "export_positive",
            Confidence.UNCERTAIN,
            safety_critical=True,
            needs_confirmation=True,
        ),
    )
    assert suggest_signs(InstallationProfile(grid_meter=meter), ENTITIES, {}, {}) == []


def test_a_stored_sign_is_never_suggested() -> None:
    history = {**_battery_history(1.0), **_grid_history(1.0)}
    stored = {CONF_BATTERY_POWER_SIGN: "negative_is_charge"}
    found = suggest_signs(
        None, {**ENTITIES, **stored}, {CONF_GRID_POWER_SIGN: "x"}, history
    )
    assert found == []


def test_history_entities_are_the_configured_ones() -> None:
    assert set(sign_history_entities(ENTITIES, {})) == set(ENTITIES.values())
    assert sign_history_entities({}, {}) == ()


async def test_history_without_recorder_is_empty(hass: HomeAssistant) -> None:
    if "recorder" in hass.config.components:
        hass.config.components.remove("recorder")
    assert await async_read_history(hass, [BAT_P]) == {}


async def test_history_read_runs_in_the_recorder_executor(
    hass: HomeAssistant,
) -> None:
    hass.config.components.add("recorder")
    calls: list[Any] = []

    class _Instance:
        async def async_add_executor_job(self, func, *args):
            calls.append(func.__name__)
            return {BAT_P: ("W", [(0.0, 1.0)])}

    with patch(
        "homeassistant.components.recorder.get_instance", return_value=_Instance()
    ):
        result = await async_read_history(hass, [BAT_P])
    assert calls == ["_read_history_sync"]
    assert result == {BAT_P: ("W", [(0.0, 1.0)])}


def _sign_free_entry(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    data = {
        k: v
        for k, v in entry.data.items()
        if k not in (CONF_BATTERY_POWER_SIGN, CONF_GRID_POWER_SIGN)
    }
    hass.config_entries.async_update_entry(entry, data=data)


async def _hint(hass: HomeAssistant, entry: MockConfigEntry, page: str, reader) -> str:
    with patch(
        "custom_components.alpha_ems_manager.option_suggestions.async_read_history",
        reader,
    ):
        result = await open_options(hass, entry.entry_id, page)
    assert result["type"] is FlowResultType.FORM
    return result["description_placeholders"]["sign_hint"]


async def test_flow_shows_the_battery_hint_without_writing(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    entry = setup_integration
    _sign_free_entry(hass, entry)
    raw = _battery_history(1.0)
    history = {
        entry.data[CONF_BATTERY_POWER_ENTITY]: raw[BAT_P],
        entry.data[CONF_BATTERY_SOC_ENTITY]: raw[BAT_SOC],
    }

    async def reader(hass_, ids):
        return history

    hint = await _hint(hass, entry, "battery", reader)
    assert "positive battery power means charging" in hint
    assert CONF_BATTERY_POWER_SIGN not in entry.options


async def test_flow_hint_is_empty_when_the_recorder_fails(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    _sign_free_entry(hass, setup_integration)

    async def reader(hass_, ids):
        raise RuntimeError("recorder down")

    assert await _hint(hass, setup_integration, "battery", reader) == ""
    assert await _hint(hass, setup_integration, "grid", reader) == ""


async def test_flow_hint_is_empty_without_history_or_with_stored_sign(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    async def empty(hass_, ids):
        return {}

    assert await _hint(hass, setup_integration, "battery", empty) == ""

    async def full(hass_, ids):
        return _battery_history(1.0)

    # The fixture entry still stores its sign, which always wins.
    assert await _hint(hass, setup_integration, "battery", full) == ""


async def test_flow_loads_both_pages_without_the_recorder(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    if "recorder" in hass.config.components:
        hass.config.components.remove("recorder")
    _sign_free_entry(hass, setup_integration)
    for page in ("battery", "grid"):
        result = await open_options(hass, setup_integration.entry_id, page)
        assert result["type"] is FlowResultType.FORM
        assert result["description_placeholders"]["sign_hint"] == ""


# --- grid export meter and daily house-load total ---------------------------

EXPORT_E, DAILY_E = "sensor.grid_export_kwh", "sensor.house_daily_kwh"


def _grid_profile(confirm: bool = False) -> InstallationProfile:
    return InstallationProfile(
        grid_meter=GridMeterInfo(
            ref="g", export_energy_entity=_d(EXPORT_E, needs_confirmation=confirm)
        ),
        house_load=HouseLoadInfo(
            daily_energy_entity=_d(DAILY_E, needs_confirmation=confirm)
        ),
    )


def test_grid_energy_entities_are_suggested() -> None:
    assert suggest_grid_energy_options(_grid_profile(), {}, {}) == {
        CONF_GRID_EXPORT_ENERGY_ENTITY: EXPORT_E,
        CONF_DAILY_HOUSE_LOAD_ENTITY: DAILY_E,
    }


def test_grid_energy_stored_value_or_none_wins() -> None:
    result = suggest_grid_energy_options(
        _grid_profile(),
        {CONF_GRID_EXPORT_ENERGY_ENTITY: None},
        {CONF_DAILY_HOUSE_LOAD_ENTITY: "sensor.mine"},
    )
    assert result == {}


def test_grid_energy_needs_accepted_values_and_a_profile() -> None:
    assert suggest_grid_energy_options(None, {}, {}) == {}
    assert suggest_grid_energy_options(_grid_profile(True), {}, {}) == {}
    assert suggest_grid_energy_options(InstallationProfile(), {}, {}) == {}


def _drop_grid_keys(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    keys = (CONF_GRID_EXPORT_ENERGY_ENTITY, CONF_DAILY_HOUSE_LOAD_ENTITY)
    hass.config_entries.async_update_entry(
        entry,
        data={k: v for k, v in entry.data.items() if k not in keys},
        options={k: v for k, v in entry.options.items() if k not in keys},
    )


async def test_advanced_meters_form_suggests_and_writes_nothing(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    entry = setup_integration
    _drop_grid_keys(hass, entry)
    before = dict(entry.options)
    with patch(CLASSIFY, return_value=_grid_profile()):
        result = await open_options(hass, entry.entry_id, "advanced")
    fields = _fields(result)
    assert fields[CONF_GRID_EXPORT_ENERGY_ENTITY] == EXPORT_E
    assert fields[CONF_DAILY_HOUSE_LOAD_ENTITY] == DAILY_E
    assert dict(entry.options) == before


async def test_advanced_meters_form_stored_none_and_value_are_not_overridden(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    entry = setup_integration
    _drop_grid_keys(hass, entry)
    hass.config_entries.async_update_entry(
        entry,
        options={
            **entry.options,
            CONF_GRID_EXPORT_ENERGY_ENTITY: None,
            CONF_DAILY_HOUSE_LOAD_ENTITY: "sensor.mine",
        },
    )
    with patch(CLASSIFY, return_value=_grid_profile()):
        result = await open_options(hass, entry.entry_id, "advanced")
    fields = _fields(result)
    assert fields[CONF_GRID_EXPORT_ENERGY_ENTITY] is None
    assert fields[CONF_DAILY_HOUSE_LOAD_ENTITY] == "sensor.mine"


async def test_advanced_meters_form_survives_a_discovery_failure(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    _drop_grid_keys(hass, setup_integration)
    with patch(CLASSIFY, side_effect=RuntimeError("boom")):
        result = await open_options(hass, setup_integration.entry_id, "advanced")
    assert result["type"] is FlowResultType.FORM
    assert _fields(result)[CONF_GRID_EXPORT_ENERGY_ENTITY] is None


# --- battery, PV, grid and house-load source sensors -------------------------

SOC_E, BPOW_E = "sensor.alpha_soc", "sensor.alpha_battery_power"
PV_E, GRID_E, LOAD_E = "sensor.alpha_pv_power", "sensor.p1_power", "sensor.house_w"
ALL_SOURCES = {
    CONF_BATTERY_SOC_ENTITY: SOC_E,
    CONF_BATTERY_POWER_ENTITY: BPOW_E,
    CONF_PV_POWER_ENTITY: PV_E,
    CONF_GRID_POWER_ENTITY: GRID_E,
    CONF_HOUSE_LOAD_ENTITY: LOAD_E,
}


def _source_profile(conf: Confidence = Confidence.CERTAIN) -> InstallationProfile:
    return InstallationProfile(
        batteries=(
            BatteryInfo(
                ref="b", soc_entity=_d(SOC_E, conf), power_entity=_d(BPOW_E, conf)
            ),
        ),
        pv=(PvInfo(ref="p", power_entity=_d(PV_E, conf)),),
        grid_meter=GridMeterInfo(ref="g", power_entity=_d(GRID_E, conf)),
        house_load=HouseLoadInfo(power_entity=_d(LOAD_E, conf)),
    )


def test_source_entities_are_suggested() -> None:
    assert suggest_source_options(_source_profile(), {}, {}) == ALL_SOURCES


def test_source_stored_value_or_none_wins() -> None:
    result = suggest_source_options(
        _source_profile(),
        {CONF_PV_POWER_ENTITY: None, CONF_GRID_POWER_ENTITY: "sensor.mine"},
        {CONF_BATTERY_SOC_ENTITY: "sensor.old"},
    )
    assert result == {
        CONF_BATTERY_POWER_ENTITY: BPOW_E,
        CONF_HOUSE_LOAD_ENTITY: LOAD_E,
    }


def test_source_lowest_confidence_and_unconfirmed_are_skipped() -> None:
    assert suggest_source_options(_source_profile(Confidence.UNCERTAIN), {}, {}) == {}
    likely = suggest_source_options(_source_profile(Confidence.LIKELY), {}, {})
    assert likely == ALL_SOURCES
    unconfirmed = InstallationProfile(
        grid_meter=GridMeterInfo(
            ref="g", power_entity=_d(GRID_E, needs_confirmation=True)
        )
    )
    assert suggest_source_options(unconfirmed, {}, {}) == {}


def test_source_no_profile_gives_nothing() -> None:
    assert suggest_source_options(None, {}, {}) == {}
    assert suggest_source_options(InstallationProfile(), {}, {}) == {}


def _drop_source_keys(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    keys = tuple(ALL_SOURCES)
    hass.config_entries.async_update_entry(
        entry,
        data={k: v for k, v in entry.data.items() if k not in keys},
        options={k: v for k, v in entry.options.items() if k not in keys},
    )


async def test_source_pages_suggest_and_write_nothing(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    entry = setup_integration
    _drop_source_keys(hass, entry)
    before = dict(entry.options)
    with patch(CLASSIFY, return_value=_source_profile()):
        pages = {
            p: _fields(await open_options(hass, entry.entry_id, p))
            for p in ("grid", "solar", "battery")
        }
    assert pages["grid"][CONF_GRID_POWER_ENTITY] == GRID_E
    assert pages["grid"][CONF_HOUSE_LOAD_ENTITY] == LOAD_E
    assert pages["solar"][CONF_PV_POWER_ENTITY] == PV_E
    assert pages["battery"][CONF_BATTERY_SOC_ENTITY] == SOC_E
    assert pages["battery"][CONF_BATTERY_POWER_ENTITY] == BPOW_E
    assert dict(entry.options) == before


async def test_source_page_stored_none_is_not_overridden(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    entry = setup_integration
    _drop_source_keys(hass, entry)
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_PV_POWER_ENTITY: None}
    )
    with patch(CLASSIFY, return_value=_source_profile()):
        result = await open_options(hass, entry.entry_id, "solar")
    assert _fields(result)[CONF_PV_POWER_ENTITY] is None


async def test_source_page_submitted_value_beats_suggestion(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    entry = setup_integration
    _drop_source_keys(hass, entry)
    hass.states.async_set(
        "sensor.mine_w", "5", {"unit_of_measurement": "W", "device_class": "power"}
    )
    with patch(CLASSIFY, return_value=_source_profile()):
        result = await open_options(hass, entry.entry_id, "solar")
        result = await hass.config_entries.options.async_configure(
            result["flow_id"],
            {
                "has_pv": True,
                CONF_PV_POWER_ENTITY: "sensor.mine_w",
                "use_pv_forecast": False,
            },
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_PV_POWER_ENTITY] == "sensor.mine_w"


async def test_source_pages_survive_a_discovery_failure(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    _drop_source_keys(hass, setup_integration)
    with patch(CLASSIFY, side_effect=RuntimeError("boom")):
        for page in ("grid", "solar", "battery"):
            result = await open_options(hass, setup_integration.entry_id, page)
            assert result["type"] is FlowResultType.FORM
    assert _fields(result)[CONF_BATTERY_SOC_ENTITY] is None


# --- market price, EV, charger, boiler and airco read sources --------------

from dataclasses import replace  # noqa: E402

from custom_components.alpha_ems_manager.const import (  # noqa: E402
    CONF_EV_POWER_ENTITY,
)
from custom_components.alpha_ems_manager.ems.discovery.classify import (  # noqa: E402
    run_classifiers,
)
from custom_components.alpha_ems_manager.ems.ev.const import (  # noqa: E402
    CONF_EV_SOC_ENTITY,
    CONF_EV_STATE_ENTITY,
)
from custom_components.alpha_ems_manager.option_suggestions import (  # noqa: E402
    SUGGEST_AIRCO_ENTITY,
    SUGGEST_AIRCO_POWER,
    SUGGEST_BOILER_ENTITY,
    SUGGEST_BOILER_POWER,
    suggest_ev_fallback_options,
    suggest_ev_read_options,
    suggest_price_source,
    suggest_thermal_sources,
)
from tests.ems.discovery.scenarios.builders import (  # noqa: E402
    SYNTHETIC_MARKET_PRICE_EV_SNAPSHOT,
)


def _synthetic():
    return run_classifiers(SYNTHETIC_MARKET_PRICE_EV_SNAPSHOT)


def _low(item):
    return replace(item, confidence=Confidence.UNCERTAIN)


def test_generic_price_entity_is_suggested_without_a_supplier() -> None:
    assert suggest_price_source(_synthetic()) == "sensor.test_market_price"
    assert suggest_price_source(None) is None


def test_price_source_without_future_prices_or_low_confidence_is_skipped() -> None:
    profile = _synthetic()
    source = profile.price_sources[0]
    assert (
        suggest_price_source(
            replace(profile, price_sources=(replace(source, has_future_prices=False),))
        )
        is None
    )
    low = replace(source, kind=_low(source.kind))
    assert suggest_price_source(replace(profile, price_sources=(low,))) is None


def test_export_tariff_is_never_the_suggested_market_price() -> None:
    profile = _synthetic()
    source = profile.price_sources[0]
    export = replace(source, direction=replace(source.kind, value="export"))
    assert suggest_price_source(replace(profile, price_sources=(export,))) is None


def test_ev_soc_plug_and_charger_power_are_suggested_read_only() -> None:
    assert suggest_ev_read_options(_synthetic(), {}, {}) == {
        CONF_EV_SOC_ENTITY: "sensor.test_car_soc",
        CONF_EV_STATE_ENTITY: "binary_sensor.test_car_plug",
        CONF_EV_POWER_ENTITY: "sensor.test_wallbox_power",
    }


def test_stored_ev_values_and_explicit_none_are_never_suggested() -> None:
    got = suggest_ev_read_options(
        _synthetic(), {CONF_EV_SOC_ENTITY: None}, {CONF_EV_POWER_ENTITY: "sensor.x"}
    )
    assert got == {CONF_EV_STATE_ENTITY: "binary_sensor.test_car_plug"}


def _state(entity_id, unit="W", dc="power"):
    from types import SimpleNamespace

    return SimpleNamespace(
        entity_id=entity_id,
        attributes={"unit_of_measurement": unit, "device_class": dc},
    )


def test_ev_fallback_fills_only_keys_discovery_left_empty() -> None:
    states = [_state("sensor.aaa_car_charging_power")]
    assert (
        suggest_ev_fallback_options(
            _synthetic(), states, None, {}, {}, {CONF_EV_POWER_ENTITY: "sensor.x"}
        )
        == {}
    )
    assert suggest_ev_fallback_options(None, states, None, {}, {}, {}) == {
        CONF_EV_POWER_ENTITY: "sensor.aaa_car_charging_power"
    }
    assert (
        suggest_ev_fallback_options(
            None, states, None, {CONF_EV_POWER_ENTITY: None}, {}, {}
        )
        == {}
    )


def test_ev_fallback_never_offers_own_or_home_battery_entities(monkeypatch) -> None:
    from custom_components.alpha_ems_manager.ems.discovery.own import (
        build_own_context,
    )

    own = build_own_context(["abc"])
    states = [_state("sensor.alpha_ems_ev_power")]
    assert suggest_ev_fallback_options(None, states, own, {}, {}, {}) == {}
    battery = {"battery": "sensor.house_battery_ev_power"}
    monkeypatch.setattr(
        "custom_components.alpha_ems_manager.option_suggestions."
        "detected_source_entities",
        lambda _profile: battery,
    )
    clash = [_state("sensor.house_battery_ev_power")]
    assert suggest_ev_fallback_options(_synthetic(), clash, None, {}, {}, {}) == {}
    assert suggest_ev_fallback_options(None, clash, None, {}, {}, {}) == {}


def test_boiler_and_airco_are_suggested_at_reliable_confidence() -> None:
    assert suggest_thermal_sources(_synthetic()) == {
        SUGGEST_BOILER_ENTITY: "water_heater.test_boiler",
        SUGGEST_BOILER_POWER: "sensor.test_boiler_power",
        SUGGEST_AIRCO_ENTITY: "climate.test_airco",
        SUGGEST_AIRCO_POWER: "sensor.test_airco_power",
    }


def test_low_confidence_boiler_and_airco_give_no_suggestion() -> None:
    profile = _synthetic()
    boiler = profile.boilers[0]
    airco = profile.climate[0]
    low = replace(
        profile,
        boilers=(
            replace(
                boiler,
                entity=_low(boiler.entity),
                power_entity=_low(boiler.power_entity),
            ),
        ),
        climate=(
            replace(
                airco,
                climate_entity=_low(airco.climate_entity),
                power_entity=_low(airco.power_entity),
            ),
        ),
    )
    assert suggest_thermal_sources(low) == {}
    assert suggest_thermal_sources(None) == {}


async def test_ev_page_prefills_read_sources_and_writes_nothing(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    entry = setup_integration
    before = dict(entry.options)
    with patch(CLASSIFY, return_value=_synthetic()):
        result = await open_options(hass, entry.entry_id, "ev")
    fields = _fields(result)
    assert fields[CONF_EV_POWER_ENTITY] == "sensor.test_wallbox_power"
    assert fields[CONF_EV_SOC_ENTITY] == "sensor.test_car_soc"
    assert fields[CONF_EV_STATE_ENTITY] == "binary_sensor.test_car_plug"
    assert dict(entry.options) == before


def _ev_state(entity_id, **attrs):
    from types import SimpleNamespace

    return SimpleNamespace(entity_id=entity_id, attributes=attrs)


_EV_NEW_STATES = [
    _ev_state("number.audi_a3_global_charge_target", unit_of_measurement="%"),
    _ev_state("binary_sensor.audi_a3_plug_state", device_class="plug"),
    _ev_state("sensor.audi_a3_vehicle_data_age", unit_of_measurement="min"),
    _ev_state(
        "sensor.easee_sessie_energie",
        device_class="energy",
        unit_of_measurement="kWh",
    ),
]
_EV_NEW_KEYS = {
    "ev_charge_limit_entity": "number.audi_a3_global_charge_target",
    "ev_plug_entity": "binary_sensor.audi_a3_plug_state",
    "ev_soc_age_entity": "sensor.audi_a3_vehicle_data_age",
    "ev_energy_added_entity": "sensor.easee_sessie_energie",
}


def test_ev_fallback_suggests_limit_plug_age_and_energy() -> None:
    got = suggest_ev_fallback_options(None, _EV_NEW_STATES, None, {}, {}, {})
    assert {k: got[k] for k in _EV_NEW_KEYS} == _EV_NEW_KEYS


def test_ev_fallback_skips_stored_new_keys_even_explicit_none() -> None:
    got = suggest_ev_fallback_options(
        None,
        _EV_NEW_STATES,
        None,
        {"ev_charge_limit_entity": None, "ev_soc_age_entity": "sensor.x"},
        {"ev_plug_entity": None},
        {},
    )
    assert got["ev_energy_added_entity"] == "sensor.easee_sessie_energie"
    assert not {"ev_charge_limit_entity", "ev_soc_age_entity", "ev_plug_entity"} & set(
        got
    )


async def test_ev_page_prefills_new_keys_serialises_and_writes_nothing(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    import voluptuous_serialize
    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers.json import json_dumps

    entry = setup_integration
    keys = set(_EV_NEW_KEYS)
    hass.config_entries.async_update_entry(
        entry,
        data={k: v for k, v in entry.data.items() if k not in keys},
        options={k: v for k, v in entry.options.items() if k not in keys},
    )
    before = dict(entry.options)
    for state in _EV_NEW_STATES:
        hass.states.async_set(state.entity_id, "0", state.attributes)
    with patch(CLASSIFY, return_value=_synthetic()):
        result = await open_options(hass, entry.entry_id, "ev")
    fields = _fields(result)
    for key, entity in _EV_NEW_KEYS.items():
        assert fields[key] == entity
    json_dumps(
        voluptuous_serialize.convert(
            result["data_schema"], custom_serializer=cv.custom_serializer
        )
    )
    assert dict(entry.options) == before
