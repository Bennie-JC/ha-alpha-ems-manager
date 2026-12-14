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
    states.set("sensor.test_mode", "grid" if volts != "0" else "backup", at)


def _coordinator(options: dict, states: _States) -> AlphaEmsCoordinator:
    coordinator = object.__new__(AlphaEmsCoordinator)
    coordinator.entry = SimpleNamespace(data={}, options=options)
    coordinator.hass = SimpleNamespace(states=states)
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
