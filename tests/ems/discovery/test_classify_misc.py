"""UPS, network equipment and price-source classifier."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.discovery import Confidence
from custom_components.alpha_ems_manager.ems.discovery import profile as profile_mod
from custom_components.alpha_ems_manager.ems.discovery.classify import (
    HistoryAvailability,
    misc,
    run_classifiers,
)
from custom_components.alpha_ems_manager.ems.discovery.classify.misc import (
    classify_misc,
)
from custom_components.alpha_ems_manager.ems.discovery.snapshot import StateSnap
from tests.ems.discovery.scenarios import ALL_SCENARIOS
from tests.ems.discovery.scenarios.builders import Builder
from tests.ems.discovery.scenarios.denylist import find_denied


def _ups(b: Builder, key: str = "ups") -> str:
    dev = b.device(key, f"Test {key}", model="Model U")
    b.entity(
        f"sensor.{key}_charge", device_id=dev, category=None,
        device_class="battery", unit="%", state="100",
    )  # fmt: skip
    b.entity(
        f"sensor.{key}_runtime", device_id=dev, category=None,
        unit="min", translation_key="battery_runtime", state="12",
    )  # fmt: skip
    b.entity(
        f"sensor.{key}_load", device_id=dev, category=None,
        unit="%", translation_key="load", state="30",
    )  # fmt: skip
    b.entity(
        f"sensor.{key}_status", device_id=dev, category=None,
        device_class="enum", translation_key="ups_status", state="online",
    )  # fmt: skip
    return dev


def _set_attrs(b: Builder, entity_id: str, **attrs) -> None:
    for i, s in enumerate(b.states):
        if s.entity_id == entity_id:
            merged = dict(s.attributes) | attrs
            b.states[i] = StateSnap(entity_id, s.state, tuple(sorted(merged.items())))


def _price(b: Builder, name: str, *, unit="EUR/kWh", dev_class=None, **attrs) -> None:
    eid = f"sensor.{name}"
    b.entity(eid, device_id=None, category=None, unit=unit, device_class=dev_class)
    _set_attrs(b, eid, **attrs)


def test_ups_scenario_lists_the_ups():
    out = classify_misc(ALL_SCENARIOS["ups_only"]().snapshot)
    assert len(out["ups"]) == 1
    assert out["ups"][0].battery_entity.value == "sensor.test_ups_battery_charge"


def test_ups_lists_runtime_in_seconds():
    b = Builder()
    _ups(b)
    (ups,) = classify_misc(b.build("x").snapshot)["ups"]
    assert ups.runtime_entity.value == "sensor.ups_runtime"
    assert ups.runtime_s.value == 720.0
    assert ups.load_entity.value == "sensor.ups_load"
    assert ups.status_entity.value == "sensor.ups_status"
    assert ups.battery_entity.confidence is Confidence.LIKELY


def test_scenarios_without_ups_list_none():
    for name, make in ALL_SCENARIOS.items():
        if name in ("ups_only", "full", "device_batteries_only"):
            continue
        out = classify_misc(make().snapshot)
        assert out["ups"] == (), name


def test_battery_without_ups_markers_is_not_a_ups():
    b = Builder()
    dev = b.device("phone", "Test phone")
    b.entity(
        "sensor.phone_battery", device_id=dev, category=None,
        device_class="battery", unit="%",
    )  # fmt: skip
    assert classify_misc(b.build("x").snapshot)["ups"] == ()


def test_ups_with_only_a_name_is_uncertain_and_hint_lifts_to_likely_only():
    b = Builder()
    dev = b.device("ups", "Test ups")
    b.entity(
        "sensor.ups_charge", device_id=dev, category=None,
        device_class="battery", unit="%",
    )  # fmt: skip
    snap = b.build("x").snapshot
    (ups,) = classify_misc(snap)["ups"]
    assert ups.battery_entity.confidence is Confidence.UNCERTAIN
    hinted = replace(
        snap, entities=tuple(replace(e, platform="nut") for e in snap.entities)
    )
    (ups,) = classify_misc(hinted)["ups"]
    assert ups.battery_entity.confidence is Confidence.LIKELY


def test_poe_switch_lists_power_sensors_and_ports():
    b = Builder()
    dev = b.device("sw", "Test PoE switch")
    for n in (1, 2):
        b.entity(
            f"sensor.sw_port_{n}_power", device_id=dev, category=None,
            device_class="power", unit="W", state="3",
        )  # fmt: skip
    (net,) = classify_misc(b.build("x").snapshot)["network"]
    assert net.role.value == "poe_switch"
    assert net.power_entities.value == (
        "sensor.sw_port_1_power",
        "sensor.sw_port_2_power",
    )
    assert net.port_count == 2


def test_plain_device_is_not_network_equipment():
    for name, make in ALL_SCENARIOS.items():
        assert classify_misc(make().snapshot)["network"] == (), name
    b = Builder()
    dev = b.device("lamp", "Test switch lamp")
    b.entity("switch.lamp", device_id=dev, category=None)
    assert classify_misc(b.build("x").snapshot)["network"] == ()


def test_price_with_future_attributes_ranks_above_plain():
    b = Builder()
    _price(b, "aaa_plain")
    _price(b, "zzz_forecast", raw_today=[0.1, 0.2], raw_tomorrow=[0.3])
    prices = classify_misc(b.build("x").snapshot)["price_sources"]
    assert [p.ref for p in prices] == ["sensor.zzz_forecast", "sensor.aaa_plain"]
    assert prices[0].has_future_prices and not prices[1].has_future_prices
    assert prices[0].kind.value == "dynamic_tariff"
    assert prices[0].kind.confidence is Confidence.LIKELY
    assert prices[1].kind.confidence is Confidence.UNCERTAIN


def test_empty_future_arrays_do_not_count():
    b = Builder()
    _price(b, "p", today=[])
    (p,) = classify_misc(b.build("x").snapshot)["price_sources"]
    assert not p.has_future_prices


def test_running_cost_aggregate_and_spread_sensors_are_not_tariffs():
    b = Builder()
    _price(b, "tariff_now", raw_today=[0.1, 0.2])
    _price(b, "cost", unit="EUR", dev_class="monetary")
    _price(b, "daily_cost", unit="EUR/kWh")
    _price(b, "price_min")
    _price(b, "price_max")
    _price(b, "price_spread")
    _price(b, "price_average")
    b.entity(
        "sensor.energy_bill", device_id=None, category=None, unit="EUR/kWh",
        state_class="total_increasing",
    )  # fmt: skip
    prices = classify_misc(b.build("x").snapshot)["price_sources"]
    assert [p.ref for p in prices] == ["sensor.tariff_now"]


def test_import_and_export_tariffs_are_distinct():
    b = Builder()
    _price(b, "import_price", raw_today=[0.1])
    _price(b, "export_price", raw_today=[0.05])
    _price(b, "plain_price")
    by_ref = {p.ref: p for p in classify_misc(b.build("x").snapshot)["price_sources"]}
    assert by_ref["sensor.import_price"].direction.value == "import"
    assert by_ref["sensor.export_price"].direction.value == "export"
    assert by_ref["sensor.plain_price"].direction is None


def test_tariff_enum_is_a_source_only_with_tariff_options():
    b = Builder()
    for name, opts in (("tariff", ["peak", "off_peak"]), ("tariff_mode", ["a", "b"])):
        b.entity(f"sensor.{name}", device_id=None, category=None, device_class="enum")
        _set_attrs(b, f"sensor.{name}", options=opts)
    prices = classify_misc(b.build("x").snapshot)["price_sources"]
    assert [p.ref for p in prices] == ["sensor.tariff"]
    assert prices[0].kind.value == "tariff_period"


def test_own_price_sensor_is_never_a_source():
    from custom_components.alpha_ems_manager.ems.discovery.own import OwnContext

    b = Builder()
    _price(b, "market_price")
    _price(b, "alpha_ems_manager_price")
    own = OwnContext("test_integration", frozenset(), "")
    assert classify_misc(b.build("x").snapshot, None, own)["price_sources"] == ()


def test_non_price_sensors_are_ignored():
    b = Builder()
    _price(b, "temp", unit="°C")
    assert classify_misc(b.build("x").snapshot)["price_sources"] == ()


def test_history_days_attached_per_candidate_when_given():
    b = Builder()
    _price(b, "a")
    _price(b, "b")
    snap = b.build("x").snapshot
    prices = classify_misc(snap, HistoryAvailability({"sensor.a": 45}))["price_sources"]
    by_ref = {p.ref: p for p in prices}
    assert by_ref["sensor.a"].history_days.value == 45
    assert by_ref["sensor.b"].history_days is None
    assert all(p.history_days is None for p in classify_misc(snap)["price_sources"])


def test_run_classifiers_passes_history_through():
    b = Builder()
    _price(b, "a")
    snap = b.build("x").snapshot
    prof = run_classifiers(snap, HistoryAvailability({"sensor.a": 7}))
    assert prof.price_sources[0].history_days.value == 7
    assert run_classifiers(snap).price_sources[0].history_days is None


def test_history_availability_is_frozen_and_hashable():
    h = HistoryAvailability({"a": 1})
    with pytest.raises(AttributeError):
        h.x = 1  # type: ignore[attr-defined]
    assert h.get("a") == 1 and h.get("b") is None
    assert hash(h) == hash(HistoryAvailability({"a": 1}))
    assert list(h) == ["a"] and len(h) == 1


def test_platform_hint_never_yields_certain_and_leaves_safety_fields_alone():
    b = Builder()
    _ups(b)
    _price(b, "p", raw_today=[0.1])
    dev = b.device("sw", "Test PoE switch")
    b.entity(
        "sensor.sw_port_power",
        device_id=dev,
        category=None,
        device_class="power",
        unit="W",
    )
    snap = b.build("x").snapshot
    hinted = replace(
        snap,
        entities=tuple(
            replace(e, platform=p)
            for e, p in zip(
                snap.entities, ["nut", "snmp", "nordpool"] * 20, strict=False
            )
        ),
    )
    prof = run_classifiers(hinted, HistoryAvailability({"sensor.p": 3}))
    found = [
        v
        for section in (prof.ups, prof.network, prof.price_sources)
        for item in section
        for v in vars(item).values()
        if hasattr(v, "confidence")
    ]
    assert found
    assert all(v.confidence is not Confidence.CERTAIN for v in found)
    assert all(not v.safety_critical for v in found)
    assert prof.confirmations_needed() == ()
    for section in ("ups", "network", "price_sources"):
        assert not any(
            k.startswith(section + ".") for k in profile_mod.SAFETY_CRITICAL_FIELDS
        )


def test_hint_lifts_uncertain_but_not_beyond_likely():
    assert misc._hint(Confidence.UNCERTAIN, True) is Confidence.LIKELY
    assert misc._hint(Confidence.LIKELY, True) is Confidence.LIKELY
    assert misc._hint(Confidence.UNCERTAIN, False) is Confidence.UNCERTAIN


def test_classifier_source_is_brand_free():
    text = Path(misc.__file__).read_text(encoding="utf-8")
    assert find_denied(text) == []


def test_unreadable_runtime_state_keeps_entity_but_no_seconds():
    for bad in ("unavailable", "unknown", "", "-5"):
        b = Builder()
        _ups(b)
        b.states = [
            StateSnap(s.entity_id, bad, s.attributes)
            if s.entity_id == "sensor.ups_runtime"
            else s
            for s in b.states
        ]
        (ups,) = classify_misc(b.build("x").snapshot)["ups"]
        assert ups.runtime_entity.value == "sensor.ups_runtime", bad
        assert ups.runtime_s is None, bad


def test_zero_recorded_days_is_kept_and_empty_snapshot_is_empty():
    b = Builder()
    _price(b, "a")
    prices = classify_misc(b.build("x").snapshot, HistoryAvailability({"sensor.a": 0}))
    assert prices["price_sources"][0].history_days.value == 0
    empty = classify_misc(Builder().build("x").snapshot, HistoryAvailability())
    assert empty == {"ups": (), "network": (), "price_sources": ()}


def test_synthetic_market_price_snapshot_baseline():
    from tests.ems.discovery.scenarios.builders import (
        SYNTHETIC_MARKET_PRICE_EV_SNAPSHOT,
    )

    sources = run_classifiers(SYNTHETIC_MARKET_PRICE_EV_SNAPSHOT).price_sources
    assert [s.ref for s in sources] == ["sensor.test_market_price"]
    assert sources[0].has_future_prices
    assert sources[0].kind.value == "dynamic_tariff"
    assert sources[0].kind.confidence is Confidence.LIKELY
