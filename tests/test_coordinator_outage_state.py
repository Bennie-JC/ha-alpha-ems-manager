"""Outage state published on the coordinator data (#908). All state invented."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.ems.outage.const import (
    CONF_OUTAGE_CONFIRM_SECONDS,
    CONF_OUTAGE_DETECT_INVERTER_WORK_MODE,
    CONF_OUTAGE_DETECT_PHASE_VOLTAGES,
    CONF_OUTAGE_NUMERIC_UPS_ENABLED,
    CONF_OUTAGE_WORK_MODE_BAD_VALUES,
)
from custom_components.alpha_ems_manager.ems.outage.publisher import (
    OutagePublisher,
    grid_status,
    outage_detection_configured,
)

T0 = datetime(2027, 1, 1, 12, 0, tzinfo=UTC)
PHASES = ["sensor.l1", "sensor.l2", "sensor.l3"]


class _States:
    def __init__(self) -> None:
        self.values: dict[str, tuple[str, datetime]] = {}

    def set(self, entity_id: str, value: str, at: datetime) -> None:
        self.values[entity_id] = (value, at)

    def get(self, entity_id: str):
        item = self.values.get(entity_id)
        if item is None:
            return None
        return SimpleNamespace(state=item[0], last_updated=item[1])


def _grid(states: _States, volts: str, at: datetime) -> None:
    for entity in PHASES:
        states.set(entity, volts, at)
    states.set("sensor.test_mode", "grid" if volts != "0" else "backup", at)


def _count(coordinator) -> None:
    coordinator.refreshes += 1


def _coordinator(options: dict, states: _States) -> AlphaEmsCoordinator:
    coordinator = object.__new__(AlphaEmsCoordinator)
    coordinator.entry = SimpleNamespace(data={}, options=options)
    coordinator.hass = SimpleNamespace(
        states=states, async_create_task=lambda coro: coro
    )
    coordinator.refreshes = 0

    # Called (and counted) when the refresh is scheduled.
    coordinator.async_request_refresh = lambda: _count(coordinator)
    coordinator._outage_publisher = None
    return coordinator


OPTIONS = {
    CONF_OUTAGE_DETECT_PHASE_VOLTAGES: PHASES,
    CONF_OUTAGE_DETECT_INVERTER_WORK_MODE: "sensor.test_mode",
    CONF_OUTAGE_CONFIRM_SECONDS: 30,
}


def test_not_configured_publishes_none() -> None:
    coordinator = _coordinator({}, _States())
    assert coordinator._publish_outage(T0) is None
    assert not outage_detection_configured({"outage_detect_ups_bypass": "sensor.ups"})


def test_follows_the_state_machine_with_an_injected_clock() -> None:
    states = _States()
    coordinator = _coordinator(OPTIONS, states)
    seen = []
    # (seconds from T0, volts)
    steps = [(0, "230"), (10, "0"), (50, "0"), (60, "230"), (100000, "230")]
    for offset, volts in steps:
        now = T0 + timedelta(seconds=offset)
        _grid(states, volts, now)
        outage = coordinator._publish_outage(now)
        assert outage is not None
        seen.append(outage["state"])
    assert seen[0] == "normal"
    assert "confirmed" in seen
    assert seen[3] == "recovering"
    assert seen[-1] == "normal"
    assert set(outage["sources"]) == {"phase_voltages", "work_mode"}
    assert isinstance(outage["since"], datetime)


def test_a_failure_is_swallowed_and_logged(caplog) -> None:
    coordinator = _coordinator(OPTIONS, _States())
    coordinator.hass = SimpleNamespace(
        states=MagicMock(get=MagicMock(side_effect=RuntimeError("x")))
    )
    assert coordinator._publish_outage(T0) is None
    assert "Outage detection failed" in caplog.text


def test_work_mode_text_source_is_bad_on_a_backup_value() -> None:
    states = _States()
    publisher = OutagePublisher(
        {CONF_OUTAGE_DETECT_INVERTER_WORK_MODE: "sensor.test_mode"}
    )
    states.set("sensor.test_mode", "backup", T0)
    assert publisher.update(states, T0)["sources"] == {"work_mode": "bad"}
    states.set("sensor.test_mode", "unavailable", T0)
    assert publisher.update(states, T0)["sources"] == {"work_mode": "unknown"}


def test_confirmed_state_reaches_the_plan_floor(monkeypatch) -> None:
    """Call site: _publish_outage sets the flag, _build_battery_plan passes it."""
    from custom_components.alpha_ems_manager import coordinator as mod

    states = _States()
    coordinator = _coordinator(OPTIONS, states)
    coordinator.config = SimpleNamespace(
        battery_capacity_kwh=10.0,
        battery_max_charge_kw=5.0,
        battery_max_discharge_kw=5.0,
        battery_min_soc_percent=20.0,
    )
    coordinator.emergency_reserve = SimpleNamespace(
        enabled=True, current_reserve_frac=0.6
    )
    coordinator._read_soc_percent = lambda: 50.0
    coordinator._canonical_battery_power_w = lambda: 0.0
    captured: dict = {}
    monkeypatch.setattr(mod, "build_plan", lambda **kw: captured.update(kw))
    monkeypatch.setattr(
        mod, "resolve_coordinator_efficiency", lambda c: SimpleNamespace(value_pct=90)
    )
    monkeypatch.setattr(mod, "load_forecast_from", lambda *a, **k: None)
    monkeypatch.setattr(mod, "physical_floor_percent", lambda v, o, d=None: v)

    def floor_at(now, volts):
        _grid(states, volts, now)
        coordinator._publish_outage(now)
        coordinator._build_battery_plan(
            today=T0.date(), elapsed=0, baseline_today=None, tomorrow=None, tz_key="UTC"
        )
        return captured["discharge_floor_percent"]

    assert floor_at(T0, "230") == 60.0
    assert floor_at(T0 + timedelta(seconds=10), "0") == 60.0  # suspected
    assert floor_at(T0 + timedelta(seconds=50), "0") == 20.0  # confirmed
    assert floor_at(T0 + timedelta(seconds=60), "230") == 60.0  # restored


def _step(coordinator, states, offset, volts):
    now = T0 + timedelta(seconds=offset)
    _grid(states, volts, now)
    return coordinator._publish_outage(now)["state"]


def test_one_refresh_on_active_to_normal_only() -> None:
    states = _States()
    coordinator = _coordinator(OPTIONS, states)
    seq = [(0, "230"), (10, "0"), (50, "0"), (60, "230")]
    counts = []
    for offset, volts in seq:
        _step(coordinator, states, offset, volts)
        counts.append(coordinator.refreshes)
    # normal, suspected, confirmed, recovering: still no restoration.
    assert counts == [0, 0, 0, 0]
    assert _step(coordinator, states, 100000, "230") == "normal"
    assert coordinator.refreshes == 1
    assert _step(coordinator, states, 100100, "230") == "normal"
    assert coordinator.refreshes == 1  # normal -> normal


def test_flapping_requests_one_refresh_per_restoration() -> None:
    states = _States()
    coordinator = _coordinator(OPTIONS, states)
    t = 0
    for cycle in range(1, 4):
        for volts, step in (("0", 10), ("0", 50), ("230", 10), ("230", 100000)):
            t += step
            _step(coordinator, states, t, volts)
        assert coordinator.refreshes == cycle


def test_active_to_none_requests_no_refresh() -> None:
    states = _States()
    coordinator = _coordinator(OPTIONS, states)
    _step(coordinator, states, 0, "230")
    _step(coordinator, states, 10, "0")
    assert coordinator._outage_active is True
    coordinator.entry.options = {}  # detection switched off
    assert coordinator._publish_outage(T0 + timedelta(seconds=20)) is None
    assert coordinator._outage_active is False
    assert coordinator.refreshes == 0
    # Detection is back and the grid is fine: the episode was dropped, so
    # a normal state is not a restoration either.
    coordinator.entry.options = OPTIONS
    assert _step(coordinator, states, 30, "230") == "normal"
    assert coordinator.refreshes == 0


# Reserve off, on-not-raised (reserve at or below the resting cutoff), on-raised.
RESERVE_STATES = [
    pytest.param(
        SimpleNamespace(enabled=False, current_reserve_frac=0.6), False, id="off"
    ),
    pytest.param(
        SimpleNamespace(enabled=True, current_reserve_frac=0.0), False, id="not-raised"
    ),
    pytest.param(
        SimpleNamespace(enabled=True, current_reserve_frac=0.6), True, id="raised"
    ),
]


@pytest.mark.parametrize(("decision", "raised"), RESERVE_STATES)
def test_reserve_and_floor_hold_are_restored_in_the_restoring_refresh(
    decision, raised
) -> None:
    states = _States()
    coordinator = _coordinator(OPTIONS, states)
    coordinator.data = {}
    coordinator.emergency_reserve = decision
    readback = 8  # synthetic inverter cutoff, read back (never written)
    coordinator._discharge_cutoff_readback = lambda: readback

    def floors():
        return coordinator._reserve_floor_percent(), coordinator._floor_hold_percent()

    _step(coordinator, states, 0, "230")
    before = floors()
    assert (before[0] is not None) is raised
    if raised:
        assert before[0] > readback and before[1] == before[0]
    else:
        assert before == (None, None)
    _step(coordinator, states, 10, "0")
    _step(coordinator, states, 50, "0")  # confirmed: reserve released
    assert coordinator._outage_confirmed is True
    assert floors() == (None, None)
    _step(coordinator, states, 60, "230")  # recovering: nothing restored yet
    assert coordinator.refreshes == 0
    assert _step(coordinator, states, 100000, "230") == "normal"
    # In the refresh the transition requested, the floors are back.
    assert coordinator.refreshes == 1
    assert coordinator._outage_confirmed is False
    assert floors() == before


DISCOVERED = {"phase_1": "sensor.d1", "phase_2": "sensor.d2", "phase_3": "sensor.d3"}


def _discover(monkeypatch, found: dict[str, str]) -> None:
    monkeypatch.setattr(
        "custom_components.alpha_ems_manager.coordinator.discover_phase_voltages",
        lambda hass, anchor: dict(found),
    )


def _set_phases(states: _States, volts: dict[str, str], at: datetime) -> None:
    for entity, value in volts.items():
        states.set(entity, value, at)


def test_discovered_phases_are_the_default_source(monkeypatch) -> None:
    """AC-1: no option set, phases discovered: detection runs and publishes."""
    _discover(monkeypatch, DISCOVERED)
    states = _States()
    coordinator = _coordinator({}, states)
    _set_phases(states, dict.fromkeys(DISCOVERED.values(), "230"), T0)
    outage = coordinator._publish_outage(T0)
    assert outage["state"] == "normal"
    assert outage["sources"] == {"phase_voltages": "good"}
    assert outage["grid"] == {
        "source": "phase_voltage",
        "status": "good",
        "unknown": False,
        "inputs": {
            f"phase_{n}": {"age_s": 0.0, "reason": "ok", "available": True}
            for n in (1, 2, 3)
        },
    }
    assert outage["source"] == "phase_voltage"
    assert coordinator.outage_status is outage


def test_no_discovery_and_no_option_keeps_detection_off(monkeypatch) -> None:
    """AC-2: nothing found, nothing set: None as before."""
    _discover(monkeypatch, {})
    coordinator = _coordinator({}, _States())
    assert coordinator._publish_outage(T0) is None
    assert coordinator.outage_status is None
    assert coordinator._outage_confirmed is False


def test_configured_phases_win_over_discovered(monkeypatch) -> None:
    _discover(monkeypatch, DISCOVERED)
    states = _States()
    coordinator = _coordinator({CONF_OUTAGE_DETECT_PHASE_VOLTAGES: PHASES}, states)
    _set_phases(states, dict.fromkeys(PHASES, "230"), T0)
    assert coordinator._publish_outage(T0)["sources"] == {"phase_voltages": "good"}
    assert coordinator._outage_publisher.discovered_phases == {}


def _confirm_run(coordinator, states, volts_at) -> list[str]:
    seen = []
    for offset in (0, 10, 50, 80):
        now = T0 + timedelta(seconds=offset)
        _set_phases(states, volts_at(offset), now)
        seen.append(coordinator._publish_outage(now)["state"])
    return seen


@pytest.mark.parametrize(
    "volts",
    [
        # one phase zero among good ones
        {"sensor.d1": "230", "sensor.d2": "0", "sensor.d3": "230"},
        # one phase unavailable
        {"sensor.d1": "230", "sensor.d2": "unavailable", "sensor.d3": "230"},
        # one phase reads nothing usable
        {"sensor.d1": "230", "sensor.d2": "x", "sensor.d3": "230"},
        # all phases unavailable
        dict.fromkeys(DISCOVERED.values(), "unavailable"),
    ],
)
def test_misfire_guard_never_confirms(monkeypatch, volts) -> None:
    """AC-5/AC-6: missing or doubtful readings never reach CONFIRMED."""
    _discover(monkeypatch, DISCOVERED)
    states = _States()
    coordinator = _coordinator({}, states)
    assert "confirmed" not in _confirm_run(coordinator, states, lambda _o: volts)
    assert coordinator._outage_confirmed is False


def test_stale_phase_never_confirms(monkeypatch) -> None:
    _discover(monkeypatch, DISCOVERED)
    states = _States()
    coordinator = _coordinator({}, states)
    old = T0 - timedelta(hours=1)
    seen = []
    for offset in (0, 10, 50, 80):
        now = T0 + timedelta(seconds=offset)
        _set_phases(states, dict.fromkeys(DISCOVERED.values(), "0"), old)
        seen.append(coordinator._publish_outage(now)["state"])
    assert "confirmed" not in seen


def test_valid_fresh_low_readings_confirm_after_the_confirm_time(monkeypatch) -> None:
    """Phase voltage plus a second BAD source confirms (the machine needs two)."""
    _discover(monkeypatch, DISCOVERED)
    states = _States()
    options = {CONF_OUTAGE_DETECT_INVERTER_WORK_MODE: "sensor.test_mode"}
    coordinator = _coordinator(options, states)
    states.set("sensor.test_mode", "backup", T0)
    seen = []
    for offset in (0, 10, 50, 80):
        now = T0 + timedelta(seconds=offset)
        _set_phases(states, dict.fromkeys(DISCOVERED.values(), "40"), now)
        states.set("sensor.test_mode", "backup", now)
        seen.append(coordinator._publish_outage(now)["state"])
    assert seen[0] != "confirmed" and seen[-1] == "confirmed"
    assert coordinator._outage_confirmed is True


def test_phase_only_default_confirms_and_releases(monkeypatch) -> None:
    """AC-6 positive path on the default configuration: no work mode, no option."""
    _discover(monkeypatch, DISCOVERED)
    states = _States()
    coordinator = _coordinator({}, states)
    seen = []
    for offset in (0, 10, 50, 80):
        now = T0 + timedelta(seconds=offset)
        _set_phases(states, dict.fromkeys(DISCOVERED.values(), "40"), now)
        seen.append(coordinator._publish_outage(now)["state"])
    assert seen[0] != "confirmed" and seen[-1] == "confirmed"
    assert coordinator._outage_confirmed is True
    now = T0 + timedelta(seconds=90)
    _set_phases(states, dict.fromkeys(DISCOVERED.values(), "230"), now)
    assert coordinator._publish_outage(now)["state"] == "recovering"


@pytest.mark.parametrize(
    "volts",
    [
        {"sensor.d1": "0", "sensor.d2": "230", "sensor.d3": "230"},
        {"sensor.d1": "40", "sensor.d2": "unavailable", "sensor.d3": "40"},
        {"sensor.d1": "40", "sensor.d2": "x", "sensor.d3": "40"},
        {"sensor.d1": "0", "sensor.d2": "0", "sensor.d3": "unknown"},
    ],
)
def test_phase_only_misfire_never_confirms(monkeypatch, volts) -> None:
    """The single-source path keeps the guard: doubtful phases never confirm."""
    _discover(monkeypatch, DISCOVERED)
    states = _States()
    coordinator = _coordinator({}, states)
    seen = []
    for offset in (0, 10, 50, 80, 200):
        now = T0 + timedelta(seconds=offset)
        _set_phases(states, volts, now)
        seen.append(coordinator._publish_outage(now)["state"])
    assert "confirmed" not in seen
    assert coordinator._outage_confirmed is False


def test_one_zero_phase_with_a_bad_work_mode_never_confirms(monkeypatch) -> None:
    _discover(monkeypatch, DISCOVERED)
    states = _States()
    coordinator = _coordinator(
        {CONF_OUTAGE_DETECT_INVERTER_WORK_MODE: "sensor.test_mode"}, states
    )
    seen = []
    for offset in (0, 10, 50, 80):
        now = T0 + timedelta(seconds=offset)
        _set_phases(
            states, {"sensor.d1": "230", "sensor.d2": "0", "sensor.d3": "230"}, now
        )
        states.set("sensor.test_mode", "backup", now)
        seen.append(coordinator._publish_outage(now)["state"])
    assert "confirmed" not in seen


def test_work_mode_options_reach_the_publisher(monkeypatch) -> None:
    """AC-9: both options flow through _detect_outage into OutagePublisher."""
    _discover(monkeypatch, {})
    base = {CONF_OUTAGE_DETECT_INVERTER_WORK_MODE: "sensor.test_mode"}
    states = _States()
    states.set("sensor.test_mode", "7", T0)

    unset = _coordinator(dict(base), states)
    assert unset._publish_outage(T0)["sources"] == {"work_mode": "good"}

    listed = _coordinator({**base, CONF_OUTAGE_WORK_MODE_BAD_VALUES: [7]}, states)
    assert listed._publish_outage(T0)["sources"] == {"work_mode": "bad"}
    assert listed._outage_publisher._options[CONF_OUTAGE_WORK_MODE_BAD_VALUES] == [7]

    states.set("sensor.test_mode", "2.0", T0)
    # Unset counts as on once a work-mode entity exists (#2947).
    off = _coordinator(dict(base), states)
    assert off._publish_outage(T0)["sources"] == {"work_mode": "bad"}
    flag_false = _coordinator({**base, CONF_OUTAGE_NUMERIC_UPS_ENABLED: False}, states)
    assert flag_false._publish_outage(T0)["sources"] == {"work_mode": "good"}
    on = _coordinator({**base, CONF_OUTAGE_NUMERIC_UPS_ENABLED: True}, states)
    assert on._publish_outage(T0)["sources"] == {"work_mode": "bad"}
    assert on._publish_outage(T0)["source"] == "work_mode"
    assert on._publish_outage(T0)["grid"] == {
        "source": "work_mode",
        "status": "bad",
        "unknown": False,
        "inputs": {"work_mode": {"age_s": 0.0, "reason": "ok", "available": True}},
    }


def test_empty_bad_list_falls_back_to_the_default_list() -> None:
    states = _States()
    states.set("sensor.test_mode", "backup", T0)
    publisher = OutagePublisher(
        {
            CONF_OUTAGE_DETECT_INVERTER_WORK_MODE: "sensor.test_mode",
            CONF_OUTAGE_WORK_MODE_BAD_VALUES: [],
        }
    )
    assert publisher.update(states, T0)["sources"] == {"work_mode": "bad"}


@pytest.mark.parametrize(
    ("sources", "expected"),
    [
        ({}, ("none", "unknown", True)),
        ({"phase_voltages": "unknown"}, ("phase_voltage", "unknown", True)),
        ({"work_mode": "unknown"}, ("work_mode", "unknown", True)),
        (
            {"phase_voltages": "good", "work_mode": "unknown"},
            ("phase_voltage", "unknown", True),
        ),
        ({"phase_voltages": "good"}, ("phase_voltage", "good", False)),
        ({"phase_voltages": "good", "work_mode": "bad"}, ("work_mode", "bad", False)),
    ],
)
def test_grid_status_unknown_stays_unknown(sources, expected) -> None:
    grid = grid_status(sources)
    assert (grid["source"], grid["status"], grid["unknown"]) == expected


class _Bus:
    def __init__(self) -> None:
        self.listeners: dict[str, list] = {}

    def async_listen(self, event_type, cb):
        self.listeners.setdefault(event_type, []).append(cb)
        return lambda: self.listeners[event_type].remove(cb)


def _auto_coordinator(monkeypatch, options, found: list, states=None):
    """Coordinator whose auto-detection reads a synthetic snapshot (counted)."""
    from custom_components.alpha_ems_manager.ems_runtime import outage_autodetect as mod

    reads: list[int] = []
    monkeypatch.setattr(mod, "read_snapshot", lambda hass: reads.append(1) or "snap")
    monkeypatch.setattr(mod, "detect_phase_voltages", lambda snap: dict(found[0]))
    _discover(monkeypatch, {})
    coordinator = _coordinator(options, states or _States())
    coordinator.hass.bus = _Bus()
    coordinator._outage_autodetect = mod.OutageAutodetectCache(coordinator.hass)
    return coordinator, reads


def test_autodetected_phases_used_when_option_empty(monkeypatch) -> None:
    states = _States()
    coordinator, _reads = _auto_coordinator(monkeypatch, {}, [DISCOVERED], states)
    _set_phases(states, dict.fromkeys(DISCOVERED.values(), "230"), T0)
    outage = coordinator._publish_outage(T0)
    assert outage["sources"] == {"phase_voltages": "good"}
    assert coordinator._outage_publisher.discovered_phases == DISCOVERED


def test_manual_option_overrides_autodetection(monkeypatch) -> None:
    states = _States()
    options = {CONF_OUTAGE_DETECT_PHASE_VOLTAGES: PHASES}
    coordinator, reads = _auto_coordinator(monkeypatch, options, [DISCOVERED], states)
    _set_phases(states, dict.fromkeys(PHASES, "230"), T0)
    _set_phases(states, dict.fromkeys(DISCOVERED.values(), "0"), T0)
    assert coordinator._publish_outage(T0)["sources"] == {"phase_voltages": "good"}
    assert reads == []


def test_registry_event_invalidates_and_no_event_means_no_reread(monkeypatch) -> None:
    found = [DISCOVERED]
    coordinator, reads = _auto_coordinator(monkeypatch, {}, found)
    unsub = coordinator._outage_autodetect.listen()
    for offset in (0, 10, 20):
        coordinator._detect_outage(T0 + timedelta(seconds=offset))
    assert len(reads) == 1
    other = {"phase_1": "sensor.n1"}
    found[0] = other
    # Still cached until an event arrives.
    coordinator._detect_outage(T0 + timedelta(seconds=30))
    assert coordinator._outage_publisher.discovered_phases == DISCOVERED
    (cb,) = coordinator.hass.bus.listeners["entity_registry_updated"]
    cb(SimpleNamespace(data={}))
    coordinator._detect_outage(T0 + timedelta(seconds=40))
    assert len(reads) == 2
    assert coordinator._outage_publisher.discovered_phases == other
    unsub()
    assert not any(coordinator.hass.bus.listeners.values())


def test_empty_result_is_retried_only_after_the_interval(monkeypatch) -> None:
    coordinator, reads = _auto_coordinator(monkeypatch, {}, [{}])
    assert coordinator._detect_outage(T0) is None
    coordinator._detect_outage(T0 + timedelta(seconds=299))
    assert len(reads) == 1
    coordinator._detect_outage(T0 + timedelta(seconds=300))
    assert len(reads) == 2
    assert coordinator._outage_publisher is None


def test_unreadable_source_is_unknown_and_flagged(monkeypatch) -> None:
    states = _States()
    coordinator, _reads = _auto_coordinator(monkeypatch, {}, [DISCOVERED], states)
    for offset in (0, 10, 60, 120):
        now = T0 + timedelta(seconds=offset)
        _set_phases(states, dict.fromkeys(DISCOVERED.values(), "unavailable"), now)
        outage = coordinator._publish_outage(now)
        assert outage["state"] == "normal"
        assert outage["source_unknown"] is True
    assert coordinator._outage_confirmed is False
    _set_phases(
        states, dict.fromkeys(DISCOVERED.values(), "230"), T0 + timedelta(seconds=130)
    )
    assert (
        coordinator._publish_outage(T0 + timedelta(seconds=130))["source_unknown"]
        is False
    )


def test_stale_source_is_unknown(monkeypatch) -> None:
    states = _States()
    coordinator, _reads = _auto_coordinator(monkeypatch, {}, [DISCOVERED], states)
    _set_phases(
        states, dict.fromkeys(DISCOVERED.values(), "0"), T0 - timedelta(hours=2)
    )
    outage = coordinator._publish_outage(T0)
    assert outage["state"] == "normal" and outage["source_unknown"] is True


# --- phase-voltage discovery across devices of the integration entry ---------


def _registry_coordinator(hass, *, other_entry: bool = False):
    from homeassistant.helpers import device_registry as dr
    from homeassistant.helpers import entity_registry as er
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    entry = MockConfigEntry(domain="test")
    entry.add_to_hass(hass)
    foreign = MockConfigEntry(domain="test")
    foreign.add_to_hass(hass)
    devices = dr.async_get(hass)
    registry = er.async_get(hass)
    dev_a = devices.async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("test", "a")}
    )
    owner = foreign if other_entry else entry
    dev_b = devices.async_get_or_create(
        config_entry_id=owner.entry_id, identifiers={("test", "b")}
    )

    def add(name, device, cfg, device_class):
        return registry.async_get_or_create(
            "sensor",
            "test",
            f"{name}-{device.id}",
            suggested_object_id=name,
            device_id=device.id,
            config_entry=cfg,
            original_device_class=device_class,
        ).entity_id

    soc = add("inv_battery_soc", dev_a, entry, "battery")
    volts = [add(f"inv_voltage_phase_{p}_grid", dev_b, owner, "voltage") for p in "abc"]
    coordinator = object.__new__(AlphaEmsCoordinator)
    coordinator.entry = SimpleNamespace(data={}, options={})
    coordinator.hass = hass
    coordinator.config = SimpleNamespace(battery_soc_entity=soc)
    coordinator._outage_publisher = None
    coordinator._outage_autodetect = SimpleNamespace(phases=lambda ts: {})
    return coordinator, volts


async def test_detect_outage_finds_phase_voltages_on_another_device(hass) -> None:
    coordinator, volts = _registry_coordinator(hass)
    for entity in volts:
        hass.states.async_set(entity, "230")
    outage = coordinator._detect_outage(datetime.now(UTC))
    assert outage["source"] == "phase_voltage"
    assert outage["state"] != "unknown"
    # The summary is kept whenever automatic discovery ran, also when all
    # three phases resolved.
    assert coordinator._outage_discovery["scope"] == "config_entry"
    assert coordinator._outage_discovery["candidates"] == {"1": 1, "2": 1, "3": 1}


async def test_states_scope_summary_is_kept_with_all_phases_found(hass) -> None:
    soc = "sensor.test_battery_soc"
    hass.states.async_set(soc, "50", {"device_class": "battery"})
    for n in (1, 2, 3):
        hass.states.async_set(
            f"sensor.test_grid_voltage_l{n}", "230", {"device_class": "voltage"}
        )
    coordinator = object.__new__(AlphaEmsCoordinator)
    coordinator.entry = SimpleNamespace(data={}, options={})
    coordinator.hass = hass
    coordinator.config = SimpleNamespace(battery_soc_entity=soc)
    coordinator._outage_publisher = None
    coordinator._outage_autodetect = SimpleNamespace(phases=lambda ts: {})
    outage = coordinator._detect_outage(datetime.now(UTC))
    assert outage["source"] == "phase_voltage"
    assert coordinator._outage_discovery["scope"] == "states"
    assert coordinator._outage_discovery["candidates"] == {"1": 1, "2": 1, "3": 1}


async def test_states_scope_for_registered_anchor_without_device_or_entry(
    hass,
) -> None:
    from homeassistant.helpers import entity_registry as er

    registry = er.async_get(hass)
    soc = registry.async_get_or_create(
        "sensor", "yaml_p", "uid-soc", suggested_object_id="test_battery_soc"
    ).entity_id
    hass.states.async_set(soc, "50", {"device_class": "battery"})
    volts = []
    for n in (1, 2, 3):
        entity = registry.async_get_or_create(
            "sensor",
            "yaml_p",
            f"uid-v{n}",
            suggested_object_id=f"test_grid_voltage_l{n}",
            original_device_class="voltage",
        ).entity_id
        volts.append(entity)
    coordinator = object.__new__(AlphaEmsCoordinator)
    coordinator.entry = SimpleNamespace(data={}, options={})
    coordinator.hass = hass
    coordinator.config = SimpleNamespace(battery_soc_entity=soc)
    coordinator._outage_publisher = None
    coordinator._outage_autodetect = SimpleNamespace(phases=lambda ts: {})
    for entity in volts:
        hass.states.async_set(entity, "230", {"device_class": "voltage"})
    outage = coordinator._detect_outage(datetime.now(UTC))
    assert outage["source"] == "phase_voltage"
    assert outage["state"] == "normal"
    assert coordinator._outage_discovery["scope"] == "states"
    # Zero volts on every phase: the outage is detected.
    seen = []
    for offset in (0, 10, 50, 80):
        for entity in volts:
            hass.states.async_set(entity, "0", {"device_class": "voltage"})
        seen.append(
            coordinator._detect_outage(datetime.now(UTC) + timedelta(seconds=offset))[
                "state"
            ]
        )
    assert seen[0] != "confirmed" and seen[-1] == "confirmed"


async def test_discovery_summary_is_kept_and_rate_limited(hass, monkeypatch) -> None:
    from custom_components.alpha_ems_manager import coordinator as module

    coordinator, _volts = _registry_coordinator(hass, other_entry=True)
    calls = []
    real = module.summarize_phase_voltage_discovery

    def counting(h, anchor):
        calls.append(anchor)
        return real(h, anchor)

    monkeypatch.setattr(module, "summarize_phase_voltage_discovery", counting)
    assert coordinator._detect_outage(T0) is None
    expected = {
        "scope": "config_entry",
        "candidates": {"1": 0, "2": 0, "3": 0},
        "dropped": {"1": "none", "2": "none", "3": "none"},
    }
    assert coordinator._outage_discovery == expected
    coordinator._detect_outage(T0 + timedelta(minutes=9))
    assert len(calls) == 1
    coordinator._detect_outage(T0 + timedelta(minutes=11))
    assert len(calls) == 2


def test_manual_phases_run_neither_discovery_function(monkeypatch) -> None:
    from custom_components.alpha_ems_manager import coordinator as module

    calls = []
    monkeypatch.setattr(
        module, "discover_phase_voltages", lambda *a: calls.append("d") or {}
    )
    monkeypatch.setattr(
        module, "summarize_phase_voltage_discovery", lambda *a: calls.append("s")
    )
    states = _States()
    coordinator = _coordinator({CONF_OUTAGE_DETECT_PHASE_VOLTAGES: PHASES}, states)
    _set_phases(states, dict.fromkeys(PHASES, "230"), T0)
    assert coordinator._detect_outage(T0) is not None
    assert calls == []
    assert getattr(coordinator, "_outage_discovery", None) is None


def test_failing_summary_does_not_change_detection(monkeypatch) -> None:
    from custom_components.alpha_ems_manager import coordinator as module

    def run(summary):
        _discover(monkeypatch, DISCOVERED)
        monkeypatch.setattr(module, "summarize_phase_voltage_discovery", summary)
        states = _States()
        coordinator = object.__new__(AlphaEmsCoordinator)
        coordinator.entry = SimpleNamespace(data={}, options={})
        coordinator.hass = SimpleNamespace(states=states)
        coordinator._outage_publisher = None
        coordinator._outage_autodetect = SimpleNamespace(phases=lambda ts: {})
        coordinator._outage_discovery = {"scope": "device"}
        # Two phases only, so the summary branch is entered.
        monkeypatch.setattr(
            module,
            "discover_phase_voltages",
            lambda h, a: {"phase_1": "sensor.d1", "phase_2": "sensor.d2"},
        )
        _set_phases(states, {"sensor.d1": "230", "sensor.d2": "230"}, T0)
        return coordinator, coordinator._detect_outage(T0)

    def boom(*_a):
        raise RuntimeError("boom")

    ok, ok_out = run(lambda *a: {"scope": "none"})
    bad, bad_out = run(boom)
    assert (bad_out["source"], bad_out["grid"]) == (ok_out["source"], ok_out["grid"])
    assert bad._outage_discovery == {"scope": "device"}
    assert ok._outage_discovery == {"scope": "none"}


def test_coordinator_without_new_attributes_still_detects(monkeypatch) -> None:
    _discover(monkeypatch, {})
    coordinator = _coordinator({}, _States())
    assert coordinator._detect_outage(T0) is None
    # The summary branch ran without the new attributes and did not raise.
    assert getattr(coordinator, "_outage_discovery", None) is not None


# --- light outage step on phase-voltage changes (#2941) -----------------------


def _light(monkeypatch, options, found=None, states=None):
    """Coordinator wired for the light step; listeners and timers are recorded."""
    from custom_components.alpha_ems_manager import coordinator as mod
    from custom_components.alpha_ems_manager.const import CONTROL_MODE_ACTIVE

    subs: list[dict] = []
    timers: list[dict] = []

    def track(hass, entities, cb):
        item = {"entities": list(entities), "cb": cb, "live": True}
        subs.append(item)

        def unsub():
            item["live"] = False

        return unsub

    def later(hass, delay, cb):
        item = {"delay": delay, "cb": cb, "live": True}
        timers.append(item)

        def unsub():
            item["live"] = False

        return unsub

    monkeypatch.setattr(mod, "async_track_state_change_event", track)
    monkeypatch.setattr(mod, "async_call_later", later)
    coordinator, reads = _auto_coordinator(
        monkeypatch, options, found or [{}], states or _States()
    )
    coordinator._outage_autodetect = None
    del coordinator._outage_autodetect
    coordinator._outage_voltage_unsub = None
    coordinator._outage_voltage_entities = ()
    coordinator._outage_registry_dirty = False
    coordinator._outage_registry_unsub = None
    coordinator._outage_voltage_last_run = None
    coordinator._outage_discovery_at = None
    coordinator.control_mode = CONTROL_MODE_ACTIVE
    coordinator.config = SimpleNamespace(control_execution_enabled=True)
    coordinator._schedule_options = {}
    coordinator._execution_lock = __import__("asyncio").Lock()
    stops: list[datetime] = []

    async def stop(now, snapshot):
        stops.append(now)
        return True

    coordinator._async_outage_stop = stop
    monkeypatch.setattr(mod, "read_snapshot", lambda hass, options=None: "snap")
    return coordinator, subs, timers, stops, reads


def _ev(old: str | None, new: str | None):
    def st(v):
        return None if v is None else SimpleNamespace(state=v)

    return SimpleNamespace(data={"old_state": st(old), "new_state": st(new)})


def _run(coordinator, event):
    """Drive the voltage callback and await the scheduled step."""
    import asyncio

    tasks: list = []
    coordinator.hass.async_create_task = lambda coro: tasks.append(coro)
    coordinator._handle_outage_voltage(event)
    for coro in tasks:
        asyncio.run(coro)
    return len(tasks)


def test_voltage_drop_stops_hold_without_refresh(monkeypatch) -> None:
    states = _States()
    options = {CONF_OUTAGE_DETECT_PHASE_VOLTAGES: PHASES}
    c, subs, _t, stops, _r = _light(monkeypatch, options, states=states)
    c._resubscribe_outage_voltage()
    assert subs[-1]["entities"] == sorted(PHASES)
    for entity in PHASES:
        states.set(entity, "0", dt_now())
    assert _run(c, _ev("230", "0")) == 1
    assert c._outage_active is True and len(stops) == 1
    assert c.refreshes == 0


def dt_now():
    from homeassistant.util import dt as dt_util

    return dt_util.now()


def test_confirmed_from_voltage_updates_alone(monkeypatch) -> None:
    states = _States()
    options = {
        CONF_OUTAGE_DETECT_PHASE_VOLTAGES: PHASES,
        CONF_OUTAGE_CONFIRM_SECONDS: 30,
    }
    c, _s, _t, _stops, _r = _light(monkeypatch, options, states=states)
    from custom_components.alpha_ems_manager import coordinator as mod

    for offset in (0, 40):
        at = T0 + timedelta(seconds=offset)
        monkeypatch.setattr(mod.dt_util, "now", lambda at=at: at)
        for entity in PHASES:
            states.set(entity, "0", at)
        c._outage_voltage_last_run = None
        _run(c, _ev("230", "0"))
        if offset == 0:
            assert c.outage_status["state"] == "suspected"
    assert c.outage_status["state"] == "confirmed"
    assert c._outage_confirmed is True


def test_rate_limit_skips_same_side_but_never_a_crossing(monkeypatch) -> None:
    options = {CONF_OUTAGE_DETECT_PHASE_VOLTAGES: PHASES}
    c, _s, _t, _stops, _r = _light(monkeypatch, options)
    assert _run(c, _ev("230", "229")) == 1
    assert _run(c, _ev("229", "228")) == 0
    assert _run(c, _ev("228", "0")) == 1
    assert c.refreshes == 0


def test_options_set_change_resubscribes_and_drops_old(monkeypatch) -> None:
    options = {CONF_OUTAGE_DETECT_PHASE_VOLTAGES: PHASES}
    c, subs, _t, _stops, _r = _light(monkeypatch, options)
    c._resubscribe_outage_voltage()
    c._resubscribe_outage_voltage()
    assert len(subs) == 1
    options[CONF_OUTAGE_DETECT_PHASE_VOLTAGES] = ["sensor.n1"]
    c._resubscribe_outage_voltage()
    assert [s["live"] for s in subs] == [False, True]
    assert subs[1]["entities"] == ["sensor.n1"]
    c._stop_outage_voltage_watch()
    assert not any(s["live"] for s in subs)


def test_registry_burst_one_recompute_and_resubscribe(monkeypatch) -> None:
    found = [{}]
    c, subs, timers, _stops, reads = _light(monkeypatch, {}, found)
    cache = c._get_outage_autodetect()
    assert c._get_outage_autodetect() is cache
    c._resubscribe_outage_voltage()
    assert subs == [] and len(reads) == 1
    found[0] = DISCOVERED
    for _ in range(5):
        cache._on_registry_event(SimpleNamespace(data={}))
    assert len(reads) == 1  # the callback only flags
    assert len(timers) == 1 and c._outage_registry_dirty is True
    timers[0]["cb"](T0)
    assert len(reads) == 2
    assert subs[-1]["entities"] == sorted(DISCOVERED.values())
    # An unchanged map does not re-subscribe.
    cache._on_registry_event(SimpleNamespace(data={}))
    timers[1]["cb"](T0)
    assert len(subs) == 1
    cache._on_registry_event(SimpleNamespace(data={}))
    c._stop_outage_voltage_watch()
    assert timers[2]["live"] is False and subs[0]["live"] is False


def test_lazy_cache_carries_callback(monkeypatch) -> None:
    c, _s, timers, _stops, _r = _light(monkeypatch, {}, [DISCOVERED])
    c._detect_outage(T0)
    c._outage_autodetect._on_registry_event(SimpleNamespace(data={}))
    assert len(timers) == 1


def test_cache_without_callback_unchanged() -> None:
    from custom_components.alpha_ems_manager.ems_runtime.outage_autodetect import (
        OutageAutodetectCache,
    )

    cache = OutageAutodetectCache(SimpleNamespace())
    cache._on_registry_event(SimpleNamespace(data={}))
    assert cache._valid is False
    calls = []
    cache = OutageAutodetectCache(
        SimpleNamespace(), on_invalidate=lambda: calls.append(1)
    )
    cache._on_registry_event(SimpleNamespace(data={}))
    assert calls == [1]


def test_manual_phases_win_for_the_listener(monkeypatch) -> None:
    options = {CONF_OUTAGE_DETECT_PHASE_VOLTAGES: PHASES}
    c, subs, _t, _stops, reads = _light(monkeypatch, options, [DISCOVERED])
    c._resubscribe_outage_voltage()
    assert subs[0]["entities"] == sorted(PHASES) and reads == []
