"""Wiring of the observed outdoor temperature: record_outdoor and its source."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from custom_components.alpha_ems_manager import coordinator as coordinator_module
from custom_components.alpha_ems_manager.const import (
    CONF_AIRCO_OUTDOOR_TEMPERATURE_ENTITY,
    CONF_AIRCO_PLANNING_ENABLED,
    CONF_WEATHER_ENTITY,
)
from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState
from custom_components.alpha_ems_manager.ems.forecast.weather_obs import ObsBuffer
from custom_components.alpha_ems_manager.ems_runner import observed_outdoor_c
from custom_components.alpha_ems_manager.ems_runtime.learned import record_outdoor

T0 = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)


def _coord() -> SimpleNamespace:
    return SimpleNamespace(
        ems_learned=LearnedState(weather={"keep": {"a": 1}}), ems_store=MagicMock()
    )


def test_record_outdoor_persists_hourly() -> None:
    coord = _coord()
    for q in range(4):
        record_outdoor(coord, T0 + timedelta(minutes=15 * q), 10.0)
    coord.ems_store.async_save.assert_not_called()
    record_outdoor(coord, T0 + timedelta(hours=1), 12.0)
    coord.ems_store.async_save.assert_called_once_with(coord.ems_learned)
    assert coord.ems_learned.weather["keep"] == {"a": 1}
    assert ObsBuffer.from_state(coord.ems_learned.weather["obs"]).hourly() == [
        (T0, 10.0)
    ]


def test_record_outdoor_never_raises(caplog) -> None:
    coord = _coord()
    coord.ems_store.async_save.side_effect = RuntimeError("boom")
    for q in range(5):
        record_outdoor(coord, T0 + timedelta(minutes=15 * q), 1.0)
    record_outdoor(coord, T0 + timedelta(hours=2), 1.0)
    broken = SimpleNamespace(ems_learned=None, ems_store=None)
    with caplog.at_level(logging.WARNING):
        record_outdoor(broken, T0, 1.0)
    coord.ems_learned = LearnedState(weather={"obs": "garbage"})
    record_outdoor(coord, T0, 1.0)


def _hass(states: dict[str, tuple[str, dict]]) -> SimpleNamespace:
    def get(entity_id):
        if entity_id not in states:
            return None
        state, attrs = states[entity_id]
        return SimpleNamespace(state=state, attributes=attrs)

    return SimpleNamespace(hass=SimpleNamespace(states=SimpleNamespace(get=get)))


def test_observed_outdoor_sources() -> None:
    c = _hass(
        {
            "sensor.out": ("7.5", {}),
            "weather.home": ("sunny", {"temperature": 3.0}),
        }
    )
    both = {
        CONF_AIRCO_OUTDOOR_TEMPERATURE_ENTITY: "sensor.out",
        CONF_WEATHER_ENTITY: "weather.home",
        CONF_AIRCO_PLANNING_ENABLED: False,
    }
    assert observed_outdoor_c(c, both) == 7.5
    assert observed_outdoor_c(c, {CONF_WEATHER_ENTITY: "weather.home"}) == 3.0
    assert observed_outdoor_c(c, {}) is None


def test_observed_outdoor_out_of_range_is_none() -> None:
    c = _hass(
        {
            "sensor.hot": ("999", {}),
            "sensor.off": ("unavailable", {}),
        }
    )
    assert (
        observed_outdoor_c(c, {CONF_AIRCO_OUTDOOR_TEMPERATURE_ENTITY: "sensor.hot"})
        is None
    )
    assert (
        observed_outdoor_c(c, {CONF_AIRCO_OUTDOOR_TEMPERATURE_ENTITY: "sensor.off"})
        is None
    )


def test_quarter_boundary_records_outdoor() -> None:
    coord = MagicMock(spec=coordinator_module.AlphaEmsCoordinator)
    coord.hass = MagicMock()
    coord._role_entities = {}
    now = T0
    with (
        patch.object(coordinator_module, "record_indoor"),
        patch.object(coordinator_module, "record_outdoor") as rec,
        patch.object(coordinator_module, "observed_outdoor_c", return_value=4.5) as obs,
        patch.object(coordinator_module, "entry_options", return_value={"o": 1}) as eo,
    ):
        coordinator_module.AlphaEmsCoordinator._handle_quarter_boundary(coord, now)
    eo.assert_called_once_with(coord)
    obs.assert_called_once_with(coord, {"o": 1})
    rec.assert_called_once_with(coord, now, 4.5)
