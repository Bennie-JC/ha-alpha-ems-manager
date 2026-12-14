"""Appliance function classifier: weights, thresholds, conflicts, determinism."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.ems.discovery import (
    AreaSnap,
    Confidence,
    DeviceSnap,
    EntitySnap,
    RegistrySnapshot,
    StateSnap,
)
from custom_components.alpha_ems_manager.ems.discovery.classify import appliance as ap
from custom_components.alpha_ems_manager.ems.discovery.classify.appliance import (
    FUNCTIONS,
    classify_appliance,
)
from custom_components.alpha_ems_manager.ems.discovery.classify.power_profile import (
    PowerFeatures,
    PowerProfileSignal,
    Shape,
)

_FEATURES = PowerFeatures(100.0, 1.0, 0.3, 3, 3600.0, 0.2, 0.5)


def _profile(shape: Shape, score: float = 0.9) -> PowerProfileSignal:
    return PowerProfileSignal({shape: score}, shape, _FEATURES)


def _snap(
    *,
    name="",
    model=None,
    manufacturer=None,
    domain="switch",
    platform="test",
    area=None,
    modes=None,
    ent_name=None,
    extra=(),
):
    entity = EntitySnap(
        f"{domain}.test_dev",
        platform=platform,
        device_id="d1",
        domain=domain,
        original_name=ent_name,
        area_id="a1" if area else None,
    )
    states = ()
    if modes is not None:
        states = (StateSnap(entity.entity_id, "off", (("hvac_modes", modes),)),)
    snap = RegistrySnapshot(
        devices=(DeviceSnap("d1", name=name, model=model, manufacturer=manufacturer),),
        entities=(entity, *extra),
        states=states,
        areas=(AreaSnap("a1", area),) if area else (),
    )
    return snap, [entity.entity_id, *(e.entity_id for e in extra)]


def _run(profile=None, **kw):
    snap, ids = _snap(**kw)
    return classify_appliance(snap, ids, profile)


def test_documented_constants():
    assert ap.MAX_SCORE == (
        ap.W_STRUCTURAL + ap.W_NAME + ap.W_MODEL + ap.W_POWER + ap.W_AREA
    )
    assert 0 < ap.MARGIN < ap.LIKELY_MIN < 1
    assert ap.FUNCTIONS[-1] == "other" and len(ap.FUNCTIONS) == 8


CLEAR = [
    ("boiler", {"domain": "water_heater", "name": "Boiler"}),
    ("ev_charger", {"platform": "easee", "name": "Laadpaal garage"}),
    (
        "air_conditioner",
        {"domain": "climate", "modes": ["off", "cool"], "name": "Airco woonkamer"},
    ),
    (
        "heat_pump",
        {"domain": "climate", "modes": ["off", "heat"], "name": "Heat pump"},
    ),
    (
        "washing_machine",
        {"name": "Wasmachine", "model": "WM washing machine", "area": None},
    ),
    ("dryer", {"name": "Droger", "model": "Tumble Dryer 9"}),
    ("dishwasher", {"name": "Vaatwasser", "model": "Dish Washer 3"}),
]


@pytest.mark.parametrize(("expected", "kw"), CLEAR)
def test_clear_cases(expected, kw):
    r = _run(**kw)
    assert r.value == expected
    assert r.confidence is Confidence.LIKELY
    assert not r.needs_confirmation


def test_other_when_nothing_matches():
    r = _run(name="Lamp", ent_name="Power")
    assert r.value == "other"
    assert r.confidence is Confidence.UNCERTAIN
    assert r.needs_confirmation


def test_only_a_power_sensor_is_other():
    extra = EntitySnap(
        "sensor.test_power",
        device_id="d1",
        domain="sensor",
        device_class="power",
        unit="W",
    )
    snap, ids = _snap(name="Device 7", extra=(extra,))
    r = classify_appliance(snap, ids)
    assert r.value == "other" and r.confidence is Confidence.UNCERTAIN


def test_english_and_dutch_name_sets_agree():
    pairs = [
        ("Washing machine", "Wasmachine"),
        ("Dishwasher", "Vaatwasser"),
        ("Dryer", "Droger"),
        ("Water heater", "Warmwaterboiler"),
        ("Heat pump", "Warmtepomp"),
        ("Air conditioner", "Airco"),
        ("EV charger", "Laadpaal"),
    ]
    for en, nl in pairs:
        a = _run(name=en, model=en)
        b = _run(name=nl, model=nl)
        assert a.value == b.value != "other", (en, nl)


def test_name_alone_is_uncertain():
    r = _run(name="Droger")
    assert r.value == "dryer"
    assert r.confidence is Confidence.UNCERTAIN


def test_area_only_confirms():
    only_area = _run(name="Thing", area="Droger kamer")
    assert only_area.value == "other"
    plain = _run(name="Droger")
    confirmed = _run(name="Droger", area="Droger ruimte")
    assert plain.confidence is Confidence.UNCERTAIN
    assert confirmed.confidence is Confidence.LIKELY


def test_near_equal_candidates_are_uncertain():
    r = _run(name="Wasdroger", model="Dishwasher X")
    assert r.confidence is Confidence.UNCERTAIN
    assert r.needs_confirmation


def test_cyclic_profile_alone_cannot_pick_one_appliance():
    r = _run(_profile(Shape.CYCLIC_PROGRAMME), name="Device 7")
    assert r.confidence is Confidence.UNCERTAIN


def test_profile_breaks_a_name_tie_upwards():
    base = _run(name="Wasmachine")
    with_profile = _run(
        _profile(Shape.CYCLIC_PROGRAMME), name="Wasmachine", model="Washing Machine"
    )
    assert base.confidence is Confidence.UNCERTAIN
    assert with_profile.value == "washing_machine"
    assert with_profile.confidence is Confidence.LIKELY


def test_name_versus_structure_conflict_lowers_confidence():
    agree = _run(domain="water_heater", name="Boiler")
    conflict = _run(domain="water_heater", name="Droger")
    assert agree.confidence is Confidence.LIKELY
    assert conflict.value == "boiler"  # the strong structural signal wins
    assert conflict.confidence is Confidence.UNCERTAIN


def test_misleading_name_on_ev_platform():
    r = _run(platform="wallbox", name="Vaatwasser")
    assert r.value == "ev_charger"
    assert r.confidence is Confidence.UNCERTAIN


def test_reversible_climate_is_not_decided_by_modes():
    r = _run(domain="climate", modes=["off", "heat", "cool"])
    assert r.confidence is Confidence.UNCERTAIN
    named = _run(domain="climate", modes=["off", "heat", "cool"], name="Warmtepomp")
    assert named.value == "heat_pump"
    assert named.confidence is Confidence.LIKELY


def test_deterministic_and_order_independent():
    snap, ids = _snap(name="Wasdroger", model="Dishwasher X")
    first = classify_appliance(snap, ids)
    assert classify_appliance(snap, list(reversed(ids))) == first
    assert classify_appliance(snap, ids) == first
    assert first.value in FUNCTIONS


def test_unknown_entities_give_other():
    r = classify_appliance(RegistrySnapshot(), ["switch.missing"])
    assert r.value == "other" and r.confidence is Confidence.UNCERTAIN
