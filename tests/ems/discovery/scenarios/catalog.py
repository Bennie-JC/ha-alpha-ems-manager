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
* ``scenario_noisy``       - duplicate sensors, unknown units, a unit with a
  differing case (``KW``/``wh``) and a disabled entity
"""

from __future__ import annotations

from collections.abc import Callable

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
        scenario_noisy,
    )
}
