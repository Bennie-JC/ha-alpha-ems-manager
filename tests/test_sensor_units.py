"""Sweep: every sensor description carries a unit that HA allows for its class."""

from __future__ import annotations

from pathlib import Path

from homeassistant.components.sensor import DEVICE_CLASS_UNITS
from homeassistant.const import CURRENCY_EURO

from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager.sensor import AlphaEmsSensorDescription

_BARE_CURRENCIES = {"EUR", "USD", "GBP", "€", "$", "£"}


def _all_descriptions() -> list[AlphaEmsSensorDescription]:
    found: list[AlphaEmsSensorDescription] = []
    for value in vars(sensor_module).values():
        if isinstance(value, AlphaEmsSensorDescription):
            found.append(value)
        elif isinstance(value, tuple) and value:
            found.extend(v for v in value if isinstance(v, AlphaEmsSensorDescription))
    return found


def test_the_sweep_sees_the_descriptions() -> None:
    keys = {d.key for d in _all_descriptions()}
    assert len(keys) > 50
    assert "expected_energy_cost" in keys or any("energy_cost" in k for k in keys)


def test_every_device_class_has_an_allowed_unit() -> None:
    bad = []
    for d in _all_descriptions():
        if d.device_class is None:
            continue
        allowed = DEVICE_CLASS_UNITS.get(d.device_class)
        unit = d.native_unit_of_measurement
        if allowed is not None and unit is not None and unit not in allowed:
            bad.append((d.key, d.device_class, unit))
    assert bad == []


def test_no_description_uses_a_bare_currency_string() -> None:
    for d in _all_descriptions():
        unit = d.native_unit_of_measurement
        if unit in _BARE_CURRENCIES:
            assert unit == CURRENCY_EURO, d.key
    source = Path(sensor_module.__file__).read_text(encoding="utf-8")
    assert '"EUR"' not in source


def test_price_sensors_have_no_device_class() -> None:
    """MONETARY rejects a per-kWh unit, so the price sensors carry no class."""
    by_key = {d.key: d for d in _all_descriptions()}
    for key in ("import_price", "export_price"):
        assert by_key[key].device_class is None
    assert by_key["battery_planned_power"].device_class is None
