"""The nine optional emergency reserve sensors."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.const import CURRENCY_EURO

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
        has_backup=True,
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


def _sensor(key: str, decision) -> AlphaEmsSensor:
    coordinator = SimpleNamespace(
        emergency_reserve=decision,
        last_update_success=True,
        entry=SimpleNamespace(entry_id="e1", title="t", data={}, options={}),
    )
    return AlphaEmsSensor(coordinator, BY_KEY[key])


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
            CURRENCY_EURO,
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
    assert sensor.extra_state_attributes == {}


def test_attributes() -> None:
    reason = _sensor(SENSOR_EMERGENCY_RESERVE_REASON, _decision())
    assert reason.extra_state_attributes == {
        "level": "storm",
        "reason_code": "storm_warning",
        "window_start": NOW.isoformat(),
        "window_end": (NOW + timedelta(hours=6)).isoformat(),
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
    assert nxt.extra_state_attributes == {"next_percent": 30.0}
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
            if description.translation_key:
                assert block[key]["state_attributes"], (lang, key)


async def _added(options: dict) -> list:
    coordinator = SimpleNamespace(
        emergency_reserve=None,
        ev_configured=False,
        last_update_success=True,
        entry=SimpleNamespace(entry_id="e1", title="t", data={}, options=options),
    )
    added: list = []
    entry = SimpleNamespace(runtime_data=coordinator)
    await sensor_module.async_setup_entry(
        None, entry, lambda entities: added.extend(entities)
    )
    return added


def test_entities_exist_only_when_enabled() -> None:
    off = asyncio.run(_added({}))
    off_explicit = asyncio.run(_added({CONF_EMERGENCY_RESERVE_ENABLED: False}))
    on = asyncio.run(_added({CONF_EMERGENCY_RESERVE_ENABLED: True}))
    # The setup always adds the forecast error trend sensors and the always-on
    # expectation sensors next to SENSORS (no expectation option is set here).
    base = (
        len(SENSORS)
        + len(sensor_module.FORECAST_ERROR_TREND_SENSORS)
        + len(sensor_module.EXPECTATION_SENSORS)
        + len(sensor_module.EXPECTATION_TOTAL_SENSORS)
    )
    assert len(off) == base == len(off_explicit)
    assert len(on) == base + 9
    assert {e.entity_description.key for e in on} - {
        e.entity_description.key for e in off
    } == set(BY_KEY)
