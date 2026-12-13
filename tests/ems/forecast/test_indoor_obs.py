"""IndoorBuffer, observed_indoor_c, record_indoor and the boundary wiring."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from custom_components.alpha_ems_manager import coordinator as coordinator_module
from custom_components.alpha_ems_manager.const import (
    CONF_AIRCO_INDOOR_TEMPERATURE_ENTITY,
)
from custom_components.alpha_ems_manager.ems.forecast.indoor_obs import (
    CAPACITY_HOURS,
    IndoorBuffer,
)
from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState
from custom_components.alpha_ems_manager.ems_runner import observed_indoor_c
from custom_components.alpha_ems_manager.ems_runtime.learned import record_indoor

T0 = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)


def _fill(buf, hour, indoor, airco, n=4):
    for q in range(n):
        buf.add(hour + timedelta(minutes=15 * q), indoor, airco)


def test_hourly_means_and_roundtrip() -> None:
    buf = IndoorBuffer()
    _fill(buf, T0, 20.0, 1.0)
    _fill(buf, T0 + timedelta(hours=1), 21.0, 2.0, n=2)
    buf.add(T0 + timedelta(hours=2), 22.0, None)  # closes hour 1, opens hour 2
    assert buf.hourly() == [(T0, 20.0, 1.0), (T0 + timedelta(hours=1), 21.0, 2.0)]
    again = IndoorBuffer.from_state(buf.to_state())
    assert again.hourly() == buf.hourly()
    _fill(again, T0 + timedelta(hours=2), 22.0, None)  # open samples survived
    again.add(T0 + timedelta(hours=3), 1.0, 1.0)
    assert again.hourly()[-1] == (T0 + timedelta(hours=2), 22.0, None)


def test_missing_samples_give_none_never_zero() -> None:
    buf = IndoorBuffer()
    _fill(buf, T0, None, 1.5)  # indoor never readable
    _fill(buf, T0 + timedelta(hours=1), 20.0, None)  # airco never readable
    _fill(buf, T0 + timedelta(hours=2), 20.0, 1.0, n=1)  # too few samples
    buf.add(T0 + timedelta(hours=4), 20.0, 1.0)
    assert buf.hourly() == [
        (T0, None, 1.5),
        (T0 + timedelta(hours=1), 20.0, None),
        (T0 + timedelta(hours=2), None, None),
    ]


def test_capped_at_14_days() -> None:
    buf = IndoorBuffer()
    for h in range(CAPACITY_HOURS + 30):
        _fill(buf, T0 + timedelta(hours=h), 20.0, 1.0)
    buf.add(T0 + timedelta(hours=CAPACITY_HOURS + 30), 20.0, 1.0)
    rows = buf.hourly()
    assert CAPACITY_HOURS == 336
    assert len(rows) == CAPACITY_HOURS
    assert rows[0][0] == T0 + timedelta(hours=30)
    assert len(IndoorBuffer.from_state(buf.to_state()).hourly()) == CAPACITY_HOURS


def test_corrupt_state_gives_empty_buffer() -> None:
    for bad in ("x", None, {"start": "nope"}, {"start": T0.isoformat(), "indoor": [1]}):
        assert IndoorBuffer.from_state(bad).hourly() == []


def _hass(states):
    def get(entity_id):
        if entity_id not in states:
            return None
        return SimpleNamespace(state=states[entity_id], attributes={})

    return SimpleNamespace(hass=SimpleNamespace(states=SimpleNamespace(get=get)))


def test_observed_indoor_c() -> None:
    c = _hass({"sensor.in": "21.5", "sensor.off": "unavailable"})
    assert (
        observed_indoor_c(c, {CONF_AIRCO_INDOOR_TEMPERATURE_ENTITY: "sensor.in"})
        == 21.5
    )
    assert observed_indoor_c(c, {}) is None
    assert (
        observed_indoor_c(c, {CONF_AIRCO_INDOOR_TEMPERATURE_ENTITY: "sensor.off"})
        is None
    )
    assert (
        observed_indoor_c(c, {CONF_AIRCO_INDOOR_TEMPERATURE_ENTITY: "sensor.gone"})
        is None
    )


def _coord() -> SimpleNamespace:
    return SimpleNamespace(
        ems_learned=LearnedState(thermal={"keep": 1}), ems_store=MagicMock()
    )


def test_record_indoor_persists_only_when_hour_closes() -> None:
    coord = _coord()
    for q in range(4):
        record_indoor(coord, T0 + timedelta(minutes=15 * q), 20.0, 1.0)
    coord.ems_store.async_save.assert_not_called()
    record_indoor(coord, T0 + timedelta(hours=1), 20.0, 1.0)
    coord.ems_store.async_save.assert_called_once_with(coord.ems_learned)
    assert coord.ems_learned.thermal["keep"] == 1
    rows = IndoorBuffer.from_state(coord.ems_learned.thermal["rc_obs"]).hourly()
    assert rows == [(T0, 20.0, 1.0)]


def test_record_indoor_without_indoor_entity_stores_nothing() -> None:
    coord = _coord()
    before = coord.ems_learned
    for q in range(8):
        record_indoor(coord, T0 + timedelta(minutes=15 * q), None, 1.0)
    assert coord.ems_learned is before
    assert "rc_obs" not in coord.ems_learned.thermal
    coord.ems_store.async_save.assert_not_called()


def test_record_indoor_never_raises(caplog) -> None:
    coord = _coord()
    coord.ems_store.async_save.side_effect = RuntimeError("boom")
    for q in range(4):
        record_indoor(coord, T0 + timedelta(minutes=15 * q), 1.0, 1.0)
    record_indoor(coord, T0 + timedelta(hours=1), 1.0, 1.0)
    with caplog.at_level(logging.WARNING):
        record_indoor(SimpleNamespace(ems_learned=None), T0, 1.0, 1.0)
    assert "indoor temperature record failed" in caplog.text
    coord.ems_learned = LearnedState(thermal={"rc_obs": "garbage"})
    record_indoor(coord, T0, 1.0, 1.0)


def _boundary(role_entities, watts):
    coord = MagicMock(spec=coordinator_module.AlphaEmsCoordinator)
    coord.hass = MagicMock()
    coord._role_entities = role_entities
    with (
        patch.object(coordinator_module, "record_outdoor"),
        patch.object(coordinator_module, "record_indoor") as rec,
        patch.object(coordinator_module, "observed_indoor_c", return_value=21.0),
        patch.object(coordinator_module, "entry_options", return_value={}),
        patch.object(coordinator_module, "read_role_w", return_value=watts) as rw,
    ):
        coordinator_module.AlphaEmsCoordinator._handle_quarter_boundary(coord, T0)
    return coord, rec, rw


def test_boundary_passes_airco_kw() -> None:
    coord, rec, rw = _boundary({"airco": ("sensor.a",)}, 1500.0)
    rw.assert_called_once_with(coord.hass, ("sensor.a",))
    rec.assert_called_once_with(coord, T0, 21.0, 1.5)


def test_boundary_airco_none_without_role_or_unreadable() -> None:
    _, rec, rw = _boundary({}, 1500.0)
    rw.assert_not_called()
    rec.assert_called_once_with(rec.call_args.args[0], T0, 21.0, None)
    _, rec, _ = _boundary({"airco": ("sensor.a",)}, None)
    assert rec.call_args.args[3] is None


def test_boundary_without_role_entities_attribute_does_not_raise() -> None:
    coord = MagicMock(spec=coordinator_module.AlphaEmsCoordinator)
    coord.hass = MagicMock()
    with (
        patch.object(coordinator_module, "record_outdoor"),
        patch.object(coordinator_module, "record_indoor") as rec,
        patch.object(coordinator_module, "observed_indoor_c", return_value=21.0),
        patch.object(coordinator_module, "entry_options", return_value={}),
    ):
        coordinator_module.AlphaEmsCoordinator._handle_quarter_boundary(coord, T0)
    assert rec.call_args.args[3] is None
