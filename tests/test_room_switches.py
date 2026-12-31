"""Central climate switch and per-room auto switches (#3932).

They are backed by ``coordinator.room_block_state`` and persisted through the
``RoomControlStore``. They must not touch battery, boiler, EV or any control mode.
"""

from __future__ import annotations

from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.const import DOMAIN
from custom_components.alpha_ems_manager.ems.execution.room_block import (
    REASON_CENTRAL_OFF,
    REASON_EXCLUDED,
    RoomBlockState,
    block_reason,
    set_auto_included,
    set_central,
    to_payload,
)
from custom_components.alpha_ems_manager.entity_cleanup import (
    remove_sensor_registry_entries,
    remove_switch_registry_entries,
)

ROOMS = [
    {"id": "living", "name": "Living", "airco_entity": "climate.living"},
    {"id": "bedroom", "name": "Bedroom", "airco_entity": "climate.bedroom"},
]
CENTRAL = "switch.alpha_ems_automatic_climate_control"
LIVING = "switch.alpha_ems_living_auto_control"
BEDROOM = "switch.alpha_ems_bedroom_auto_control"


def _key(entry: MockConfigEntry) -> str:
    return f"alpha_ems_manager.{entry.entry_id}.room_control"


def _seed(hass_storage: dict, entry: MockConfigEntry, state: RoomBlockState) -> None:
    key = _key(entry)
    hass_storage[key] = {
        "version": 1,
        "minor_version": 1,
        "key": key,
        "data": to_payload(state),
    }


async def _setup(hass: HomeAssistant, entry: MockConfigEntry, rooms=None) -> None:
    if entry.entry_id not in {e.entry_id for e in hass.config_entries.async_entries()}:
        entry.add_to_hass(hass)
    if rooms is not None:
        hass.config_entries.async_update_entry(
            entry, options={**entry.options, "rooms": rooms}
        )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def _switch_ids(hass: HomeAssistant, entry: MockConfigEntry) -> set[str]:
    registry = er.async_get(hass)
    return {
        e.entity_id
        for e in er.async_entries_for_config_entry(registry, entry.entry_id)
        if e.domain == "switch"
    }


# -- AC-1 ---------------------------------------------------------------------


async def test_setup_with_rooms_creates_central_and_room_switches(
    hass, mock_config_entry, source_entities, hass_storage
):
    """Rooms configured: one central and one auto switch per room (option on)."""
    await _setup(hass, mock_config_entry, ROOMS)
    ids = _switch_ids(hass, mock_config_entry)
    assert {CENTRAL, LIVING, BEDROOM} <= ids
    registry = er.async_get(hass)
    entry_id = mock_config_entry.entry_id
    assert registry.async_get(CENTRAL).unique_id == f"{entry_id}_climate_auto"
    assert registry.async_get(LIVING).unique_id == f"{entry_id}_room_auto_living"
    for entity_id in (CENTRAL, LIVING, BEDROOM):
        assert hass.states.get(entity_id).state == "on"


async def test_setup_without_rooms_creates_only_the_central_switch(
    hass, mock_config_entry, source_entities, hass_storage
):
    """No rooms configured (option off): the static switches only."""
    await _setup(hass, mock_config_entry)
    ids = _switch_ids(hass, mock_config_entry)
    assert ids == {"switch.alpha_ems_ev_charge_now", CENTRAL}


async def test_switches_reflect_the_stored_state(
    hass, mock_config_entry, source_entities, hass_storage
):
    state = set_auto_included(set_central(RoomBlockState(), False), "bedroom", False)
    _seed(hass_storage, mock_config_entry, state)
    await _setup(hass, mock_config_entry, ROOMS)
    assert hass.states.get(CENTRAL).state == "off"
    assert hass.states.get(LIVING).state == "on"
    assert hass.states.get(BEDROOM).state == "off"


# -- AC-2 ---------------------------------------------------------------------


async def test_toggle_persists_and_survives_a_rebuilt_coordinator(
    hass, mock_config_entry, source_entities, hass_storage
):
    await _setup(hass, mock_config_entry, ROOMS)
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": CENTRAL}, blocking=True
    )
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": BEDROOM}, blocking=True
    )
    coordinator = mock_config_entry.runtime_data
    assert coordinator.room_block_state.central_on is False
    assert coordinator.room_block_state.rooms["bedroom"].auto_included is False
    saved = hass_storage[_key(mock_config_entry)]["data"]
    assert saved["central_on"] is False
    assert saved["rooms"]["bedroom"]["auto_included"] is False

    # Restart: unload, then set up again, which builds a new coordinator.
    assert await hass.config_entries.async_unload(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_config_entry.runtime_data is not coordinator
    assert hass.states.get(CENTRAL).state == "off"
    assert hass.states.get(BEDROOM).state == "off"
    assert hass.states.get(LIVING).state == "on"

    # Turning back on (lifting the exclusion) persists too.
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": BEDROOM}, blocking=True
    )
    assert hass_storage[_key(mock_config_entry)]["data"]["rooms"]["bedroom"][
        "auto_included"
    ]


# -- AC-3 ---------------------------------------------------------------------


def _snapshot(hass: HomeAssistant, entry: MockConfigEntry) -> dict[str, Any]:
    """Everything that carries battery, boiler, EV state or a control mode."""
    coordinator = entry.runtime_data
    states = {
        s.entity_id: (s.state, dict(s.attributes))
        for s in hass.states.async_all()
        if s.entity_id not in (CENTRAL, LIVING, BEDROOM)
    }
    return {
        "states": states,
        "ev_charge_now": coordinator.ev_charge_now,
        "control_mode": hass.states.get("select.alpha_ems_control_mode").state,
        # The two climate options are what the switches and the page change.
        "options": {
            k: v
            for k, v in entry.options.items()
            if k not in ("climate_central_on", "climate_excluded_rooms", "value_origin")
        },
        "data": dict(entry.data),
    }


async def test_central_switch_leaves_battery_boiler_ev_and_modes_untouched(
    hass, mock_config_entry, source_entities, hass_storage
):
    await _setup(hass, mock_config_entry, ROOMS)
    coordinator = mock_config_entry.runtime_data
    before = _snapshot(hass, mock_config_entry)
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": CENTRAL}, blocking=True
    )
    assert coordinator.room_block_state.central_on is False
    after_off = _snapshot(hass, mock_config_entry)
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": CENTRAL}, blocking=True
    )
    after_on = _snapshot(hass, mock_config_entry)
    assert after_off == before
    assert after_on == before
    assert before["control_mode"] in ("off", "trial", "active")


async def test_central_switch_does_not_change_the_plan_inputs(
    hass, mock_config_entry, source_entities, hass_storage
):
    """The planner inputs built from the live coordinator are the same either way."""
    from custom_components.alpha_ems_manager import ems_runner

    await _setup(hass, mock_config_entry, ROOMS)
    coordinator = mock_config_entry.runtime_data
    options = {**mock_config_entry.data, **mock_config_entry.options}

    def inputs() -> dict[str, Any]:
        return {
            "boiler": ems_runner.boiler_planning_state(coordinator, options),
            "airco": ems_runner.airco_planning_state(coordinator, options),
            "ev_charge_now": coordinator.ev_charge_now,
        }

    before = inputs()
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": CENTRAL}, blocking=True
    )
    assert inputs() == before


# -- AC-4 ---------------------------------------------------------------------


def _register(hass, entry, domain, unique_id, name):
    return (
        er.async_get(hass)
        .async_get_or_create(
            domain,
            DOMAIN,
            unique_id,
            config_entry=entry,
            suggested_object_id=name,
        )
        .entity_id
    )


async def test_remove_switch_registry_entries_is_scoped(hass: HomeAssistant):
    one = MockConfigEntry(domain=DOMAIN, title="one")
    two = MockConfigEntry(domain=DOMAIN, title="two")
    one.add_to_hass(hass)
    two.add_to_hass(hass)
    gone = _register(hass, one, "switch", f"{one.entry_id}_room_auto_gone", "gone")
    kept_room = _register(hass, one, "switch", f"{one.entry_id}_room_auto_kept", "kept")
    other_switch = _register(hass, one, "switch", f"{one.entry_id}_ev_charge_now", "ev")
    sensor = _register(hass, one, "sensor", f"{one.entry_id}_room_auto_gone", "s")
    other_entry = _register(
        hass, two, "switch", f"{two.entry_id}_room_auto_gone", "gone_two"
    )
    registry = er.async_get(hass)

    remove_switch_registry_entries(hass, one, ("room_auto_gone",))
    assert registry.async_get(gone) is None
    for entity_id in (kept_room, other_switch, sensor, other_entry):
        assert registry.async_get(entity_id) is not None

    # The sensor helper keeps ignoring switches.
    remove_sensor_registry_entries(hass, one, ("room_auto_kept",))
    assert registry.async_get(kept_room) is not None
    remove_switch_registry_entries(hass, one, ())
    assert registry.async_get(other_switch) is not None


async def test_setup_drops_the_switch_of_a_room_that_is_no_longer_configured(
    hass, mock_config_entry, source_entities, hass_storage
):
    mock_config_entry.add_to_hass(hass)
    stale = _register(
        hass,
        mock_config_entry,
        "switch",
        f"{mock_config_entry.entry_id}_room_auto_removed",
        "removed",
    )
    await _setup(hass, mock_config_entry, ROOMS)
    registry = er.async_get(hass)
    assert registry.async_get(stale) is None
    assert registry.async_get(LIVING) is not None
    assert registry.async_get(BEDROOM) is not None
    assert registry.async_get(CENTRAL) is not None


# -- #4036: climate automation moved into configuration ----------------------


async def _open_page(hass: HomeAssistant, entry: MockConfigEntry) -> dict[str, Any]:
    result = await hass.config_entries.options.async_init(entry.entry_id)
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "climate_automation"}
    )


async def test_climate_entities_have_config_category_and_keep_ids(
    hass, mock_config_entry, source_entities, hass_storage
):
    await _setup(hass, mock_config_entry, ROOMS)
    registry = er.async_get(hass)
    entry_id = mock_config_entry.entry_id
    for entity_id, uid in (
        (CENTRAL, f"{entry_id}_climate_auto"),
        (LIVING, f"{entry_id}_room_auto_living"),
        (BEDROOM, f"{entry_id}_room_auto_bedroom"),
        ("time.alpha_ems_ev_departure_time", f"{entry_id}_ev_departure_time"),
    ):
        entry = registry.async_get(entity_id)
        assert entry is not None and entry.unique_id == uid, entity_id
        assert entry.entity_category == "config", entity_id
    for entity_id in (
        "switch.alpha_ems_ev_charge_now",
        "select.alpha_ems_control_mode",
    ):
        assert registry.async_get(entity_id).entity_category is None, entity_id


async def test_unnamed_room_gets_a_readable_label(
    hass, mock_config_entry, source_entities, hass_storage
):
    hass.states.async_set("climate.hall", "off", {"friendly_name": "Hall airco"})
    rooms = [
        {"airco_entity": "climate.hall"},
        {"airco_entity": "climate.attic"},
    ]
    await _setup(hass, mock_config_entry, rooms)
    states = [
        s
        for s in hass.states.async_all("switch")
        if s.entity_id.endswith("_auto_control")
    ]
    names = {s.attributes["friendly_name"] for s in states}
    assert not any("climate." in n for n in names), names
    assert any("Hall airco" in n for n in names)
    assert any("climate_attic" in n for n in names)
    page = await _open_page(hass, mock_config_entry)
    labels = {
        o["label"] for o in page["data_schema"].schema["auto_rooms"].config["options"]
    }
    assert "Hall airco" in labels
    assert not any("climate." in label for label in labels)


async def test_climate_page_defaults_and_save_agree_everywhere(
    hass, mock_config_entry, source_entities, hass_storage
):
    state = set_auto_included(set_central(RoomBlockState(), False), "bedroom", False)
    _seed(hass_storage, mock_config_entry, state)
    await _setup(hass, mock_config_entry, ROOMS)
    options_before = dict(mock_config_entry.options)
    page = await _open_page(hass, mock_config_entry)
    assert page["step_id"] == "climate_automation"
    schema = page["data_schema"].schema
    defaults = {str(k): k.default() for k in schema}
    assert defaults == {"central_on": False, "auto_rooms": ["living"]}

    result = await hass.config_entries.options.async_configure(
        page["flow_id"], {"central_on": True, "auto_rooms": ["bedroom"]}
    )
    await hass.async_block_till_done()
    assert result["type"] == "create_entry"
    coordinator = mock_config_entry.runtime_data
    block = coordinator.room_block_state
    assert block.central_on is True
    assert block.rooms["bedroom"].auto_included is True
    assert block.rooms["living"].auto_included is False
    assert hass.states.get(CENTRAL).state == "on"
    assert hass.states.get(BEDROOM).state == "on"
    assert hass.states.get(LIVING).state == "off"
    saved = hass_storage[_key(mock_config_entry)]["data"]
    assert saved["central_on"] is True
    assert saved["rooms"]["living"]["auto_included"] is False
    assert saved["rooms"]["bedroom"]["auto_included"] is True
    # Only the two climate keys are added; nothing else changes.
    assert {
        k: v for k, v in mock_config_entry.options.items() if k != "value_origin"
    } == {
        **{k: v for k, v in options_before.items() if k != "value_origin"},
        "climate_central_on": True,
        "climate_excluded_rooms": ["living"],
    }

    # Restart keeps the values.
    assert await hass.config_entries.async_unload(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(CENTRAL).state == "on"
    assert hass.states.get(LIVING).state == "off"
    assert hass.states.get(BEDROOM).state == "on"


@pytest.mark.parametrize(
    ("central_on", "auto_rooms", "expected_reasons"),
    [
        # Central on, bedroom unticked: only the bedroom is excluded.
        (True, ["living"], {"living": None, "bedroom": REASON_EXCLUDED}),
        # Central off: every room is blocked by the central switch.
        (
            False,
            ["living", "bedroom"],
            {"living": REASON_CENTRAL_OFF, "bedroom": REASON_CENTRAL_OFF},
        ),
    ],
)
async def test_climate_page_save_leaves_control_mode_permits_and_plan_inputs(
    hass,
    mock_config_entry,
    source_entities,
    hass_storage,
    central_on,
    auto_rooms,
    expected_reasons,
):
    """#4036 AC-8: saving the page behaves exactly like the switches.

    The room block state reaches behaviour only through ``block_reason``: the
    gated airco write path (``ems_runner`` ``_write_airco_unit``) and the
    diagnostics room report call it per room. The plan inputs (boiler and
    airco planning state, EV charge now) do not read the room block state, so
    they must stay identical whatever the page saves; the comparison of the
    block reasons with the switch path is what proves the same behaviour.
    """
    from custom_components.alpha_ems_manager import ems_runner

    await _setup(hass, mock_config_entry, ROOMS)
    coordinator = mock_config_entry.runtime_data
    options = {**mock_config_entry.data, **mock_config_entry.options}
    now = dt_util.utcnow()

    def inputs() -> dict[str, Any]:
        return {
            "boiler": ems_runner.boiler_planning_state(coordinator, options),
            "airco": ems_runner.airco_planning_state(coordinator, options),
            "ev_charge_now": coordinator.ev_charge_now,
        }

    def reasons() -> dict[str, str | None]:
        state = coordinator.room_block_state
        return {rid: block_reason(state, rid, now) for rid in ("living", "bedroom")}

    # ``_snapshot`` leaves out the three room switches and the room block
    # state on purpose: those are what the page changes, asserted below.
    before = _snapshot(hass, mock_config_entry)
    plan_before = inputs()
    assert reasons() == {"living": None, "bedroom": None}
    permits = {k: v for k, v in before["options"].items() if "permit" in k}

    page = await _open_page(hass, mock_config_entry)
    result = await hass.config_entries.options.async_configure(
        page["flow_id"], {"central_on": central_on, "auto_rooms": auto_rooms}
    )
    await hass.async_block_till_done()
    assert result["type"] == "create_entry"

    # The room block state changed, and its consumers see the change.
    page_state = coordinator.room_block_state
    assert page_state.central_on is central_on
    page_reasons = reasons()
    assert page_reasons == expected_reasons

    # Nothing else changed: control mode, permits, other entities, options.
    after = _snapshot(hass, mock_config_entry)
    assert after == before
    assert after["control_mode"] == before["control_mode"]
    assert {k: v for k, v in after["options"].items() if "permit" in k} == permits
    assert inputs() == plan_before

    # Same state through the switches: identical state and identical reasons.
    coordinator.room_block_state = RoomBlockState()
    for room_id, entity_id in (("living", LIVING), ("bedroom", BEDROOM)):
        service = "turn_on" if room_id in auto_rooms else "turn_off"
        await hass.services.async_call(
            "switch", service, {"entity_id": entity_id}, blocking=True
        )
    await hass.services.async_call(
        "switch",
        "turn_on" if central_on else "turn_off",
        {"entity_id": CENTRAL},
        blocking=True,
    )
    assert coordinator.room_block_state == page_state
    assert reasons() == page_reasons
    assert inputs() == plan_before
    assert _snapshot(hass, mock_config_entry) == before


# -- #5302: climate switches are options ---------------------------------------


async def test_setup_overlays_the_options_on_the_stored_state(
    hass, mock_config_entry, source_entities, hass_storage
):
    _seed(hass_storage, mock_config_entry, RoomBlockState())
    mock_config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_config_entry,
        options={
            **mock_config_entry.options,
            "rooms": ROOMS,
            "climate_central_on": False,
            "climate_excluded_rooms": ["bedroom", "gone"],
        },
    )
    await _setup(hass, mock_config_entry)
    block = mock_config_entry.runtime_data.room_block_state
    assert block.central_on is False
    assert block.rooms["bedroom"].auto_included is False
    assert block.rooms["living"].auto_included is True
    assert hass.states.get(CENTRAL).state == "off"


async def test_toggle_writes_options_and_does_not_reload(
    hass, mock_config_entry, source_entities, hass_storage
):
    from unittest.mock import patch

    await _setup(hass, mock_config_entry, ROOMS)
    mode_before = mock_config_entry.runtime_data.control_mode
    with patch("custom_components.alpha_ems_manager.async_reload_entry") as reload_mock:
        await hass.services.async_call(
            "switch", "turn_off", {"entity_id": CENTRAL}, blocking=True
        )
        await hass.services.async_call(
            "switch", "turn_off", {"entity_id": BEDROOM}, blocking=True
        )
        await hass.async_block_till_done()
        assert reload_mock.call_count == 0
        assert mock_config_entry.options["climate_central_on"] is False
        assert mock_config_entry.options["climate_excluded_rooms"] == ["bedroom"]
        assert mock_config_entry.runtime_data.room_block_state.central_on is False
        assert hass_storage[_key(mock_config_entry)]["data"]["central_on"] is False
        assert mock_config_entry.runtime_data.control_mode == mode_before
        # Any other option key still reloads.
        hass.config_entries.async_update_entry(
            mock_config_entry,
            options={**mock_config_entry.options, "room_override_minutes": 77},
        )
        await hass.async_block_till_done()
        assert reload_mock.call_count == 1


async def test_options_step_serialises_and_writes_the_two_keys(
    hass, mock_config_entry, source_entities, hass_storage
):
    import voluptuous_serialize
    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers.json import json_dumps

    await _setup(hass, mock_config_entry, ROOMS)
    hass.config_entries.async_update_entry(
        mock_config_entry,
        options={**mock_config_entry.options, "climate_excluded_rooms": ["stale"]},
    )
    await hass.async_block_till_done()
    options_before = dict(mock_config_entry.options)
    page = await _open_page(hass, mock_config_entry)
    json_dumps(
        voluptuous_serialize.convert(
            page["data_schema"], custom_serializer=cv.custom_serializer
        )
    )
    defaults = {str(k): k.default() for k in page["data_schema"].schema}
    assert defaults == {"central_on": True, "auto_rooms": ["living", "bedroom"]}
    result = await hass.config_entries.options.async_configure(
        page["flow_id"], defaults
    )
    assert result["type"] == "create_entry"
    # The flow stamps the provenance of the changed keys; nothing else moves.
    data = {k: v for k, v in result["data"].items() if k != "value_origin"}
    assert data == {
        **{k: v for k, v in options_before.items() if k != "value_origin"},
        "climate_central_on": True,
        "climate_excluded_rooms": [],
    }
    page = await _open_page(hass, mock_config_entry)
    result = await hass.config_entries.options.async_configure(
        page["flow_id"], {"central_on": False, "auto_rooms": ["living"]}
    )
    assert result["data"]["climate_central_on"] is False
    assert result["data"]["climate_excluded_rooms"] == ["bedroom"]


async def test_options_step_save_does_not_reload_the_entry(
    hass, mock_config_entry, source_entities, hass_storage
):
    from unittest.mock import patch

    await _setup(hass, mock_config_entry, ROOMS)
    with patch("custom_components.alpha_ems_manager.async_reload_entry") as reload_mock:
        page = await _open_page(hass, mock_config_entry)
        await hass.config_entries.options.async_configure(
            page["flow_id"], {"central_on": False, "auto_rooms": ["living"]}
        )
        await hass.async_block_till_done()
        assert reload_mock.call_count == 0
        assert mock_config_entry.options["climate_excluded_rooms"] == ["bedroom"]


# -- #5303: migrate the stored climate switches into the options ---------------


def _stored(central: bool = True, excluded=()) -> RoomBlockState:
    state = set_central(RoomBlockState(), central)
    for rid in excluded:
        state = set_auto_included(state, rid, False)
    return state


async def _migrate_setup(hass, entry, hass_storage, state, options):
    from unittest.mock import patch

    _seed(hass_storage, entry, state)
    if entry.entry_id not in {e.entry_id for e in hass.config_entries.async_entries()}:
        entry.add_to_hass(hass)
    else:
        assert await hass.config_entries.async_unload(entry.entry_id)
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "rooms": ROOMS, **options}
    )
    with patch("custom_components.alpha_ems_manager.async_reload_entry") as reload_mock:
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    return reload_mock


async def test_migration_copies_the_store_into_absent_options(
    hass, mock_config_entry, source_entities, hass_storage
):
    reload_mock = await _migrate_setup(
        hass,
        mock_config_entry,
        hass_storage,
        _stored(False, ["bedroom", "gone"]),
        {},
    )
    opts = mock_config_entry.options
    assert opts["climate_central_on"] is False
    # "gone" has no room any more and is dropped.
    assert opts["climate_excluded_rooms"] == ["bedroom"]
    assert reload_mock.call_count == 0
    assert hass.states.get(CENTRAL).state == "off"
    assert hass.states.get(BEDROOM).state == "off"


async def test_migration_never_overwrites_present_keys(
    hass, mock_config_entry, source_entities, hass_storage
):
    await _migrate_setup(
        hass,
        mock_config_entry,
        hass_storage,
        _stored(False, ["bedroom"]),
        {"climate_central_on": True},
    )
    opts = mock_config_entry.options
    assert opts["climate_central_on"] is True
    assert opts["climate_excluded_rooms"] == ["bedroom"]

    await _migrate_setup(
        hass,
        mock_config_entry,
        hass_storage,
        _stored(False, ["bedroom"]),
        {"climate_central_on": True, "climate_excluded_rooms": ["living"]},
    )
    assert mock_config_entry.options["climate_excluded_rooms"] == ["living"]


async def test_migration_with_an_empty_store_writes_defaults(
    hass, mock_config_entry, source_entities, hass_storage
):
    from unittest.mock import patch

    written: list[tuple[dict, dict]] = []
    real = hass.config_entries.async_update_entry

    def _spy(entry, **kwargs):
        if "options" in kwargs:
            written.append((dict(entry.options), dict(kwargs["options"])))
        return real(entry, **kwargs)

    with patch.object(hass.config_entries, "async_update_entry", side_effect=_spy):
        await _migrate_setup(
            hass, mock_config_entry, hass_storage, RoomBlockState(), {}
        )
    opts = mock_config_entry.options
    assert opts["climate_central_on"] is True
    assert opts["climate_excluded_rooms"] == []
    (old, new) = next(w for w in written if "climate_central_on" in w[1])
    # Only the two climate keys were added; every other option is unchanged.
    assert {k: v for k, v in new.items() if k in old} == old
    assert set(new) - set(old) == {"climate_central_on", "climate_excluded_rooms"}


async def test_second_setup_writes_nothing_and_reloads_nothing(
    hass, mock_config_entry, source_entities, hass_storage
):
    from unittest.mock import patch

    await _migrate_setup(
        hass, mock_config_entry, hass_storage, _stored(False, ["bedroom"]), {}
    )
    assert await hass.config_entries.async_unload(mock_config_entry.entry_id)
    with (
        patch("custom_components.alpha_ems_manager.async_reload_entry") as reload_mock,
        patch.object(
            hass.config_entries,
            "async_update_entry",
            wraps=hass.config_entries.async_update_entry,
        ) as update_mock,
    ):
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()
    assert reload_mock.call_count == 0
    migrated = [
        c
        for c in update_mock.call_args_list
        if "climate_central_on" in (c.kwargs.get("options") or {})
    ]
    assert migrated == []
    assert mock_config_entry.options["climate_excluded_rooms"] == ["bedroom"]
