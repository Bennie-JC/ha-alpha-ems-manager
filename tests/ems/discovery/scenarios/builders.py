"""Small helpers that compose a synthetic ``RegistrySnapshot``.

All names are synthetic (``sensor.test_*``, ``Vendor A``, ``Model X``).
Output order follows insertion order, so builds are deterministic.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from custom_components.alpha_ems_manager.ems.discovery import (
    ConfigEntrySnap,
    DeviceSnap,
    EntitySnap,
    RegistrySnapshot,
    StateSnap,
)


@dataclass(frozen=True)
class Scenario:
    """A snapshot plus the ground-truth category counts."""

    name: str
    snapshot: RegistrySnapshot
    expected_counts: dict[str, int]


@dataclass
class Builder:
    entries: list[ConfigEntrySnap] = field(default_factory=list)
    devices: list[DeviceSnap] = field(default_factory=list)
    entities: list[EntitySnap] = field(default_factory=list)
    states: list[StateSnap] = field(default_factory=list)
    counts: Counter = field(default_factory=Counter)

    def device(
        self,
        key: str,
        name: str,
        *,
        manufacturer: str = "Vendor A",
        model: str = "Model X",
        via: str | None = None,
        domain: str = "test_integration",
    ) -> str:
        entry_id = f"entry_{key}"
        self.entries.append(ConfigEntrySnap(entry_id, domain, name))
        device_id = f"dev_{key}"
        self.devices.append(
            DeviceSnap(
                device_id,
                name,
                manufacturer=manufacturer,
                model=model,
                config_entry_ids=(entry_id,),
                via_device_id=via,
            )
        )
        return device_id

    def entity(
        self,
        entity_id: str,
        *,
        device_id: str | None,
        category: str | None,
        device_class: str | None = None,
        unit: str | None = None,
        state_class: str | None = None,
        entity_category: str | None = None,
        translation_key: str | None = None,
        state: str = "0",
        disabled: bool = False,
    ) -> None:
        self.entities.append(
            EntitySnap(
                entity_id,
                platform="test_integration",
                device_id=device_id,
                device_class=device_class,
                unit=unit,
                original_name=entity_id.split(".", 1)[1].replace("_", " "),
                state_class=state_class,
                entity_category=entity_category,
                translation_key=translation_key,
                disabled=disabled,
                domain=entity_id.split(".", 1)[0],
            )
        )
        attrs = {}
        if unit is not None:
            attrs["unit_of_measurement"] = unit
        if device_class is not None:
            attrs["device_class"] = device_class
        self.states.append(StateSnap(entity_id, state, tuple(sorted(attrs.items()))))
        if category is not None:
            self.counts[category] += 1

    def build(self, name: str) -> Scenario:
        snap = RegistrySnapshot(
            tuple(self.entries),
            tuple(self.devices),
            tuple(self.entities),
            tuple(self.states),
        )
        return Scenario(name, snap, dict(self.counts))


def add_inverter(b: Builder, key: str = "inverter", *, hybrid: bool = False) -> str:
    dev = b.device(key, f"Test {key}")
    b.entity(
        f"sensor.test_{key}_power",
        device_id=dev,
        category="inverter",
        device_class="power",
        unit="W",
        state_class="measurement",
        translation_key="ac_power",
        state="1200",
    )
    b.entity(
        f"sensor.test_{key}_temperature",
        device_id=dev,
        category=None,
        device_class="temperature",
        unit="°C",
        state_class="measurement",
        entity_category="diagnostic",
        state="35",
    )
    return dev


def add_pv(b: Builder, inverter_dev: str, key: str = "pv") -> None:
    b.entity(
        f"sensor.test_{key}_power",
        device_id=inverter_dev,
        category="pv",
        device_class="power",
        unit="W",
        state_class="measurement",
        translation_key="pv_power",
        state="3000",
    )


def add_battery(b: Builder, inverter_dev: str, key: str = "battery") -> str:
    dev = b.device(key, f"Test {key}", via=inverter_dev)
    b.entity(
        f"sensor.test_{key}_soc",
        device_id=dev,
        category="battery",
        device_class="battery",
        unit="%",
        state_class="measurement",
        translation_key="state_of_charge",
        state="55",
    )
    b.entity(
        f"sensor.test_{key}_power",
        device_id=dev,
        category=None,
        device_class="power",
        unit="W",
        state_class="measurement",
        state="-500",
    )
    return dev


def add_grid_meter(b: Builder, key: str = "grid_meter") -> str:
    dev = b.device(key, f"Test {key}")
    b.entity(
        f"sensor.test_{key}_power",
        device_id=dev,
        category="grid_meter",
        device_class="power",
        unit="W",
        state_class="measurement",
        translation_key="grid_power",
        state="300",
    )
    b.entity(
        f"sensor.test_{key}_energy_import",
        device_id=dev,
        category=None,
        device_class="energy",
        unit="kWh",
        state_class="total_increasing",
        state="1234.5",
    )
    return dev


def add_ev(b: Builder, key: str = "ev") -> str:
    dev = b.device(key, f"Test {key}")
    b.entity(
        f"sensor.test_{key}_soc",
        device_id=dev,
        category="ev",
        device_class="battery",
        unit="%",
        state_class="measurement",
        translation_key="ev_state_of_charge",
        state="40",
    )
    charger = b.device(f"{key}_charger", f"Test {key} charger", model="Model Y")
    b.entity(
        f"sensor.test_{key}_charger_power",
        device_id=charger,
        category="charger",
        device_class="power",
        unit="W",
        state_class="measurement",
        translation_key="charger_power",
    )
    return dev


def add_climate(b: Builder, key: str = "heat_pump", *, boiler: bool = False) -> str:
    dev = b.device(key, f"Test {key}")
    b.entity(
        f"climate.test_{key}",
        device_id=dev,
        category="boiler" if boiler else "climate",
        translation_key="boiler" if boiler else "heat_pump",
        state="heat",
    )
    b.entity(
        f"sensor.test_{key}_power",
        device_id=dev,
        category=None,
        device_class="power",
        unit="W",
        state_class="measurement",
    )
    return dev


def add_ups(b: Builder, key: str = "ups") -> str:
    dev = b.device(key, f"Test {key}", model="Model U")
    b.entity(
        f"sensor.test_{key}_battery_charge",
        device_id=dev,
        category="ups",
        device_class="battery",
        unit="%",
        state_class="measurement",
        translation_key="ups_battery_charge",
        state="100",
    )
    return dev


def _synthetic_market_price_ev_snapshot() -> RegistrySnapshot:
    """Invented ids only: price entity, EV, charger, boiler and airco."""
    b = Builder()
    price_dev = b.device("market", "Test market", domain="generic_prices")
    b.entity(
        "sensor.test_market_price",
        device_id=price_dev,
        category=None,
        unit="EUR/kWh",
        state="0.21",
    )
    b.states[-1] = StateSnap(
        "sensor.test_market_price",
        "0.21",
        (
            ("unit_of_measurement", "EUR/kWh"),
            ("prices", [{"start": "2026-01-01T00:00:00", "value": 0.2}]),
        ),
    )
    ev = b.device("car", "Test car", model="Model E")
    b.entity(
        "sensor.test_car_soc",
        device_id=ev,
        category=None,
        device_class="battery",
        unit="%",
        state_class="measurement",
        translation_key="ev_state_of_charge",
        state="40",
    )
    b.entity(
        "binary_sensor.test_car_plug",
        device_id=ev,
        category=None,
        device_class="plug",
        state="on",
    )
    charger = b.device("wallbox", "Test wallbox", model="Model Y")
    b.entity(
        "sensor.test_wallbox_power",
        device_id=charger,
        category=None,
        device_class="power",
        unit="W",
        state_class="measurement",
        translation_key="charger_power",
    )
    boiler = b.device("boiler", "Test boiler", model="Model B")
    b.entity(
        "water_heater.test_boiler",
        device_id=boiler,
        category=None,
        translation_key="boiler",
        state="eco",
    )
    b.entity(
        "sensor.test_boiler_power",
        device_id=boiler,
        category=None,
        device_class="power",
        unit="W",
        state_class="measurement",
    )
    airco = b.device("airco", "Test airco", model="Model A")
    b.entity(
        "climate.test_airco",
        device_id=airco,
        category=None,
        translation_key="airco",
        state="cool",
    )
    b.states[-1] = StateSnap(
        "climate.test_airco", "cool", (("hvac_modes", ["off", "cool", "heat"]),)
    )
    b.entity(
        "sensor.test_airco_power",
        device_id=airco,
        category=None,
        device_class="power",
        unit="W",
        state_class="measurement",
    )
    return b.build("synthetic_market_price_ev").snapshot


SYNTHETIC_MARKET_PRICE_EV_SNAPSHOT = _synthetic_market_price_ev_snapshot()
