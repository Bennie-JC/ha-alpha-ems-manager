"""EV and charger classifier."""

from __future__ import annotations

from dataclasses import replace

from custom_components.alpha_ems_manager.ems.discovery import Confidence
from custom_components.alpha_ems_manager.ems.discovery.classify import (
    run_classifiers,
)
from custom_components.alpha_ems_manager.ems.discovery.classify.ev_charger import (
    classify_ev_charger,
)
from tests.ems.discovery.scenarios import ALL_SCENARIOS
from tests.ems.discovery.scenarios.builders import Builder, add_ev


def _charger(b: Builder, key: str = "wb", *, current: bool = True, **caps) -> str:
    dev = b.device(key, f"Test {key} charger")
    b.entity(
        f"sensor.{key}_power", device_id=dev, category=None,
        device_class="power", unit="W", state="0",
    )  # fmt: skip
    b.entity(f"switch.{key}_enable", device_id=dev, category=None, state="on")
    if current:
        b.entity(
            f"number.{key}_current", device_id=dev, category=None,
            unit="A", entity_category="config", state="10",
        )  # fmt: skip
        i = len(b.entities) - 1
        b.entities[i] = replace(b.entities[i], capabilities=tuple(sorted(caps.items())))
    return dev


def test_scenarios_with_ev_give_vehicle_and_charger():
    for name in ("full", "ev_only"):
        out = classify_ev_charger(ALL_SCENARIOS[name]().snapshot)
        assert len(out["evs"]) == 1
        assert len(out["chargers"]) == 1
        assert out["evs"][0].soc_entity.value == "sensor.test_ev_soc"
        assert out["chargers"][0].power_entity.value == "sensor.test_ev_charger_power"


def test_scenarios_without_ev_give_none():
    for name, make in ALL_SCENARIOS.items():
        if name in (
            "full",
            "ev_only",
            "alphaess_extended",
            "vehicle_integration",
            "charger_hub",
            "vehicle_and_charger_apart",
        ):
            continue
        out = classify_ev_charger(make().snapshot)
        assert out == {"evs": (), "chargers": ()}, name


def test_runner_fills_profile():
    profile = run_classifiers(ALL_SCENARIOS["ev_only"]().snapshot)
    assert len(profile.evs) == 1 and len(profile.chargers) == 1


def test_charger_without_current_control_is_not_steerable():
    b = Builder()
    _charger(b, current=False)
    (c,) = classify_ev_charger(b.build("x").snapshot)["chargers"]
    assert c.steerable.value is False
    assert c.current_entity is None and c.current_max_a is None
    assert c.switch_entity.value == "switch.wb_enable"


def test_charger_with_current_control_and_bounds():
    b = Builder()
    _charger(b, min=6, max=16)
    (c,) = classify_ev_charger(b.build("x").snapshot)["chargers"]
    assert c.steerable.value is True
    assert c.current_entity.value == "number.wb_current"
    assert (c.current_min_a.value, c.current_max_a.value) == (6.0, 16.0)


def test_current_control_without_max_has_no_bounds():
    b = Builder()
    _charger(b)
    (c,) = classify_ev_charger(b.build("x").snapshot)["chargers"]
    assert c.steerable.value is True
    assert c.current_min_a is None and c.current_max_a is None


def test_unlinked_vehicle_is_uncertain():
    out = classify_ev_charger(ALL_SCENARIOS["ev_only"]().snapshot)
    assert out["evs"][0].soc_entity.confidence is Confidence.UNCERTAIN
    assert out["evs"][0].charger_ref is None
    assert out["evs"][0].capacity_kwh is None


def test_plug_state_or_link_makes_vehicle_likely():
    b = Builder()
    dev = add_ev(b)
    b.entity(
        "binary_sensor.test_ev_plug", device_id=dev, category=None,
        device_class="plug", state="on",
    )  # fmt: skip
    (ev,) = classify_ev_charger(b.build("x").snapshot)["evs"]
    assert ev.soc_entity.confidence is Confidence.LIKELY
    assert ev.plug_entity.value == "binary_sensor.test_ev_plug"

    b = Builder()
    add_ev(b)
    snap = b.build("x").snapshot
    ev_dev = next(d for d in snap.devices if d.name == "Test ev")
    snap = replace(
        snap,
        devices=tuple(
            replace(d, via_device_id=ev_dev.device_id)
            if d.name.endswith("charger")
            else d
            for d in snap.devices
        ),
    )
    (ev,) = classify_ev_charger(snap)["evs"]
    assert ev.soc_entity.confidence is Confidence.LIKELY
    assert ev.charger_ref is not None


def test_capacity_from_sensor_is_likely():
    b = Builder()
    dev = add_ev(b)
    b.entity(
        "sensor.test_ev_battery_capacity", device_id=dev, category=None,
        device_class="energy_storage", unit="kWh", state="60",
    )  # fmt: skip
    (ev,) = classify_ev_charger(b.build("x").snapshot)["evs"]
    assert ev.capacity_kwh.value == 60.0
    assert ev.capacity_kwh.confidence is Confidence.LIKELY


def test_ebike_battery_is_not_a_vehicle():
    b = Builder()
    dev = b.device("bike", "Test ebike")
    b.entity(
        "sensor.bike_soc", device_id=dev, category=None,
        device_class="battery", unit="%", state="80",
    )  # fmt: skip
    assert classify_ev_charger(b.build("x").snapshot)["evs"] == ()


def test_house_battery_without_vehicle_tokens_is_not_a_vehicle():
    b = Builder()
    dev = b.device("house", "Test house battery")
    b.entity(
        "sensor.house_soc", device_id=dev, category=None,
        device_class="battery", unit="%", state="80",
    )  # fmt: skip
    assert classify_ev_charger(b.build("x").snapshot)["evs"] == ()


def _dutch_charger(name: str):
    b = Builder()
    dev = b.device("lp", name)
    b.entity(
        "sensor.lp_power",
        device_id=dev,
        category=None,
        device_class="power",
        unit="W",
        state_class="measurement",
    )
    return run_classifiers(b.build("dutch").snapshot)


def test_dutch_charger_names_classify_as_charger():
    for name in ("Thuis laadpaal", "Laadstation oprit", "Laadpunt garage"):
        profile = _dutch_charger(name)
        assert len(profile.chargers) == 1, name
        assert profile.chargers[0].power_entity.value == "sensor.lp_power"


def test_unrelated_dutch_name_is_not_a_charger():
    assert _dutch_charger("Woonkamer lamp").chargers == ()


def test_synthetic_market_price_snapshot_baseline():
    from custom_components.alpha_ems_manager.ems.discovery import Confidence
    from custom_components.alpha_ems_manager.ems.discovery.classify import (
        run_classifiers,
    )
    from tests.ems.discovery.scenarios.builders import (
        SYNTHETIC_MARKET_PRICE_EV_SNAPSHOT,
    )

    profile = run_classifiers(SYNTHETIC_MARKET_PRICE_EV_SNAPSHOT)
    (ev,) = profile.evs
    (charger,) = profile.chargers
    assert ev.soc_entity.value == "sensor.test_car_soc"
    assert ev.plug_entity.value == "binary_sensor.test_car_plug"
    assert charger.power_entity.value == "sensor.test_wallbox_power"
    assert ev.soc_entity.confidence is Confidence.LIKELY
    assert charger.power_entity.confidence is Confidence.LIKELY


def test_vehicle_without_ev_token_is_a_vehicle():
    out = classify_ev_charger(ALL_SCENARIOS["vehicle_integration"]().snapshot)
    (ev,) = out["evs"]
    assert ev.soc_entity.value == "sensor.test_roadster_battery_level"
    # Its own charging power is the vehicle's, not a charger.
    assert out["chargers"] == ()


def test_charger_power_comes_from_the_hub_device():
    (c,) = classify_ev_charger(ALL_SCENARIOS["charger_hub"]().snapshot)["chargers"]
    assert c.power_entity.value == "sensor.test_hub_wallbox_power"
    assert c.switch_entity.value == "switch.test_wallbox_enable"
    assert c.current_entity.value == "number.test_wallbox_current"


def test_hub_power_ambiguity_stays_unresolved():
    snap = ALL_SCENARIOS["charger_hub"]().snapshot
    hub = next(d for d in snap.devices if d.name == "Test hub")
    extra = replace(
        next(e for e in snap.entities if e.entity_id.endswith("hub_wallbox_power")),
        entity_id="sensor.test_hub_wallbox_other_power",
    )
    snap = replace(snap, entities=(*snap.entities, extra))
    assert hub
    (c,) = classify_ev_charger(snap)["chargers"]
    assert c.power_entity is None
    assert c.switch_entity.value == "switch.test_wallbox_enable"


def test_vehicle_and_charger_from_different_integrations():
    out = classify_ev_charger(ALL_SCENARIOS["vehicle_and_charger_apart"]().snapshot)
    (ev,) = out["evs"]
    (c,) = out["chargers"]
    assert ev.soc_entity.value == "sensor.test_roadster_battery_level"
    assert ev.plug_entity.value == "binary_sensor.test_roadster_plugged"
    assert ev.soc_entity.confidence is Confidence.LIKELY
    assert c.power_entity.value == "sensor.test_wallbox_power"
    assert ev.charger_ref is None  # no relation, no shared config entry


def test_vehicle_links_to_charger_by_shared_config_entry():
    snap = ALL_SCENARIOS["vehicle_and_charger_apart"]().snapshot
    car = next(d for d in snap.devices if d.name == "Test roadster")
    snap = replace(
        snap,
        devices=tuple(
            replace(d, config_entry_ids=car.config_entry_ids) for d in snap.devices
        ),
    )
    (ev,) = classify_ev_charger(snap)["evs"]
    assert ev.charger_ref == "dev_wallbox"


def test_two_linked_chargers_leave_the_vehicle_link_empty():
    snap = ALL_SCENARIOS["vehicle_and_charger_apart"]().snapshot
    car = next(d for d in snap.devices if d.name == "Test roadster")
    b = Builder()
    wb2 = b.device("wallbox2", "Test wallbox two")
    b.entity("switch.test_wallbox2_enable", device_id=wb2, category=None, state="on")
    wb2_dev = replace(b.devices[0], config_entry_ids=car.config_entry_ids)
    snap = replace(
        snap,
        devices=(
            *(replace(d, config_entry_ids=car.config_entry_ids) for d in snap.devices),
            wb2_dev,
        ),
        entities=(*snap.entities, *b.entities),
    )
    (ev,) = classify_ev_charger(snap)["evs"]
    assert ev.charger_ref is None


def test_home_battery_is_not_a_vehicle():
    out = classify_ev_charger(ALL_SCENARIOS["alphaess_standard"]().snapshot)
    assert out == {"evs": (), "chargers": ()}
