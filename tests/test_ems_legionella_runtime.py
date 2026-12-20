"""Legionella run recogniser: persistence, restore and feeding (synthetic)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from custom_components.alpha_ems_manager import ems_runner as r
from custom_components.alpha_ems_manager.const import (
    BOILER_SETPOINT_MAX_C,
    CONF_BOILER_PLANNING_ENABLED,
    CONF_BOILER_T_MAX_C,
    CONF_BOILER_TEMPERATURE_ENTITY,
)
from custom_components.alpha_ems_manager.ems.assets.boiler_legionella import (
    LegionellaTracker,
)
from custom_components.alpha_ems_manager.ems_runtime.legionella import (
    feed_legionella,
    persist_legionella,
    restore_legionella,
)

UTC = UTC
T0 = datetime(2027, 1, 5, 2, 0, tzinfo=UTC)


class _Store:
    def __init__(self, data=None):
        self.data = dict(data or {})

    def get(self, key):
        return self.data.get(key)

    def set_section(self, key, value):
        self.data[key] = value
        return True


def _hass(states):
    def get(eid):
        if eid not in states:
            return None
        return SimpleNamespace(
            state=str(states[eid]), attributes={"unit_of_measurement": "W"}
        )

    return SimpleNamespace(states=SimpleNamespace(get=get))


def _coord(states, options, store=None, role=True):
    return SimpleNamespace(
        hass=_hass(states),
        entry=SimpleNamespace(data={}, options=options),
        runtime_store=store,
        _role_entities={"boiler": ("sensor.boiler_w",)} if role else {},
        legionella_tracker=LegionellaTracker(),
    )


def _drive(coord, states, hours=4.0, temp=62.0):
    for k in range(int(hours * 4) + 1):
        states["sensor.tank"] = temp if k == 8 else 60.5
        feed_legionella(coord, T0 + timedelta(minutes=15 * k))
    states["sensor.tank"] = 55.0
    feed_legionella(coord, T0 + timedelta(hours=hours + 0.25))


def test_persist_then_restore_into_new_coordinator() -> None:
    store = _Store()
    states = {"sensor.boiler_w": 2000}
    first = _coord(states, {CONF_BOILER_TEMPERATURE_ENTITY: "sensor.tank"}, store)
    _drive(first, states)
    assert "legionella" in store.data  # persisted when the run closed
    second = _coord({}, {}, store)
    second.legionella_tracker = None
    restored = restore_legionella(second)
    assert restored.last_cycle == T0
    assert restored.peak_c == 62.0
    assert restored.windows == first.legionella_tracker.windows
    assert restored.next_due == T0 + timedelta(days=7)


def test_corrupt_section_restores_empty_tracker() -> None:
    for junk in ("corrupt", 5, {"windows": [None, "x"]}, {"last_cycle": 7}):
        coord = _coord({}, {}, _Store({"legionella": junk}))
        tracker = restore_legionella(coord)
        assert tracker.last_cycle is None
        assert tracker.windows == []


def test_persist_without_store_is_silent() -> None:
    persist_legionella(_coord({}, {}, None))


def test_feed_records_a_run_with_planning_off() -> None:
    states = {"sensor.boiler_w": 2000}
    opts = {
        CONF_BOILER_PLANNING_ENABLED: False,
        CONF_BOILER_TEMPERATURE_ENTITY: "sensor.tank",
    }
    coord = _coord(states, opts, _Store())
    _drive(coord, states)
    assert coord.legionella_tracker.last_cycle == T0


def test_feed_without_temperature_entity_or_power_role_records_nothing() -> None:
    states = {"sensor.boiler_w": 2000}
    no_entity = _coord(states, {}, _Store())
    _drive(no_entity, states)
    assert no_entity.legionella_tracker.last_cycle is None
    no_role = _coord(
        states, {CONF_BOILER_TEMPERATURE_ENTITY: "sensor.tank"}, _Store(), role=False
    )
    _drive(no_role, states)
    assert no_role.legionella_tracker.last_cycle is None


def test_feed_never_raises_on_broken_hass() -> None:
    coord = SimpleNamespace(legionella_tracker=LegionellaTracker())
    feed_legionella(coord, T0)


def test_setpoint_cap_stays_60_and_clamps_a_65_option() -> None:
    assert BOILER_SETPOINT_MAX_C == 60
    opts = {
        CONF_BOILER_PLANNING_ENABLED: True,
        CONF_BOILER_TEMPERATURE_ENTITY: "sensor.tank",
        CONF_BOILER_T_MAX_C: 65.0,
    }
    coord = _coord({"sensor.tank": 48.0}, opts)
    inp = r.boiler_from_options(coord, opts, now=T0)
    assert inp is not None
    assert inp.t_max_c == 60.0
