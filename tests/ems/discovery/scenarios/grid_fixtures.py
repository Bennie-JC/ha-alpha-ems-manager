"""Synthetic grid-meter fixtures F1-F3 (invented vendors and ids only).

* F1 ``localized``  - meter with Dutch and German names, no English tokens
* F2 ``split_kw``   - separate import and export power sensors in kW
* F3 ``inverter``   - a meter reported inside an inverter device
"""

from __future__ import annotations

from dataclasses import replace

from .builders import Builder, Scenario


def _power(b: Builder, eid: str, dev: str | None, unit: str = "W", **kw) -> None:
    b.entity(
        eid,
        device_id=dev,
        category=None,
        device_class="power",
        unit=unit,
        state_class="measurement",
        **kw,
    )


def _counter(b: Builder, eid: str, dev: str | None) -> None:
    b.entity(
        eid,
        device_id=dev,
        category=None,
        device_class="energy",
        unit="kWh",
        state_class="total_increasing",
    )


def fixture_localized() -> Scenario:
    """F1: Dutch device, German phase and counter names."""
    b = Builder()
    dev = b.device("slimme", "Slimme meter Acme")
    _power(b, "sensor.stroomnet_vermogen", dev)
    _power(b, "sensor.stroomnet_vermogen_fase_1", dev)
    _power(b, "sensor.stroomnet_vermogen_fase_2", dev)
    _counter(b, "sensor.stroomnet_afgenomen", dev)
    _counter(b, "sensor.stroomnet_teruglevering", dev)
    return b.build("localized")


def fixture_split_kw() -> Scenario:
    """F2: one meter, import and export power as two positive kW sensors."""
    b = Builder()
    dev = b.device("zaehler", "Stromzähler Beta")
    _power(b, "sensor.netzbezug_leistung", dev, "kW")
    _power(b, "sensor.netzeinspeisung_leistung", dev, "kW")
    _counter(b, "sensor.netzbezug_energie", dev)
    _counter(b, "sensor.netzeinspeisung_energie", dev)
    return b.build("split_kw")


def fixture_inverter_grid() -> Scenario:
    """F3: the meter values live inside a hybrid inverter device."""
    b = Builder()
    dev = b.device("hyb", "Solar hybrid inverter Gamma")
    _power(b, "sensor.gamma_smart_meter_power", dev)
    _power(b, "sensor.gamma_pv1_power", dev)
    return b.build("inverter")


def fixture_deviceless_split() -> Scenario:
    """Device-less sensors of one config entry, found via a pseudo-device."""
    b = Builder()
    for eid, unit in (
        ("sensor.delta_grid_import_power", "W"),
        ("sensor.delta_grid_export_power", "W"),
    ):
        _power(b, eid, None, unit)
    b.entities = [replace(e, config_entry_id="entry_delta") for e in b.entities]
    return b.build("deviceless_split")
