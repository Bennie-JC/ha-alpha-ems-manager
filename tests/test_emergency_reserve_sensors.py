"""The nine optional emergency reserve sensors."""

from __future__ import annotations

import asyncio
import dataclasses
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from homeassistant.components.sensor import SensorDeviceClass

from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager.const import (
    CONF_EMERGENCY_RESERVE_ENABLED,
    SENSOR_EMERGENCY_BACKUP_HOURS,
    SENSOR_EMERGENCY_INTERRUPTIONS,
    SENSOR_EMERGENCY_NEXT_CHANGE,
    SENSOR_EMERGENCY_RESERVE_COST,
    SENSOR_EMERGENCY_RESERVE_KWH,
    SENSOR_EMERGENCY_RESERVE_PERCENT,
    SENSOR_EMERGENCY_RESERVE_REASON,
    SENSOR_EMERGENCY_SOURCES,
    SENSOR_EMERGENCY_WEATHER_WARNINGS,
)
from custom_components.alpha_ems_manager.ems.emergency_reserve.types import (
    Interruption,
    ReserveDecision,
    RiskAssessment,
    RiskLevel,
    SourceReport,
    SourceStatus,
    WarningLevel,
    WeatherWarning,
)
from custom_components.alpha_ems_manager.sensor import (
    EMERGENCY_RESERVE_SENSORS,
    SENSORS,
    AlphaEmsSensor,
)

NOW = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)
BY_KEY = {d.key: d for d in EMERGENCY_RESERVE_SENSORS}


def _decision() -> ReserveDecision:
    warning = WeatherWarning(
        "wind", WarningLevel.ORANGE, NOW, NOW + timedelta(hours=6), "Utrecht"
    )
    outage = Interruption(
        NOW, NOW + timedelta(hours=2), None, True, "dso", "ref-123456"
    )
    return ReserveDecision(
        enabled=True,
        risk=RiskAssessment(
            RiskLevel.STORM,
            "storm_warning",
            "Orange wind warning",
            NOW,
            NOW + timedelta(hours=6),
            None,
            NOW,
        ),
        floor_frac_per_step=(0.8,),
        current_reserve_frac=0.8,
        current_reserve_kwh=8.0,
        backup_hours=12.5,
        next_change_at=NOW + timedelta(hours=6),
        next_change_frac=0.3,
        cost_eur=1.234,
        sources=(
            SourceReport(
                "knmi",
                SourceStatus.OK,
                NOW,
                timedelta(hours=1),
                warnings=(warning,),
                detail="fine",
            ),
            SourceReport(
                "dso",
                SourceStatus.OK,
                NOW,
                timedelta(hours=1),
                interruptions=(outage,),
            ),
            SourceReport("x", SourceStatus.ERROR, None, timedelta(hours=1)),
        ),
    )


def _sensor(key: str, decision, enforcement=None) -> AlphaEmsSensor:
    coordinator = SimpleNamespace(
        emergency_reserve=decision,
        reserve_enforcement=enforcement,
        last_update_success=True,
        entry=SimpleNamespace(entry_id="e1", title="t", data={}, options={}),
    )
    sensor = AlphaEmsSensor(coordinator, BY_KEY[key])
    sensor.hass = SimpleNamespace(config=SimpleNamespace(currency="EUR"))
    return sensor


def test_nine_sensors_with_unique_keys() -> None:
    assert len(BY_KEY) == 9
    assert not {d.key for d in SENSORS} & set(BY_KEY)
    assert not {d.name for d in SENSORS} & {d.name for d in BY_KEY.values()}


@pytest.mark.parametrize(
    ("key", "value", "unit", "device_class"),
    [
        (SENSOR_EMERGENCY_RESERVE_PERCENT, 80.0, "%", None),
        (
            SENSOR_EMERGENCY_RESERVE_KWH,
            8.0,
            "kWh",
            SensorDeviceClass.ENERGY_STORAGE,
        ),
        (SENSOR_EMERGENCY_BACKUP_HOURS, 12.5, "h", SensorDeviceClass.DURATION),
        (SENSOR_EMERGENCY_RESERVE_REASON, "Orange wind warning", None, None),
        (SENSOR_EMERGENCY_WEATHER_WARNINGS, 1, "warnings", None),
        (SENSOR_EMERGENCY_INTERRUPTIONS, 1, "interruptions", None),
        (
            SENSOR_EMERGENCY_NEXT_CHANGE,
            NOW + timedelta(hours=6),
            None,
            SensorDeviceClass.TIMESTAMP,
        ),
        (
            SENSOR_EMERGENCY_RESERVE_COST,
            1.23,
            "EUR",
            SensorDeviceClass.MONETARY,
        ),
        (SENSOR_EMERGENCY_SOURCES, 2, "sources", None),
    ],
)
def test_values_units_and_classes(key, value, unit, device_class) -> None:
    sensor = _sensor(key, _decision())
    assert sensor.available
    assert sensor.native_value == value
    assert sensor.native_unit_of_measurement == unit
    assert sensor.device_class == device_class


@pytest.mark.parametrize("key", sorted(BY_KEY))
def test_no_decision_is_unavailable_never_zero(key) -> None:
    sensor = _sensor(key, None)
    assert not sensor.available
    assert sensor.native_value is None
    if key == SENSOR_EMERGENCY_NEXT_CHANGE:
        # Never an empty set: the status says why there is no change.
        assert sensor.extra_state_attributes == {
            "status": "reserve_unavailable",
            "reason": "reserve_disabled",
            "horizon_end": None,
        }
    else:
        assert sensor.extra_state_attributes == {}


def test_attributes() -> None:
    reason = _sensor(SENSOR_EMERGENCY_RESERVE_REASON, _decision())
    assert reason.extra_state_attributes == {
        "level": "storm",
        "reason_code": "storm_warning",
        "window_start": NOW.isoformat(),
        "window_end": (NOW + timedelta(hours=6)).isoformat(),
        "enforcement_status": None,
        "enforcement_block_reason": None,
        "dispatch_mode": None,
        "floor_hold_percent": None,
        "floor_hold_written_at": None,
        "floor_hold_next_renewal": None,
    }
    warn = _sensor(SENSOR_EMERGENCY_WEATHER_WARNINGS, _decision())
    assert warn.extra_state_attributes["warnings"] == [
        {
            "phenomenon": "wind",
            "level": "orange",
            "valid_from": NOW.isoformat(),
            "valid_to": (NOW + timedelta(hours=6)).isoformat(),
        }
    ]
    out = _sensor(SENSOR_EMERGENCY_INTERRUPTIONS, _decision())
    assert out.extra_state_attributes["interruptions"] == [
        {
            "start": NOW.isoformat(),
            "end": (NOW + timedelta(hours=2)).isoformat(),
            "planned": True,
            "source": "dso",
        }
    ]
    nxt = _sensor(SENSOR_EMERGENCY_NEXT_CHANGE, _decision())
    assert nxt.extra_state_attributes == {
        "status": "scheduled",
        "reason": None,
        "horizon_end": None,
        "next_percent": 30.0,
    }
    src = _sensor(SENSOR_EMERGENCY_SOURCES, _decision()).extra_state_attributes
    assert src["sources"]["knmi"]["status"] == "ok"
    assert src["sources"]["knmi"]["detail"] == "fine"
    assert src["sources"]["x"]["status"] == "error"
    assert src["sources"]["x"]["fetched_at"] is None
    assert src["sources"]["x"]["age_s"] is None
    assert src["sources"]["knmi"]["age_s"] >= 0


def test_no_private_fields_in_any_attribute() -> None:
    blob = json.dumps([_sensor(k, _decision()).extra_state_attributes for k in BY_KEY])
    for private in ("Utrecht", "ref-123456", "postcode", "latitude", "api_key"):
        assert private not in blob


def test_translations_cover_the_attribute_sensors() -> None:
    root = Path(sensor_module.__file__).parent / "translations"
    for lang in ("en", "nl"):
        block = json.loads((root / f"{lang}.json").read_text())["entity"]["sensor"]
        for key, description in BY_KEY.items():
            assert block[key]["name"], (lang, key)
            if description.attributes_fn is not None:
                assert block[key]["state_attributes"], (lang, key)


async def _added(options: dict) -> list:
    coordinator = SimpleNamespace(
        emergency_reserve=None,
        last_update_success=True,
        entry=SimpleNamespace(entry_id="e1", title="t", data={}, options=options),
    )
    added: list = []
    entry = SimpleNamespace(runtime_data=coordinator)
    # Setup reads translations through ``hass``; this test has none and does not
    # care about the steering texts.
    real_loader = sensor_module.async_load_steering_texts

    async def _no_texts(_hass) -> None:
        return None

    real_cleanup = sensor_module.remove_sensor_registry_entries
    sensor_module.async_load_steering_texts = _no_texts
    # No hass and no registry here; the orphan cleanup (#2075) is tested elsewhere.
    sensor_module.remove_sensor_registry_entries = lambda *_args: None
    try:
        await sensor_module.async_setup_entry(
            None, entry, lambda entities: added.extend(entities)
        )
    finally:
        sensor_module.async_load_steering_texts = real_loader
        sensor_module.remove_sensor_registry_entries = real_cleanup
    return added


def test_entities_exist_only_when_enabled() -> None:
    off = asyncio.run(_added({}))
    off_explicit = asyncio.run(_added({CONF_EMERGENCY_RESERVE_ENABLED: False}))
    on = asyncio.run(_added({CONF_EMERGENCY_RESERVE_ENABLED: True}))
    # The off base is whatever the setup always registers: it must hold every
    # always-on descriptor tuple and none of the reserve sensors.
    always = (
        SENSORS
        + sensor_module._trend_descriptions({})
        + sensor_module.EXPECTATION_SENSORS
    )
    off_keys = {e.entity_description.key for e in off}
    # The start advice sensor needs a deferrable device (#2060).
    assert {d.key for d in always} - {"ng_start_advice_time"} <= off_keys
    assert not off_keys & set(BY_KEY)
    assert len(off) == len(off_explicit)
    assert len(on) == len(off) + 9
    assert {e.entity_description.key for e in on} - {
        e.entity_description.key for e in off
    } == set(BY_KEY)


def test_coordinator_without_ev_configured_does_not_crash() -> None:
    ev_key = sensor_module.EXPECTATION_EV_SENSOR.key
    bare = SimpleNamespace()  # no ev_configured attribute
    no_ev = sensor_module._expectation_descriptions({}, bare)
    assert ev_key not in {d.key for d in no_ev}
    with_ev = sensor_module._expectation_descriptions(
        {sensor_module.CONF_EV_CHARGER_ENTITY: "switch.charger"}, bare
    )
    assert ev_key not in {d.key for d in with_ev}
    planned = sensor_module._expectation_descriptions(
        {
            sensor_module.CONF_EV_CHARGER_ENTITY: "switch.charger",
            sensor_module.CONF_EV_PLANNING_ENABLED: True,
        },
        bare,
    )
    assert ev_key in {d.key for d in planned}
    assert ev_key not in {d.entity_description.key for d in asyncio.run(_added({}))}


@pytest.mark.parametrize(
    ("kwh", "hours", "expected"),
    [
        (4.5, 4.5, {"available_during_outage": {"kwh": 4.5, "hours": 4.5}}),
        (None, None, {"available_during_outage": None}),
    ],
)
def test_backup_hours_outage_attribute_needs_a_critical_load(
    kwh, hours, expected
) -> None:
    decision = dataclasses.replace(
        _decision(), outage_available_kwh=kwh, outage_hours=hours
    )
    sensor = _sensor(SENSOR_EMERGENCY_BACKUP_HOURS, decision)
    assert sensor.extra_state_attributes == expected


def test_enforcement_status_shows_failure_and_clears_on_success() -> None:
    from custom_components.alpha_ems_manager.ems.emergency_reserve.enforcement_status import (  # noqa: E501
        ReserveEnforcementStatus,
    )

    def attrs(status):
        return _sensor(
            SENSOR_EMERGENCY_RESERVE_REASON, _decision(), status
        ).extra_state_attributes

    failed = attrs(ReserveEnforcementStatus("failed", "command_failed", 3))
    assert failed["enforcement_status"] == "failed"
    assert failed["enforcement_block_reason"] == "command_failed"
    ok = attrs(ReserveEnforcementStatus())
    assert ok["enforcement_status"] == "ok"
    assert ok["enforcement_block_reason"] is None


def test_dispatch_mode_and_floor_hold_renewal_are_read_only_attributes() -> None:
    from custom_components.alpha_ems_manager.const import FLOOR_HOLD_RENEW_MINUTES

    sensor = _sensor(SENSOR_EMERGENCY_RESERVE_REASON, _decision())
    coordinator = sensor.coordinator
    coordinator.dispatch_register_mode = 2.0
    coordinator._floor_hold = (15, NOW)
    attrs = sensor.extra_state_attributes
    assert attrs["dispatch_mode"] == "State of Charge Control (2)"
    assert attrs["floor_hold_percent"] == 15
    assert attrs["floor_hold_written_at"] == NOW.isoformat()
    renewal = NOW + timedelta(minutes=FLOOR_HOLD_RENEW_MINUTES)
    assert attrs["floor_hold_next_renewal"] == renewal.isoformat()
    # An unlabelled register value shows its number; a missing one shows none.
    coordinator.dispatch_register_mode = 9.0
    assert sensor.extra_state_attributes["dispatch_mode"] == "9"
    coordinator.dispatch_register_mode = None
    assert sensor.extra_state_attributes["dispatch_mode"] is None


@pytest.mark.parametrize("level", list(RiskLevel))
def test_reason_sensor_reports_every_level_and_off(level) -> None:
    decision = _decision()
    risk = dataclasses.replace(
        decision.risk, level=level, reason_code=f"code_{level.name}"
    )
    attrs = _sensor(
        SENSOR_EMERGENCY_RESERVE_REASON, dataclasses.replace(decision, risk=risk)
    ).extra_state_attributes
    assert attrs["level"] == level.name.lower()
    assert attrs["reason_code"] == f"code_{level.name}"


HORIZON_END = NOW + timedelta(hours=24)


def _case(kind: str) -> ReserveDecision | None:
    """Reserve off, on and not raised, on and raised."""
    base = _decision()
    if kind == "off":
        return None
    if kind == "not_raised":
        return dataclasses.replace(
            base,
            floor_frac_per_step=(0.2, 0.2),
            current_reserve_frac=0.2,
            next_change_at=None,
            next_change_frac=None,
            horizon_end=HORIZON_END,
        )
    return dataclasses.replace(base, horizon_end=HORIZON_END)


@pytest.mark.parametrize(
    ("kind", "status", "reason", "percent"),
    [
        ("off", "reserve_unavailable", "reserve_disabled", None),
        ("not_raised", "no_change_planned", "level_constant_over_horizon", None),
        ("raised", "scheduled", None, 30.0),
    ],
)
def test_next_change_always_carries_status_reason_and_horizon_end(
    kind, status, reason, percent
):
    attrs = _sensor(SENSOR_EMERGENCY_NEXT_CHANGE, _case(kind)).extra_state_attributes
    assert attrs["status"] == status
    assert attrs["reason"] == reason
    assert attrs.get("next_percent") == percent
    assert attrs["horizon_end"] == (None if kind == "off" else HORIZON_END.isoformat())


def test_constant_floor_has_an_empty_state_and_a_reason():
    sensor = _sensor(SENSOR_EMERGENCY_NEXT_CHANGE, _case("not_raised"))
    assert sensor.native_value is None


def test_all_sources_failing_without_a_change_is_reserve_unavailable():
    decision = dataclasses.replace(
        _case("not_raised"),
        sources=(SourceReport("x", SourceStatus.ERROR, None, timedelta(hours=1)),),
    )
    attrs = _sensor(SENSOR_EMERGENCY_NEXT_CHANGE, decision).extra_state_attributes
    assert attrs["status"] == "reserve_unavailable"
    assert attrs["reason"] == "sources_unavailable"
