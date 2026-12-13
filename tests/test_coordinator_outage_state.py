"""Outage state published on the coordinator data (#908). All state invented."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.ems.outage.const import (
    CONF_OUTAGE_CONFIRM_SECONDS,
    CONF_OUTAGE_DETECT_INVERTER_WORK_MODE,
    CONF_OUTAGE_DETECT_PHASE_VOLTAGES,
    CONF_OUTAGE_DETECT_UPS_BYPASS,
)
from custom_components.alpha_ems_manager.ems.outage.publisher import (
    OutagePublisher,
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
    states.set("sensor.ups", volts, at)


def _coordinator(options: dict, states: _States) -> AlphaEmsCoordinator:
    coordinator = object.__new__(AlphaEmsCoordinator)
    coordinator.entry = SimpleNamespace(data={}, options=options)
    coordinator.hass = SimpleNamespace(states=states)
    coordinator._outage_publisher = None
    return coordinator


OPTIONS = {
    CONF_OUTAGE_DETECT_PHASE_VOLTAGES: PHASES,
    CONF_OUTAGE_DETECT_UPS_BYPASS: "sensor.ups",
    CONF_OUTAGE_CONFIRM_SECONDS: 30,
}


def test_not_configured_publishes_none() -> None:
    coordinator = _coordinator({}, _States())
    assert coordinator._publish_outage(T0) is None
    assert not outage_detection_configured({CONF_OUTAGE_DETECT_UPS_BYPASS: ""})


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
    assert set(outage["sources"]) == {"phase_voltages", "ups_bypass"}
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
