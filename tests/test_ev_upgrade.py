"""A stored entry from the current beta loads unchanged with the EV options present.

The entry carries no EV key and (in the main case) already sits at the current
minor version. Every claim is driven through the real config entry and the real
entity registry; the fixtures are the synthetic ones of ``test_beta6_upgrade``.
"""

from __future__ import annotations

import pytest
from homeassistant.const import EVENT_CALL_SERVICE
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.const import (
    CONF_CONTROL_MODE,
    CONF_EV_CHARGER_ENTITY,
    CONF_EV_CONTROL_STAGE,
    CONF_EV_PLANNING_ENABLED,
    CONF_EV_POWER_MAX_W,
    CONF_EV_POWER_MIN_W,
    CONF_EV_SHADOW_JOINT_ENABLED,
    CONF_STEERING,
    CONFIG_ENTRY_MINOR_VERSION,
    CONFIG_ENTRY_VERSION,
    CONTROL_MODE_OFF,
    DEFAULT_EV_PLANNING_ENABLED,
    DEFAULT_EV_SHADOW_JOINT_ENABLED,
    DEFAULT_STEERING,
    DOMAIN,
)

from .conftest import TEST_TIMEZONE
from .insight_entities import INSIGHT_ENTITIES, LEGACY_ENTITY_COUNT
from .test_beta6_upgrade import beta6_config
from .test_ev_options import EV_KEYS, open_ev

OPTIONS = {"future_option": "keep me", CONF_STEERING: DEFAULT_STEERING}


def _ours(hass: HomeAssistant, entry: MockConfigEntry) -> dict[str, str]:
    registry = er.async_get(hass)
    return {
        e.entity_id: e.unique_id
        for e in registry.entities.values()
        if e.platform == DOMAIN and e.config_entry_id == entry.entry_id
    }


DASHBOARD_EV_SUFFIXES = {
    "ev_decision_reason",
    "ev_status",
    "ev_charge_now",
}


def _is_ev(text: str) -> bool:
    return "ev_" in text or "_ev" in text


@pytest.fixture
async def stored(
    hass: HomeAssistant, source_entities: None, frank_config_entry: MockConfigEntry
) -> MockConfigEntry:
    """A current-beta entry: no EV key, no migration pending."""
    await hass.config.async_set_time_zone(TEST_TIMEZONE)
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Alpha EMS",
        data=beta6_config(frank_config_entry.entry_id),
        options=dict(OPTIONS),
        version=CONFIG_ENTRY_VERSION,
        minor_version=CONFIG_ENTRY_MINOR_VERSION,
    )
    entry.add_to_hass(hass)
    return entry


async def test_setup_changes_neither_data_nor_options(
    hass: HomeAssistant, stored: MockConfigEntry
) -> None:
    before_data, before_options = dict(stored.data), dict(stored.options)
    assert not EV_KEYS & (set(before_data) | set(before_options))

    assert await hass.config_entries.async_setup(stored.entry_id)
    await hass.async_block_till_done()

    assert stored.state.name == "LOADED"
    assert (stored.version, stored.minor_version) == (
        CONFIG_ENTRY_VERSION,
        CONFIG_ENTRY_MINOR_VERSION,
    )
    assert dict(stored.data) == before_data
    # The control-mode select records its mode once on setup (#1751). It starts
    # ``off``; nothing else in the options changes.
    options = dict(stored.options)
    assert options.pop(CONF_CONTROL_MODE) == CONTROL_MODE_OFF
    # Setup fills the two climate options from the room store (#5303).
    assert options.pop("climate_central_on") is True
    assert options.pop("climate_excluded_rooms") == []
    assert options == before_options


async def test_an_older_minor_adds_only_the_steering_key(
    hass: HomeAssistant, stored: MockConfigEntry
) -> None:
    """The minor steps add only their own keys and never an EV key.

    Steering comes from 2.1 -> 2.2; the own-engine keys and the Frank supplier
    profile come from the FQP step 2.3 -> 2.4 (this entry names an FQP entry).
    """
    hass.config_entries.async_update_entry(
        stored, options={"future_option": "keep me"}, minor_version=1
    )
    before_data = dict(stored.data)

    assert await hass.config_entries.async_setup(stored.entry_id)
    await hass.async_block_till_done()

    assert stored.state.name == "LOADED"
    assert dict(stored.data) == before_data
    options = dict(stored.options)
    # The 2.5 -> 2.6 step records a backup marker; it is not an EV key.
    assert options.pop("migration_backup")["source_minor_version"] == 5
    # The 2.8 -> 2.9 step adds the four permits (all false without old flags) and
    # the control-mode select records ``off`` on setup (#1751).
    assert options.pop(CONF_CONTROL_MODE) == CONTROL_MODE_OFF
    # The EV shadow gate stage is added as ``shadow`` (nothing is sent).
    assert options.pop("ev_control_stage") == "shadow"
    # The 2.16 -> 2.17 step adds the inverter AC limit and display model.
    assert options.pop("inverter_ac_max_kw") == 10.0
    assert options.pop("inverter_model") == "SMILE-G3-T10"
    # The 2.17 -> 2.18 step adds the derived boiler comfort value.
    assert options.pop("boiler_comfort_c") == 52.5
    # Setup fills the two climate options from the room store (#5303).
    assert options.pop("climate_central_on") is True
    assert options.pop("climate_excluded_rooms") == []
    permits = {k: options.pop(k) for k in list(options) if k.startswith("permit_")}
    assert permits
    assert not any(permits.values())
    assert options == {
        **OPTIONS,
        "supplier_id": "frank-energie",
        "contract_id": "dynamic",
        "value_origin": {},
    }
    # The stage key is the one EV key the migration stores (asserted above).
    assert not (EV_KEYS - {CONF_EV_CONTROL_STAGE}) & set(stored.options)


async def test_entity_and_unique_ids_are_stable_across_a_reload(
    hass: HomeAssistant, stored: MockConfigEntry
) -> None:
    assert await hass.config_entries.async_setup(stored.entry_id)
    await hass.async_block_till_done()
    first = _ours(hass, stored)

    assert await hass.config_entries.async_reload(stored.entry_id)
    await hass.async_block_till_done()

    assert _ours(hass, stored) == first
    # This entry names no supplier, so the tariffs updated sensor stays (unknown).
    assert len(first) == LEGACY_ENTITY_COUNT + len(INSIGHT_ENTITIES) + 1
    assert set(first) >= INSIGHT_ENTITIES
    assert "sensor.alpha_ems_tariffs_updated" in first
    assert not any("_2" in entity_id for entity_id in first)


async def test_the_ev_stays_off_without_entities_or_service_calls(
    hass: HomeAssistant, stored: MockConfigEntry
) -> None:
    calls: list[str] = []
    hass.bus.async_listen(
        EVENT_CALL_SERVICE,
        lambda event: calls.append(
            f"{event.data.get('domain')} {event.data.get('service')} "
            f"{event.data.get('service_data')}"
        ),
    )
    assert await hass.config_entries.async_setup(stored.entry_id)
    await hass.async_block_till_done()

    assert DEFAULT_EV_PLANNING_ENABLED is False
    assert CONF_EV_PLANNING_ENABLED not in stored.options
    assert DEFAULT_EV_SHADOW_JOINT_ENABLED is False
    assert CONF_EV_SHADOW_JOINT_ENABLED not in stored.options
    assert stored.options.get(CONF_EV_SHADOW_JOINT_ENABLED, False) is False
    # With planning off only the EV decision reason sensor exists (#1007); it
    # reports ``disabled`` (#1343). The plan and expected-SoC sensors are not created.
    # The charge-now switch (#1009) exists and is off. Nothing else
    # EV-related is created.
    ev_ids = {u for u in _ours(hass, stored).values() if _is_ev(u)}
    assert {u.split("_", 1)[1] for u in ev_ids} == DASHBOARD_EV_SUFFIXES
    for entity_id, unique_id in _ours(hass, stored).items():
        if _is_ev(unique_id):
            expected = "off" if entity_id.startswith("switch.") else "unknown"
            if unique_id.endswith("ev_decision_reason"):
                expected = "disabled"
            if unique_id.endswith("ev_status"):
                # Never unknown on an install without an EV (#3952).
                expected = "not_configured"
            assert hass.states.get(entity_id).state == expected
    assert not [c for c in calls if _is_ev(c)]
    assert stored.state.name == "LOADED"


async def test_ev_options_set_then_cleared_keep_the_unrelated_keys(
    hass: HomeAssistant, stored: MockConfigEntry
) -> None:
    assert await hass.config_entries.async_setup(stored.entry_id)
    await hass.async_block_till_done()
    before_ids = _ours(hass, stored)
    before_data = dict(stored.data)

    result = await open_ev(hass, stored.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            CONF_EV_PLANNING_ENABLED: True,
            CONF_EV_POWER_MIN_W: 1400,
            CONF_EV_POWER_MAX_W: 7400,
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert stored.options[CONF_EV_PLANNING_ENABLED] is True

    result = await open_ev(hass, stored.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            CONF_EV_PLANNING_ENABLED: False,
            CONF_EV_POWER_MIN_W: 1400,
            CONF_EV_POWER_MAX_W: 11000,
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()

    # ``control_mode`` is recorded by the select on setup (#1751) and
    # ``value_origin`` by the EV page for the EV keys it wrote; neither is
    # an unrelated key being changed.
    ignored = EV_KEYS | {
        CONF_CONTROL_MODE,
        "value_origin",
        "climate_central_on",
        "climate_excluded_rooms",
    }
    unrelated = {k: v for k, v in stored.options.items() if k not in ignored}
    assert unrelated == OPTIONS
    assert stored.options[CONF_CONTROL_MODE] == CONTROL_MODE_OFF
    assert stored.options[CONF_EV_PLANNING_ENABLED] is False
    assert CONF_EV_CHARGER_ENTITY not in stored.options
    assert dict(stored.data) == before_data
    assert stored.state.name == "LOADED"
    assert _ours(hass, stored) == before_ids


EV_PLAN_SUFFIXES = {
    "ev_charge_plan",
    "ev_expected_soc_at_departure",
    "ev_expected_cost",
}
#: Also EV plan sensors (#2125), but they need an EV charger on top.
EV_NEED_SUFFIX = "expected_ev_need"
EV_DAY_SUFFIXES = {"expected_ev_today", "expected_ev_tomorrow"}


def _plan_unique_ids(hass: HomeAssistant, entry: MockConfigEntry) -> set[str]:
    prefix = f"{entry.entry_id}_"
    return {
        u.removeprefix(prefix)
        for u in _ours(hass, entry).values()
        if u.removeprefix(prefix)
        in {*EV_PLAN_SUFFIXES, EV_NEED_SUFFIX, *EV_DAY_SUFFIXES}
    }


@pytest.mark.parametrize("options", [{}, {CONF_EV_PLANNING_ENABLED: False}])
async def test_plan_sensors_are_not_created_while_planning_is_off(
    hass: HomeAssistant, stored: MockConfigEntry, options: dict
) -> None:
    hass.config_entries.async_update_entry(
        stored, options={**stored.options, **options}
    )
    assert await hass.config_entries.async_setup(stored.entry_id)
    await hass.async_block_till_done()

    assert _plan_unique_ids(hass, stored) == set()


async def test_plan_sensors_are_created_with_planning_on(
    hass: HomeAssistant, stored: MockConfigEntry
) -> None:
    hass.config_entries.async_update_entry(
        stored, options={**stored.options, CONF_EV_PLANNING_ENABLED: True}
    )
    assert await hass.config_entries.async_setup(stored.entry_id)
    await hass.async_block_till_done()

    assert _plan_unique_ids(hass, stored) == EV_PLAN_SUFFIXES
    assert (
        _ours(hass, stored)["sensor.alpha_ems_ev_charge_plan"]
        == f"{stored.entry_id}_ev_charge_plan"
    )


async def test_toggling_planning_reloads_and_adds_or_removes_the_sensors(
    hass: HomeAssistant, stored: MockConfigEntry
) -> None:
    assert await hass.config_entries.async_setup(stored.entry_id)
    await hass.async_block_till_done()
    assert _plan_unique_ids(hass, stored) == set()

    hass.config_entries.async_update_entry(
        stored, options={**stored.options, CONF_EV_PLANNING_ENABLED: True}
    )
    await hass.async_block_till_done()
    assert _plan_unique_ids(hass, stored) == EV_PLAN_SUFFIXES

    hass.config_entries.async_update_entry(
        stored, options={**stored.options, CONF_EV_PLANNING_ENABLED: False}
    )
    await hass.async_block_till_done()
    assert _plan_unique_ids(hass, stored) == set()


@pytest.mark.parametrize("planning", [None, False, True])
async def test_expected_ev_need_follows_ev_planning(
    hass: HomeAssistant, stored: MockConfigEntry, planning: bool | None
) -> None:
    """With an EV but planning off the EV expectations are not created (#2125)."""
    options = {**stored.options, CONF_EV_CHARGER_ENTITY: "sensor.synthetic_charger"}
    if planning is not None:
        options[CONF_EV_PLANNING_ENABLED] = planning
    hass.config_entries.async_update_entry(stored, options=options)
    assert await hass.config_entries.async_setup(stored.entry_id)
    await hass.async_block_till_done()

    expected = {EV_NEED_SUFFIX, *EV_DAY_SUFFIXES} if planning is True else set()
    assert _plan_unique_ids(hass, stored) - EV_PLAN_SUFFIXES == expected

    hass.config_entries.async_update_entry(
        stored, options={**options, CONF_EV_PLANNING_ENABLED: not planning}
    )
    await hass.async_block_till_done()
    expected = {EV_NEED_SUFFIX, *EV_DAY_SUFFIXES} if planning is not True else set()
    assert _plan_unique_ids(hass, stored) - EV_PLAN_SUFFIXES == expected


@pytest.mark.parametrize(
    ("age_minutes", "restored"), [(10, True), (29, True), (30, False), (45, False)]
)
async def test_restart_restores_without_writing_and_drops_expired(
    hass: HomeAssistant,
    source_entities: None,
    mock_config_entry: MockConfigEntry,
    monkeypatch,
    freezer,
    age_minutes: int,
    restored: bool,
) -> None:
    """A real setup restores a young persisted entry, drops an old one, never writes."""
    from datetime import UTC, datetime, timedelta

    from custom_components.alpha_ems_manager import ems_runner
    from custom_components.alpha_ems_manager.ems_store import EvWriteStore

    now = datetime(2026, 1, 5, 8, 0, tzinfo=UTC)
    freezer.move_to(now)
    await hass.config.async_set_time_zone(TEST_TIMEZONE)
    calls: list[dict] = []

    async def record(call) -> None:
        calls.append(dict(call.data))

    hass.services.async_register("easee", "set_charger_dynamic_limit", record)
    options = {
        "ev_control_enabled": True,
        "ev_control_stage": "live",
        "ev_charger_device": "synthetic-device-id",
        "permit_ev": True,
    }
    monkeypatch.setattr(ems_runner, "ev_options", lambda c: options)
    mock_config_entry.add_to_hass(hass)
    await EvWriteStore(hass, mock_config_entry.entry_id).async_save(
        {
            "last_written": [10.0],
            "written_at": (now - timedelta(minutes=age_minutes)).isoformat(),
        }
    )
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    state = mock_config_entry.runtime_data.ems_shadow.ev_write
    assert (state.last_written == 10.0) is restored
    assert (state.last_written is None) is (not restored)
    assert calls == []


async def test_no_ev_sensor_is_unknown_or_unavailable_after_upgrade_and_restart(
    hass: HomeAssistant, stored: MockConfigEntry
) -> None:
    """An install without an EV never shows an unknown or unavailable EV entity.

    ``stored`` is an upgraded entry without any EV option. Set it up, then
    reload it (a restart rebuilds the coordinator) and check every EV entity,
    notably the EV status sensor (#3952), which must say ``not_configured``.
    """
    assert await hass.config_entries.async_setup(stored.entry_id)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_reload(stored.entry_id)
    await hass.async_block_till_done()

    ev_entities = {
        entity_id: unique_id
        for entity_id, unique_id in _ours(hass, stored).items()
        if _is_ev(unique_id)
    }
    assert any(u.endswith("_ev_status") for u in ev_entities.values())
    for entity_id in ev_entities:
        state = hass.states.get(entity_id)
        assert state is not None, entity_id
        assert state.state not in ("unknown", "unavailable"), entity_id
        if entity_id == "sensor.alpha_ems_ev_status":
            assert state.state == "not_configured"
