"""Money units follow the HA currency; rounded sensors set a display precision."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.const import UnitOfPower

from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager.const import (
    BATTERY_KW_PRECISION,
    BATTERY_KWH_PRECISION,
    BATTERY_SOC_PRECISION,
    ECONOMIC_EUR_PRECISION,
    PRICE_SENSOR_PRECISION,
)


def _all_descriptions() -> dict[str, sensor_module.AlphaEmsSensorDescription]:
    found = {}
    for value in vars(sensor_module).values():
        if isinstance(value, tuple):
            for d in value:
                if isinstance(d, sensor_module.AlphaEmsSensorDescription):
                    found[d.key] = d
    return found


def _sensor(key: str, currency: str) -> sensor_module.AlphaEmsSensor:
    entity = sensor_module.AlphaEmsSensor(MagicMock(), _all_descriptions()[key])
    entity.hass = SimpleNamespace(config=SimpleNamespace(currency=currency))
    return entity


MONEY = [
    d.key
    for d in _all_descriptions().values()
    if d.device_class == SensorDeviceClass.MONETARY
]


def test_every_description_has_a_translation_key() -> None:
    for description in _all_descriptions().values():
        assert description.translation_key, description.key


def test_money_sensors_are_found() -> None:
    assert len(MONEY) >= 6


@pytest.mark.parametrize("key", MONEY)
@pytest.mark.parametrize("currency", ["EUR", "GBP", "SEK"])
def test_money_sensors_use_the_ha_currency(key: str, currency: str) -> None:
    assert _sensor(key, currency).native_unit_of_measurement == currency


def test_price_sensors_use_the_ha_currency_per_kwh() -> None:
    assert _sensor("import_price", "GBP").native_unit_of_measurement == "GBP/kWh"


def test_outage_savings_is_a_power_in_watts() -> None:
    description = _all_descriptions()["outage_savings"]
    assert description.native_unit_of_measurement == UnitOfPower.WATT
    assert description.device_class == SensorDeviceClass.POWER


@pytest.mark.parametrize(
    ("key", "digits"),
    [
        ("battery_planned_power", BATTERY_KW_PRECISION),
        ("house_load_power", 3),
        ("battery_usable_energy", BATTERY_KWH_PRECISION),
        ("battery_soc", BATTERY_SOC_PRECISION),
        ("economic_value", ECONOMIC_EUR_PRECISION),
        # Display precision is separate from the state rounding (6 digits).
        ("import_price", 3),
        ("export_price", 3),
        ("expected_pv", 2),
        ("emergency_reserve_percent", 0),
        ("ng_net_return_today", 2),
        ("ng_net_return_week", 2),
        ("ng_net_return_month", 2),
        ("ng_net_return_year", 2),
        ("net_return_after_wear", 2),
    ],
)
def test_display_precision_matches_the_rounding(key: str, digits: int) -> None:
    assert _all_descriptions()[key].suggested_display_precision == digits


def test_suggested_object_id_is_the_english_name() -> None:
    assert _sensor("battery_soc", "EUR").suggested_object_id == "Battery SoC"


def test_price_state_is_still_rounded_to_six_digits() -> None:
    assert PRICE_SENSOR_PRECISION == 6
    assert sensor_module._round_price(0.1455149) == 0.145515
    assert sensor_module._round_price(0.1455149) != round(0.1455149, 3)


def test_display_precision_has_one_price_key_each() -> None:
    src = Path(sensor_module.__file__).read_text()
    assert src.count('    "import_price": ') == 1
    assert src.count('    "export_price": ') == 1
