"""Climate, heat pump, boiler and temperature classifier."""

from __future__ import annotations

from dataclasses import replace

from custom_components.alpha_ems_manager.ems.discovery import Confidence
from custom_components.alpha_ems_manager.ems.discovery.classify import (
    run_classifiers,
)
from custom_components.alpha_ems_manager.ems.discovery.classify.thermal import (
    classify_thermal,
)
from custom_components.alpha_ems_manager.ems.discovery.snapshot import StateSnap
from tests.ems.discovery.scenarios import ALL_SCENARIOS
from tests.ems.discovery.scenarios.builders import Builder


def _climate(b: Builder, key: str, modes, *, power: bool = True, name: str = "") -> str:
    dev = b.device(key, name or f"Test {key} unit")
    b.entity(f"climate.test_{key}", device_id=dev, category=None, state="off")
    b.states[-1] = StateSnap(
        f"climate.test_{key}", "off", (("hvac_modes", list(modes)),)
    )
    if power:
        b.entity(
            f"sensor.test_{key}_power", device_id=dev, category=None,
            device_class="power", unit="W", state="0",
        )  # fmt: skip
    return dev


def _temp(b: Builder, eid: str, *, dev=None, unit="°C", **kw) -> None:
    b.entity(
        eid, device_id=dev, category=None, device_class="temperature",
        unit=unit, state=kw.pop("state", "20"), **kw,
    )  # fmt: skip


def test_scenarios_with_thermal_give_expected_items():
    out = classify_thermal(ALL_SCENARIOS["heat_pump"]().snapshot)
    assert [c.kind.value for c in out["climate"]] == ["heat_pump"]
    assert out["climate"][0].kind.confidence is Confidence.LIKELY
    assert out["boilers"] == ()
    out = classify_thermal(ALL_SCENARIOS["boiler_only"]().snapshot)
    assert len(out["boilers"]) == 1 and out["climate"] == ()
    out = classify_thermal(ALL_SCENARIOS["full"]().snapshot)
    assert len(out["climate"]) == 1 and len(out["boilers"]) == 1


def test_scenarios_without_thermal_give_none():
    # Includes the inverter's diagnostic temperature sensor.
    for name, make in ALL_SCENARIOS.items():
        if name in (
            "full",
            "heat_pump",
            "boiler_only",
            "car_climate",
            "alphaess_extended",
        ):
            continue
        out = classify_thermal(make().snapshot)
        assert out == {"climate": (), "boilers": (), "temperatures": ()}, name


def test_runner_fills_profile():
    profile = run_classifiers(ALL_SCENARIOS["full"]().snapshot)
    assert len(profile.climate) == 1 and len(profile.boilers) == 1


def test_diagnostic_and_config_temperature_excluded():
    b = Builder()
    _temp(b, "sensor.t_diag", entity_category="diagnostic")
    _temp(b, "sensor.t_cfg", entity_category="config")
    _temp(b, "sensor.t_ok")
    out = classify_thermal(b.build("x").snapshot)
    assert [t.ref for t in out["temperatures"]] == ["sensor.t_ok"]


def test_fahrenheit_flagged_celsius_not():
    b = Builder()
    _temp(b, "sensor.t_f", unit="°F")
    _temp(b, "sensor.t_c")
    _temp(b, "sensor.t_k", unit="K")
    temps = {t.ref: t for t in classify_thermal(b.build("x").snapshot)["temperatures"]}
    assert temps["sensor.t_f"].needs_normalisation is True
    assert temps["sensor.t_f"].unit.value == "°F"
    assert temps["sensor.t_c"].needs_normalisation is False
    assert "sensor.t_k" not in temps


def test_modes_and_power_agree_is_likely():
    b = Builder()
    _climate(b, "a", ["off", "cool", "dry"])
    _climate(b, "h", ["off", "heat"])
    kinds = {c.ref: c.kind for c in classify_thermal(b.build("x").snapshot)["climate"]}
    assert kinds["dev_a"].value == "air_conditioner"
    assert kinds["dev_a"].confidence is Confidence.LIKELY
    assert kinds["dev_h"].value == "heat_pump"
    assert kinds["dev_h"].confidence is Confidence.LIKELY


def test_ambiguous_or_no_power_is_uncertain():
    b = Builder()
    _climate(b, "both", ["off", "heat", "cool"])
    _climate(b, "nopower", ["off", "cool"], power=False)
    _climate(b, "hp", ["off", "heat", "cool"], name="Test heat pump")
    kinds = {c.ref: c.kind for c in classify_thermal(b.build("x").snapshot)["climate"]}
    assert kinds["dev_both"].confidence is Confidence.UNCERTAIN
    assert kinds["dev_nopower"].confidence is Confidence.UNCERTAIN
    assert kinds["dev_nopower"].value == "air_conditioner"
    # A heat-pump token with reversible modes does not conflict.
    assert kinds["dev_hp"].value == "heat_pump"
    assert kinds["dev_hp"].confidence is Confidence.LIKELY


def test_token_and_modes_conflict_is_uncertain():
    b = Builder()
    _climate(b, "c", ["off", "cool"], name="Test heat pump")
    (c,) = classify_thermal(b.build("x").snapshot)["climate"]
    assert c.kind.value == "heat_pump"
    assert c.kind.confidence is Confidence.UNCERTAIN


def test_water_heater_and_boiler_switch():
    b = Builder()
    dev = b.device("wh", "Test tank")
    b.entity("water_heater.test_tank", device_id=dev, category=None, state="eco")
    b.entity(
        "sensor.test_tank_power", device_id=dev, category=None,
        device_class="power", unit="kW", state="0",
    )  # fmt: skip
    b.entity(
        "sensor.test_tank_capacity", device_id=dev, category=None,
        unit="L", state="200",
    )  # fmt: skip
    d2 = b.device("sw", "Test boiler relay")
    b.entity("switch.test_boiler_relay", device_id=d2, category=None, state="off")
    d3 = b.device("lamp", "Test lamp")
    b.entity("switch.test_lamp", device_id=d3, category=None, state="off")
    boilers = {x.ref: x for x in classify_thermal(b.build("x").snapshot)["boilers"]}
    assert set(boilers) == {"dev_wh", "dev_sw"}
    assert boilers["dev_wh"].capacity_l.value == 200.0
    assert boilers["dev_wh"].power_entity.value == "sensor.test_tank_power"
    assert boilers["dev_sw"].entity.value == "switch.test_boiler_relay"


def test_roles_indoor_outdoor_weather_and_unknown():
    b = Builder()
    dev = _climate(b, "ac", ["off", "cool"])
    _temp(b, "sensor.t_current", dev=dev, state="21.5")
    b.states[0] = StateSnap(
        "climate.test_ac", "off",
        (("current_temperature", 21.5), ("hvac_modes", ["off", "cool"])),
    )  # fmt: skip
    _temp(b, "sensor.t_outdoor_probe")
    _temp(b, "sensor.t_loose")
    b.entities.append(
        replace(b.entities[-1], entity_id="sensor.t_wx", platform="weather")
    )
    b.states.append(StateSnap("sensor.t_wx", "5"))
    b.entities[-2] = replace(b.entities[-2], translation_key="outside_temperature")
    roles = {
        t.ref: t.role for t in classify_thermal(b.build("x").snapshot)["temperatures"]
    }
    assert roles["sensor.t_current"].value == "indoor"
    assert roles["sensor.t_outdoor_probe"].value == "outdoor"
    assert roles["sensor.t_loose"].value == "outdoor"  # via translation key
    assert roles["sensor.t_wx"].value == "outdoor"
    assert roles["sensor.t_wx"].confidence is Confidence.LIKELY


def test_unlabelled_temperature_is_other_uncertain():
    b = Builder()
    _temp(b, "sensor.t_mystery")
    (t,) = classify_thermal(b.build("x").snapshot)["temperatures"]
    assert t.role.value == "other" and t.role.confidence is Confidence.UNCERTAIN


def test_disabled_entities_ignored():
    b = Builder()
    _temp(b, "sensor.t_off", disabled=True)
    assert classify_thermal(b.build("x").snapshot)["temperatures"] == ()


def test_car_climate_is_not_an_air_conditioner_but_real_one_is():
    snap = ALL_SCENARIOS["car_climate"]().snapshot
    items = classify_thermal(snap)["climate"]
    assert [c.climate_entity.value for c in items] == ["climate.test_ac"]
    assert items[0].kind.value == "air_conditioner"


def test_climate_without_any_vehicle_name_token_is_excluded_by_evidence():
    # Neither the climate entity, its device nor its siblings say "car".
    b = Builder()
    dev = b.device("roadster", "Test roadster")
    b.entity("climate.test_cabin", device_id=dev, category=None, state="off")
    b.entity(
        "sensor.test_roadster_range", device_id=dev, category=None,
        device_class="distance", unit="km", state="200",
    )  # fmt: skip
    assert classify_thermal(b.build("x").snapshot)["climate"] == ()


def test_climate_on_other_device_of_a_vehicle_config_entry_is_excluded():
    b = Builder()
    car = b.device("roadster", "Test roadster")
    b.entity(
        "sensor.test_roadster_mileage", device_id=car, category=None,
        device_class="distance", unit="km", state="9000",
    )  # fmt: skip
    cabin = b.device("cabin", "Test cabin")
    b.entity("climate.test_cabin", device_id=cabin, category=None, state="off")
    snap = b.build("x").snapshot
    car_entry = next(d for d in snap.devices if d.name == "Test roadster")
    snap = replace(
        snap,
        devices=tuple(
            replace(d, config_entry_ids=car_entry.config_entry_ids)
            for d in snap.devices
        ),
    )
    assert classify_thermal(snap)["climate"] == ()


def test_climate_with_thermostat_battery_is_still_an_air_conditioner():
    b = Builder()
    dev = b.device("ac", "Test unit")
    b.entity("climate.test_unit", device_id=dev, category=None, state="cool")
    b.entity(
        "sensor.test_unit_battery", device_id=dev, category=None,
        device_class="battery", unit="%", state="90",
    )  # fmt: skip
    (c,) = classify_thermal(b.build("x").snapshot)["climate"]
    assert c.climate_entity.value == "climate.test_unit"


def test_synthetic_market_price_snapshot_baseline():
    from tests.ems.discovery.scenarios.builders import (
        SYNTHETIC_MARKET_PRICE_EV_SNAPSHOT,
    )

    profile = run_classifiers(SYNTHETIC_MARKET_PRICE_EV_SNAPSHOT)
    (boiler,) = profile.boilers
    (airco,) = profile.climate
    assert boiler.entity.value == "water_heater.test_boiler"
    assert boiler.power_entity.value == "sensor.test_boiler_power"
    assert airco.climate_entity.value == "climate.test_airco"
    assert airco.power_entity.value == "sensor.test_airco_power"
    assert boiler.entity.confidence is Confidence.LIKELY
    assert airco.climate_entity.confidence is Confidence.LIKELY
