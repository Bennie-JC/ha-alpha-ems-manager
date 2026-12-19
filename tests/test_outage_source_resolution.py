"""The outage fallback source resolves phase voltages despite protection limits."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.alphaess_recognition import (
    discover_phase_voltages,
    summarize_phase_voltage_discovery,
)
from custom_components.alpha_ems_manager.ems.outage.grid_outage_view import (
    grid_outage_view,
)
from custom_components.alpha_ems_manager.ems.outage.publisher import (
    OutagePublisher,
    effective_phases,
    outage_detection_configured,
)


def _register(hass, with_phase_voltages: bool = True):
    entry = MockConfigEntry(domain="test")
    entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("test", "bat")}
    )
    registry = er.async_get(hass)

    def add(name, device_class="voltage"):
        return registry.async_get_or_create(
            "sensor",
            "test",
            name,
            suggested_object_id=name,
            device_id=device.id,
            original_device_class=device_class,
        ).entity_id

    soc = add("bat_soc", "battery")
    add("bat_battery_voltage")
    add("bat_pv1_voltage")
    add("bat_pv2_voltage")
    grid = {}
    if with_phase_voltages:
        for n, c in enumerate("abc", 1):
            grid[f"phase_{n}"] = add(f"bat_voltage_phase_{c}_grid")
            add(f"test_bat_ovp_l{n}")
            add(f"test_bat_uvp_l{n}")
    return soc, grid


async def test_fallback_finds_three_grid_voltages_and_reports_source(hass) -> None:
    soc, grid = _register(hass)
    discovered = discover_phase_voltages(hass, soc)
    assert discovered == grid

    for entity_id in discovered.values():
        hass.states.async_set(entity_id, "231.0")
    for n in (1, 2, 3):
        hass.states.async_set(f"sensor.test_bat_ovp_l{n}", "260")
        hass.states.async_set(f"sensor.test_bat_uvp_l{n}", "180")

    options: dict = {}
    assert outage_detection_configured(options, discovered)
    publisher = OutagePublisher(options, discovered)
    outage = publisher.update(hass.states, datetime.now(UTC))
    view = grid_outage_view(outage)
    assert view.source == "phase_voltage"
    assert view.is_on is False
    assert view.detection_state == "good"
    assert view.reason is None


async def test_manual_phase_voltages_win(hass) -> None:
    _, grid = _register(hass)
    manual = {"phase_1": "sensor.test_manual_a"}
    options = {"outage_detect_phase_voltages": manual}
    assert effective_phases(options, grid) == manual


async def test_no_phase_voltage_entity_stays_empty(hass) -> None:
    soc, _ = _register(hass, with_phase_voltages=False)
    discovered = discover_phase_voltages(hass, soc)
    assert discovered == {}
    assert not outage_detection_configured({}, discovered)
    view = grid_outage_view(None)
    assert view.is_on is None
    assert view.reason == "no outage source found"


# --- "states" scope: the SoC entity has no entity-registry entry --------------


def _states_setup(hass, extra=()):
    """Synthetic YAML-style sensors: states only, no registry entries."""
    soc = "sensor.test_battery_soc"
    hass.states.async_set(soc, "55", {"device_class": "battery"})
    grid = {}
    for n in (1, 2, 3):
        entity = f"sensor.test_grid_voltage_l{n}"
        hass.states.async_set(entity, "231", {"device_class": "voltage"})
        grid[f"phase_{n}"] = entity
        hass.states.async_set(
            f"sensor.test_ovp_l{n}", "260", {"device_class": "voltage"}
        )
        hass.states.async_set(
            f"sensor.test_uvp_l{n}", "180", {"device_class": "voltage"}
        )
    for entity_id, value, attrs in extra:
        hass.states.async_set(entity_id, value, attrs)
    return soc, grid


async def test_states_scope_finds_exactly_one_voltage_per_phase(hass) -> None:
    soc, grid = _states_setup(hass)
    assert discover_phase_voltages(hass, soc) == grid
    summary = summarize_phase_voltage_discovery(hass, soc)
    assert summary["scope"] == "states"
    assert summary["candidates"] == {"1": 1, "2": 1, "3": 1}
    assert summary["dropped"] == {"1": None, "2": None, "3": None}


async def test_states_scope_excludes_protection_limits(hass) -> None:
    soc, grid = _states_setup(hass)
    found = discover_phase_voltages(hass, soc)
    assert not any("ovp" in v or "uvp" in v for v in found.values())
    # Limits alone never make a phase resolve.
    for n in (1, 2, 3):
        hass.states.async_remove(grid[f"phase_{n}"])
    assert discover_phase_voltages(hass, soc) == {}
    summary = summarize_phase_voltage_discovery(hass, soc)
    assert summary["dropped"] == dict.fromkeys("123", "protection_limit")


async def test_states_scope_needs_voltage_class_and_same_prefix(hass) -> None:
    soc, grid = _states_setup(
        hass,
        extra=[
            ("sensor.test_grid_power_l1", "5", {"device_class": "power"}),
            ("sensor.example_grid_voltage_l1", "230", {"device_class": "voltage"}),
        ],
    )
    assert discover_phase_voltages(hass, soc) == grid


async def test_states_scope_counts_unavailable_and_ties_break_on_grid(hass) -> None:
    soc, grid = _states_setup(
        hass,
        extra=[("sensor.test_voltage_l1", "unavailable", {"device_class": "voltage"})],
    )
    hass.states.async_set(grid["phase_2"], "unavailable", {"device_class": "voltage"})
    assert discover_phase_voltages(hass, soc) == grid
    hass.states.async_set(
        "sensor.test_x_voltage_l2", "unknown", {"device_class": "voltage"}
    )
    summary = summarize_phase_voltage_discovery(hass, soc)
    assert summary["candidates"]["2"] == 1
    # Two claimants, neither named grid: ambiguous.
    hass.states.async_remove(grid["phase_3"])
    hass.states.async_set("sensor.test_a_voltage_l3", "1", {"device_class": "voltage"})
    hass.states.async_set("sensor.test_b_voltage_l3", "1", {"device_class": "voltage"})
    summary = summarize_phase_voltage_discovery(hass, soc)
    assert summary["dropped"]["3"] == "ambiguous"
    assert "phase_3" not in discover_phase_voltages(hass, soc)


async def test_states_scope_skips_other_platform_registry_entries(hass) -> None:
    entry = er.async_get(hass).async_get_or_create(
        "sensor",
        "other_platform",
        "uid-x",
        suggested_object_id="test_grid_voltage_l1",
        original_device_class="voltage",
    )
    assert entry.entity_id == "sensor.test_grid_voltage_l1"
    soc, grid = _states_setup(hass)
    found = discover_phase_voltages(hass, soc)
    assert "phase_1" not in found
    assert found["phase_2"] == grid["phase_2"]


def _yaml_platform_setup(hass, *, phase_platform="yaml_p", unregistered=()):
    """SoC and grid voltages registered with a unique id, no device, no entry."""
    registry = er.async_get(hass)
    soc = registry.async_get_or_create(
        "sensor",
        "yaml_p",
        "uid-soc",
        suggested_object_id="test_battery_soc",
        original_device_class="battery",
    ).entity_id
    hass.states.async_set(soc, "55", {"device_class": "battery"})
    grid = {}
    names = {f"test_grid_voltage_l{n}": n for n in (1, 2, 3)}
    names |= {f"test_ovp_l{n}": None for n in (1, 2, 3)}
    for name, n in names.items():
        entity = f"sensor.{name}"
        if name not in unregistered:
            registry.async_get_or_create(
                "sensor",
                phase_platform,
                f"uid-{name}",
                suggested_object_id=name,
                original_device_class="voltage",
            )
        hass.states.async_set(entity, "231", {"device_class": "voltage"})
        if n is not None:
            grid[f"phase_{n}"] = entity
    return soc, grid


async def test_registered_yaml_anchor_without_device_uses_states_scope(hass) -> None:
    soc, grid = _yaml_platform_setup(hass)
    assert er.async_get(hass).async_get(soc).device_id is None
    assert discover_phase_voltages(hass, soc) == grid
    summary = summarize_phase_voltage_discovery(hass, soc)
    assert summary["scope"] == "states"
    assert summary["candidates"] == {"1": 1, "2": 1, "3": 1}


async def test_registered_yaml_anchor_skips_other_platform_voltages(hass) -> None:
    soc, _grid = _yaml_platform_setup(hass, phase_platform="other_platform")
    assert discover_phase_voltages(hass, soc) == {}
    summary = summarize_phase_voltage_discovery(hass, soc)
    assert summary["scope"] == "states"
    assert summary["candidates"] == {"1": 0, "2": 0, "3": 0}


async def test_registered_yaml_anchor_mixes_registered_and_unregistered(hass) -> None:
    soc, grid = _yaml_platform_setup(hass, unregistered=("test_grid_voltage_l2",))
    assert er.async_get(hass).async_get(grid["phase_2"]) is None
    assert discover_phase_voltages(hass, soc) == grid


async def test_registry_anchor_keeps_registry_scope(hass) -> None:
    soc, _grid = _register(hass)
    assert summarize_phase_voltage_discovery(hass, soc)["scope"] != "states"


async def test_stored_form_mapping_round_trips_to_phase_voltage_source(hass) -> None:
    """A mapping stored by the options form is used ahead of discovery."""
    from custom_components.alpha_ems_manager.config_flow import (
        _OUTAGE_PHASE_FIELDS,
    )

    assert _OUTAGE_PHASE_FIELDS == (
        "outage_phase_voltage_1",
        "outage_phase_voltage_2",
        "outage_phase_voltage_3",
    )
    stored = {f"phase_{n}": f"sensor.test_manual_l{n}" for n in (1, 2, 3)}
    options = {"outage_detect_phase_voltages": stored}
    _, discovered = _register(hass)
    assert effective_phases(options, discovered) == stored
    for entity_id in stored.values():
        hass.states.async_set(entity_id, "230.0")
    outage = OutagePublisher(options, discovered).update(hass.states, datetime.now(UTC))
    view = grid_outage_view(outage)
    assert view.source == "phase_voltage"
    assert view.is_on is False


# --- age from last_reported (hotfix: stable voltage must stay GOOD) -----------

_NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
_PHASES = {f"phase_{n}": f"sensor.test_age_l{n}" for n in (1, 2, 3)}


class _FakeState:
    """A Home Assistant state stand-in; ``last_reported`` can be left out."""

    def __init__(self, state, updated_ago_s, reported_ago_s=None):
        self.state = state
        self.last_updated = _NOW - timedelta(seconds=updated_ago_s)
        if reported_ago_s is not None:
            self.last_reported = _NOW - timedelta(seconds=reported_ago_s)


def _publish(states, options=None):
    publisher = OutagePublisher(options or {}, _PHASES)
    return publisher.update(states, _NOW)


def _all_phases(updated_ago_s, reported_ago_s=None, value="231"):
    return {
        entity: _FakeState(value, updated_ago_s, reported_ago_s)
        for entity in _PHASES.values()
    }


def test_stable_voltage_with_fresh_last_reported_stays_good() -> None:
    """AC-2 (a): old last_updated, fresh last_reported keeps the source GOOD."""
    outage = _publish(_all_phases(updated_ago_s=900, reported_ago_s=5))
    assert outage["grid"]["status"] == "good"
    assert outage["source_unknown"] is False
    assert {v["reason"] for v in outage["grid"]["inputs"].values()} == {"ok"}
    assert outage["grid"]["inputs"]["phase_1"]["age_s"] == 5.0


def test_both_timestamps_old_is_unknown_with_reason_stale() -> None:
    """AC-3 (b): both timestamps beyond the 120 s limit give UNKNOWN."""
    outage = _publish(_all_phases(updated_ago_s=900, reported_ago_s=300))
    assert outage["grid"]["status"] == "unknown"
    assert outage["source_unknown"] is True
    for entry in outage["grid"]["inputs"].values():
        assert entry["reason"] == "stale"
        assert entry["available"] is False


def test_limit_stays_120_seconds() -> None:
    """AC-1: the staleness limit is unchanged."""
    ok = _publish(_all_phases(900, 120))
    assert ok["grid"]["status"] == "good"
    late = _publish(_all_phases(900, 121))
    assert late["grid"]["inputs"]["phase_1"]["reason"] == "stale"


def test_without_last_reported_the_last_updated_rule_stays() -> None:
    """AC-1 (c): no last_reported falls back to last_updated, fresh and old."""
    fresh = _publish(_all_phases(updated_ago_s=10))
    assert fresh["grid"]["status"] == "good"
    old = _publish(_all_phases(updated_ago_s=500))
    assert old["grid"]["status"] == "unknown"
    assert old["grid"]["inputs"]["phase_2"]["reason"] == "stale"


def test_non_datetime_last_reported_falls_back_to_last_updated() -> None:
    """AC-1 (c): a last_reported that is not a datetime is ignored."""
    states = _all_phases(updated_ago_s=500)
    for state in states.values():
        state.last_reported = "not a datetime"
    outage = _publish(states)
    assert outage["grid"]["inputs"]["phase_1"]["reason"] == "stale"


def test_stale_last_reported_does_not_hide_a_fresh_last_updated() -> None:
    """The fresher of the two wins in both directions."""
    outage = _publish(_all_phases(updated_ago_s=5, reported_ago_s=900))
    assert outage["grid"]["status"] == "good"


def test_future_timestamp_gives_reason_future_timestamp() -> None:
    """AC-3 (d): a timestamp in the future is an unavailable reading."""
    states = _all_phases(updated_ago_s=5, reported_ago_s=5)
    future = _FakeState("231", updated_ago_s=-60, reported_ago_s=-60)
    states[_PHASES["phase_2"]] = future
    outage = _publish(states)
    entry = outage["grid"]["inputs"]["phase_2"]
    assert entry["reason"] == "future_timestamp"
    assert entry["available"] is False
    assert outage["grid"]["status"] == "unknown"


def test_reasons_missing_unavailable_and_non_numeric() -> None:
    """Every reason value is reported per phase."""
    states = {
        _PHASES["phase_2"]: _FakeState("unavailable", 5, 5),
        _PHASES["phase_3"]: _FakeState("abc", 5, 5),
    }
    inputs = _publish(states)["grid"]["inputs"]
    assert inputs["phase_1"] == {"age_s": None, "reason": "missing", "available": False}
    assert inputs["phase_2"]["reason"] == "unavailable_state"
    assert inputs["phase_3"]["reason"] == "non_numeric"


def test_inputs_block_has_work_mode_and_no_ids_or_values() -> None:
    """AC-4: work mode is listed; no entity id and no voltage value leaks."""
    options = {"outage_detect_inverter_work_mode": "sensor.test_work_mode"}
    states = _all_phases(900, 5, value="231.7")
    states["sensor.test_work_mode"] = _FakeState("Normal", 900, 10)
    outage = _publish(states, options)
    inputs = outage["grid"]["inputs"]
    assert set(inputs) == {"phase_1", "phase_2", "phase_3", "work_mode"}
    assert inputs["work_mode"] == {"age_s": 10.0, "reason": "ok", "available": True}
    for entry in inputs.values():
        assert set(entry) == {"age_s", "reason", "available"}
    text = repr(inputs)
    assert "sensor." not in text
    assert "231" not in text


# -- work-mode discovery (#2947) ---------------------------------------------


def _register_work_mode(hass, names, *, platform="test"):
    entry = MockConfigEntry(domain="test")
    entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("test", "dev")}
    )
    registry = er.async_get(hass)
    ids = {}
    for name in ["test_soc", *names]:
        ids[name] = registry.async_get_or_create(
            "sensor",
            platform,
            name,
            suggested_object_id=name,
            device_id=device.id,
        ).entity_id
    return ids


async def test_work_mode_found_by_prefix_and_token(hass) -> None:
    from custom_components.alpha_ems_manager.alphaess_recognition import (
        discover_work_mode,
    )

    ids = _register_work_mode(hass, ["test_inverter_work_mode", "test_power"])
    assert discover_work_mode(hass, ids["test_soc"]) == "sensor.test_inverter_work_mode"
    assert discover_work_mode(hass, None) is None


async def test_work_mode_other_prefix_or_ambiguous_is_not_used(hass) -> None:
    from custom_components.alpha_ems_manager.alphaess_recognition import (
        discover_work_mode,
    )

    ids = _register_work_mode(hass, ["device_work_mode"])
    assert discover_work_mode(hass, ids["test_soc"]) is None
    ids = _register_work_mode(hass, ["test_work_mode", "test_inverter_work_mode"])
    assert discover_work_mode(hass, ids["test_soc"]) is None


async def test_work_mode_manual_option_wins_over_discovery() -> None:
    from custom_components.alpha_ems_manager.ems.outage.publisher import (
        effective_work_mode,
    )

    manual = {"outage_detect_inverter_work_mode": "sensor.synthetic_manual_mode"}
    assert effective_work_mode(manual, "sensor.synthetic_found") == (
        "sensor.synthetic_manual_mode",
        "manual",
    )
    assert effective_work_mode({}, "sensor.synthetic_found") == (
        "sensor.synthetic_found",
        "discovered",
    )
    assert effective_work_mode({}, None) == (None, "none")
    assert outage_detection_configured({}, None, "sensor.synthetic_found")
    assert not outage_detection_configured({}, None, None)
