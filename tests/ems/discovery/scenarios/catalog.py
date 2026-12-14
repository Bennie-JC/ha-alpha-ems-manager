"""Catalog of named synthetic installation scenarios.

Every function returns a fresh ``Scenario`` (snapshot + expected category
counts, the ground truth for classifier tests). Names are synthetic only.

* ``scenario_grid_only``   - minimal home: a grid meter and nothing else
* ``scenario_full``        - inverter, PV, battery, grid meter, EV + charger,
  heat pump, boiler and UPS
* ``scenario_no_battery``  - PV and grid meter, no battery
* ``scenario_no_pv``       - battery behind an inverter, grid meter, no PV
* ``scenario_ev_only``     - grid meter plus EV and charger
* ``scenario_boiler_only`` - grid meter plus an electric boiler
* ``scenario_heat_pump``   - grid meter plus a heat pump
* ``scenario_ups_only``    - grid meter plus a UPS
* ``scenario_device_batteries`` - a real home battery plus phone, tablet and
  watch battery levels (only the home battery counts)
* ``scenario_car_climate`` - a real air conditioner plus a car climate
* ``scenario_alphaess_standard`` - a generic hybrid-inverter install: inverter,
  PV, battery, grid meter and house load, invented ids only
* ``scenario_alphaess_extended`` - the standard set plus an extra EV charger
  and a boiler (synthetic additions only)
* ``scenario_hybrid_no_device`` - F4: hybrid inverter entities without any
  registry device (SoC, SoH, power); one battery
* ``scenario_device_batteries_only`` - F5: sensor, UPS and phone batteries only
* ``scenario_vehicle_integration`` - F6: a vehicle whose name has no ``ev`` token
* ``scenario_charger_hub`` - F7: a charger whose power sensor sits on a
  hub device linked by via_device
* ``scenario_vehicle_and_charger_apart`` - F8: a vehicle and a charger from
  different integrations, no link between them
* ``scenario_noisy``       - duplicate sensors, unknown units, a unit with a
  differing case (``KW``/``wh``) and a disabled entity
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

from .builders import (
    Builder,
    Scenario,
    add_battery,
    add_climate,
    add_ev,
    add_grid_meter,
    add_inverter,
    add_pv,
    add_ups,
)


def scenario_grid_only() -> Scenario:
    b = Builder()
    add_grid_meter(b)
    return b.build("grid_only")


def scenario_full() -> Scenario:
    b = Builder()
    inv = add_inverter(b, hybrid=True)
    add_pv(b, inv)
    add_battery(b, inv)
    add_grid_meter(b)
    add_ev(b)
    add_climate(b, "heat_pump")
    add_climate(b, "boiler", boiler=True)
    add_ups(b)
    return b.build("full")


def scenario_no_battery() -> Scenario:
    b = Builder()
    inv = add_inverter(b)
    add_pv(b, inv)
    add_grid_meter(b)
    return b.build("no_battery")


def scenario_no_pv() -> Scenario:
    b = Builder()
    inv = add_inverter(b)
    add_battery(b, inv)
    add_grid_meter(b)
    return b.build("no_pv")


def scenario_ev_only() -> Scenario:
    b = Builder()
    add_grid_meter(b)
    add_ev(b)
    return b.build("ev_only")


def scenario_boiler_only() -> Scenario:
    b = Builder()
    add_grid_meter(b)
    add_climate(b, "boiler", boiler=True)
    return b.build("boiler_only")


def scenario_heat_pump() -> Scenario:
    b = Builder()
    add_grid_meter(b)
    add_climate(b)
    return b.build("heat_pump")


def scenario_ups_only() -> Scenario:
    b = Builder()
    add_grid_meter(b)
    add_ups(b)
    return b.build("ups_only")


def scenario_device_batteries() -> Scenario:
    """A home battery next to personal-device battery levels."""
    b = Builder()
    inv = add_inverter(b)
    add_battery(b, inv)
    for key in ("phone", "tablet", "watch"):
        dev = b.device(key, f"Test {key}", model="Model P")
        b.entity(
            f"sensor.test_{key}_battery_level",
            device_id=dev,
            category=None,
            device_class="battery",
            unit="%",
            state_class="measurement",
            state="80",
        )
    return b.build("device_batteries")


def scenario_car_climate() -> Scenario:
    """A genuine air conditioner next to a car climate entity."""
    b = Builder()
    ac = b.device("ac", "Test air conditioner")
    b.entity("climate.test_ac", device_id=ac, category="climate", state="cool")
    b.entity(
        "sensor.test_ac_power",
        device_id=ac,
        category=None,
        device_class="power",
        unit="W",
        state_class="measurement",
    )
    car = b.device("car", "Test car")
    b.entity("climate.test_car_climate", device_id=car, category=None, state="off")
    return b.build("car_climate")


def _add_alphaess_standard(b: Builder) -> None:
    """The generic hybrid-inverter entity set shared by both install fixtures."""
    inv = add_inverter(b, hybrid=True)
    add_pv(b, inv)
    add_battery(b, inv)
    add_grid_meter(b)
    house = b.device("house", "Test house")
    b.entity(
        "sensor.test_house_power",
        device_id=house,
        category=None,
        device_class="power",
        unit="W",
        state_class="measurement",
        translation_key="house_load",
        state="900",
    )
    b.entity(
        "sensor.test_house_energy_today",
        device_id=house,
        category=None,
        device_class="energy",
        unit="kWh",
        state_class="total",
        state="4.2",
    )


def scenario_alphaess_standard() -> Scenario:
    """A standard install: inverter, PV, battery and grid meter."""
    b = Builder()
    _add_alphaess_standard(b)
    return b.build("alphaess_standard")


def scenario_alphaess_extended() -> Scenario:
    """The standard install plus a synthetic EV charger and boiler."""
    b = Builder()
    _add_alphaess_standard(b)
    add_ev(b)
    add_climate(b, "boiler", boiler=True)
    return b.build("alphaess_extended")


def scenario_noisy() -> Scenario:
    """Ambiguous input: duplicates, unknown units, differing unit case."""
    b = Builder()
    inv = add_inverter(b)
    add_pv(b, inv)
    add_grid_meter(b)
    # Duplicate sensors reporting the same quantity (counted once as pv).
    b.entity(
        "sensor.test_pv_power_2",
        device_id=inv,
        category=None,
        device_class="power",
        unit="W",
        state_class="measurement",
        state="3000",
    )
    # Unknown unit and a unit with differing case.
    b.entity(
        "sensor.test_mystery_value",
        device_id=None,
        category=None,
        unit="zorps",
        state="7",
    )
    b.entity(
        "sensor.test_loose_power_kw",
        device_id=None,
        category=None,
        device_class="power",
        unit="KW",
        state="1.5",
    )
    b.entity(
        "sensor.test_loose_energy_wh",
        device_id=None,
        category=None,
        device_class="energy",
        unit="wh",
        state_class="total",
        state="900",
    )
    b.entity(
        "sensor.test_disabled_battery_soc",
        device_id=None,
        category=None,
        device_class="battery",
        unit="%",
        state="unavailable",
        disabled=True,
    )
    return b.build("noisy")


def scenario_hybrid_no_device() -> Scenario:
    """F4: a hybrid inverter that registers no device at all."""
    b = Builder()
    for eid, dc, unit, state in (
        ("sensor.hyb_battery_soc", "battery", "%", "55"),
        ("sensor.hyb_battery_soh", "battery", "%", "97"),
        ("sensor.hyb_battery_power", "power", "W", "-500"),
        ("sensor.hyb_pv_power", "power", "W", "1200"),
    ):
        b.entity(
            eid,
            device_id=None,
            category="battery" if eid.endswith("_soc") else None,
            device_class=dc,
            unit=unit,
            state_class="measurement",
            state=state,
        )
    b.entities[:] = [replace(e, config_entry_id="entry_hyb") for e in b.entities]
    return b.build("hybrid_no_device")


def scenario_device_batteries_only() -> Scenario:
    """F5: only device batteries: a door sensor, a UPS and a phone."""
    b = Builder()
    add_grid_meter(b)
    add_ups(b)
    for key, model in (("door_sensor", "Model S"), ("phone", "Model P")):
        dev = b.device(key, f"Test {key}", model=model)
        b.entity(
            f"sensor.test_{key}_battery",
            device_id=dev,
            category=None,
            device_class="battery",
            unit="%",
            state_class="measurement",
            state="80",
        )
    return b.build("device_batteries_only")


def scenario_vehicle_integration() -> Scenario:
    """F6: a vehicle integration whose names carry no ``ev`` token."""
    b = Builder()
    inv = add_inverter(b)
    add_battery(b, inv)
    dev = b.device("roadster", "Test roadster", model="Model R")
    for suffix, dc, unit, state in (
        ("battery_level", "battery", "%", "62"),
        ("range", "distance", "km", "310"),
        ("mileage", "distance", "km", "12000"),
        ("charging_power", "power", "kW", "0"),
    ):
        b.entity(
            f"sensor.test_roadster_{suffix}",
            device_id=dev,
            category=None,
            device_class=dc,
            unit=unit,
            state_class="measurement",
            state=state,
        )
    return b.build("vehicle_integration")


def scenario_charger_hub() -> Scenario:
    """F7: charger controls on one device, its power sensor on a hub device."""
    b = Builder()
    hub = b.device("hub", "Test hub", model="Model H")
    b.entity(
        "sensor.test_hub_wallbox_power",
        device_id=hub,
        category="charger",
        device_class="power",
        unit="W",
        state_class="measurement",
    )
    b.entity("sensor.test_hub_uptime", device_id=hub, category=None, state="5")
    wb = b.device("wallbox", "Test wallbox", via=hub)
    b.entity("switch.test_wallbox_enable", device_id=wb, category=None, state="on")
    b.entity(
        "number.test_wallbox_current",
        device_id=wb,
        category=None,
        unit="A",
        entity_category="config",
        state="10",
    )
    return b.build("charger_hub")


def scenario_vehicle_and_charger_apart() -> Scenario:
    """F8: vehicle and charger come from different integrations."""
    b = Builder()
    car = b.device("roadster", "Test roadster", model="Model R", domain="car_cloud")
    b.entity(
        "sensor.test_roadster_battery_level", device_id=car, category="ev",
        device_class="battery", unit="%", state_class="measurement", state="55",
    )  # fmt: skip
    b.entity(
        "binary_sensor.test_roadster_plugged", device_id=car, category=None,
        device_class="plug", state="off",
    )  # fmt: skip
    b.entity(
        "sensor.test_roadster_range", device_id=car, category=None,
        device_class="distance", unit="km", state="240",
    )  # fmt: skip
    wb = b.device("wallbox", "Test wallbox", model="Model W", domain="wallbox_cloud")
    b.entity(
        "sensor.test_wallbox_power", device_id=wb, category="charger",
        device_class="power", unit="W", state_class="measurement",
    )  # fmt: skip
    b.entity("switch.test_wallbox_enable", device_id=wb, category=None, state="on")
    return b.build("vehicle_and_charger_apart")


ALL_SCENARIOS: dict[str, Callable[[], Scenario]] = {
    f.__name__.removeprefix("scenario_"): f
    for f in (
        scenario_grid_only,
        scenario_full,
        scenario_no_battery,
        scenario_no_pv,
        scenario_ev_only,
        scenario_boiler_only,
        scenario_heat_pump,
        scenario_ups_only,
        scenario_device_batteries,
        scenario_car_climate,
        scenario_alphaess_standard,
        scenario_alphaess_extended,
        scenario_hybrid_no_device,
        scenario_device_batteries_only,
        scenario_vehicle_integration,
        scenario_charger_hub,
        scenario_vehicle_and_charger_apart,
        scenario_noisy,
    )
}
