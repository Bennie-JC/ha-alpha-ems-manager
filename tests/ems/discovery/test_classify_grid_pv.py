"""Grid, house load, PV and PV forecast classifiers."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.discovery import (
    Confidence,
    InstallationProfile,
    RegistrySnapshot,
    SignDetection,
    SignResult,
    StateSnap,
    apply_sign_detection,
)
from custom_components.alpha_ems_manager.ems.discovery.classify import (
    grid_pv as module,
)
from custom_components.alpha_ems_manager.ems.discovery.classify import (
    run_classifiers,
)
from tests.ems.discovery.scenarios import ALL_SCENARIOS, find_denied
from tests.ems.discovery.scenarios.builders import Builder, add_grid_meter


def _profile(name: str) -> InstallationProfile:
    return run_classifiers(ALL_SCENARIOS[name]().snapshot)


def _with_load(name: str) -> RegistrySnapshot:
    sc = ALL_SCENARIOS[name]()
    b = Builder()
    b.entity(
        "sensor.test_house_power",
        device_id=None,
        category=None,
        device_class="power",
        unit="W",
        state_class="measurement",
        translation_key="house_load",
    )
    snap = sc.snapshot
    return RegistrySnapshot(
        snap.config_entries,
        snap.devices,
        snap.entities + tuple(b.entities),
        snap.states + tuple(b.states),
    )


@pytest.mark.parametrize("name", sorted(ALL_SCENARIOS))
def test_grid_and_pv_match_ground_truth(name):
    sc = ALL_SCENARIOS[name]()
    profile = run_classifiers(sc.snapshot)
    assert (profile.grid_meter is not None) == (
        sc.expected_counts.get("grid_meter", 0) > 0
    )
    # Device-less PV sensors take part now, so this scenario yields one PV.
    has_pv = sc.expected_counts.get("pv", 0) or name == "hybrid_no_device"
    assert len(profile.pv) == (1 if has_pv else 0)
    # The install fixtures carry a house-load sensor; no other scenario does.
    assert (profile.house_load is not None) == name.startswith("alphaess_")
    assert profile.pv_forecast == ()


def test_grid_found_with_source_and_confidence():
    grid = _profile("full").grid_meter
    assert grid is not None
    field = grid.power_entity
    assert field.value == "sensor.test_grid_meter_power"
    assert field.confidence is Confidence.LIKELY
    assert field.source.kind and field.source.ref == "dev_grid_meter"


def test_connection_limit_never_inferred():
    grid = _profile("full").grid_meter
    assert grid.connection_limit_kw is None


def test_single_signed_power_sensor_sign_is_uncertain():
    sign = _profile("grid_only").grid_meter.sign_convention
    assert sign.confidence is Confidence.UNCERTAIN
    assert sign.needs_confirmation
    assert sign.safety_critical
    assert "grid_meter.sign_convention" in _profile("grid_only").confirmations_needed()


def test_sign_detection_can_overwrite():
    profile = _profile("grid_only")
    result = SignDetection(
        grid=SignResult("export_positive", Confidence.CERTAIN, 0.9, 30)
    )
    out = apply_sign_detection(profile, result)
    assert out.grid_meter.sign_convention.value == "export_positive"
    assert not out.grid_meter.sign_convention.needs_confirmation


def test_pv_is_not_the_inverter_or_battery_sensor():
    profile = _profile("no_pv")
    assert profile.pv == ()
    assert profile.house_load is None


def test_paired_counters_without_grid_name_give_likely():
    b = Builder()
    dev = b.device("meter", "Test meter")
    b.entity(
        "sensor.a",
        device_id=dev,
        category=None,
        device_class="power",
        unit="kW",
        state_class="measurement",
    )
    for key in ("energy_import", "energy_export"):
        b.entity(
            f"sensor.{key}",
            device_id=dev,
            category=None,
            device_class="energy",
            unit="kWh",
            state_class="total_increasing",
        )
    # original_name of the power sensor carries no grid token
    grid = run_classifiers(b.build("x").snapshot).grid_meter
    assert grid.power_entity.value == "sensor.a"
    assert grid.power_entity.confidence is Confidence.LIKELY


def test_house_load_found_and_has_source():
    profile = run_classifiers(_with_load("full"))
    load = profile.house_load.power_entity
    assert load.value == "sensor.test_house_power"
    assert load.confidence is Confidence.LIKELY
    assert load.source.kind


def test_house_load_absent_without_hint():
    # Appliance power sensors (heat pump, charger, battery) are not house load.
    assert _profile("full").house_load is None


def test_house_load_ambiguous_is_uncertain():
    snap = _with_load("no_battery")
    b = Builder()
    b.entity(
        "sensor.test_home_consumption",
        device_id=None,
        category=None,
        device_class="power",
        unit="W",
        state_class="measurement",
    )
    snap = replace(
        snap,
        entities=snap.entities + tuple(b.entities),
        states=snap.states + tuple(b.states),
    )
    load = run_classifiers(snap).house_load.power_entity
    assert load.confidence is Confidence.UNCERTAIN
    assert load.needs_confirmation


def test_net_metering_sensor_is_not_house_load():
    b = Builder()
    b.entity(
        "sensor.net_power",
        device_id=None,
        category=None,
        device_class="power",
        unit="W",
        state_class="measurement",
        translation_key="net_house_load",
    )
    assert run_classifiers(b.build("x").snapshot).house_load is None


def test_pv_found_with_source_and_confidence():
    (pv,) = _profile("full").pv
    assert pv.power_entity.value == "sensor.test_pv_power"
    assert pv.power_entity.confidence is Confidence.LIKELY
    assert pv.power_entity.source.ref == pv.ref
    assert pv.peak_kwp is None


def test_noisy_duplicates_stay_one_pv_and_flag_ambiguity():
    (pv,) = _profile("noisy").pv
    assert pv.power_entity.confidence is Confidence.LIKELY


def test_pv_forecast_by_attributes_and_translation_key():
    snap = ALL_SCENARIOS["no_battery"]().snapshot
    b = Builder()
    dev = b.device("fc", "Test forecast")
    b.entity(
        "sensor.test_fc_today",
        device_id=dev,
        category=None,
        device_class="energy",
        unit="kWh",
        translation_key="energy_forecast_today",
    )
    b.entity(
        "sensor.test_plain_energy",
        device_id=dev,
        category=None,
        device_class="energy",
        unit="kWh",
        state_class="total_increasing",
    )
    b.entity(
        "sensor.test_shaped",
        device_id=None,
        category=None,
        device_class="energy",
        unit="Wh",
    )
    states = tuple(
        replace(s, attributes=(("wh_period", {"x": 1}),))
        if s.entity_id == "sensor.test_shaped"
        else s
        for s in b.states
    )
    full = RegistrySnapshot(
        snap.config_entries + tuple(b.entries),
        snap.devices + tuple(b.devices),
        snap.entities + tuple(b.entities),
        snap.states + states,
    )
    forecasts = run_classifiers(full).pv_forecast
    refs = sorted(f.ref for f in forecasts)
    assert refs == ["dev_fc", "sensor.test_shaped"]
    for f in forecasts:
        assert f.provider.source.kind
        assert f.provider.confidence is Confidence.LIKELY
    # Forecast sensors are never counted as PV production.
    assert len(run_classifiers(full).pv) == 1


def _rename(snap: RegistrySnapshot) -> tuple[RegistrySnapshot, dict[str, str]]:
    mapping = {e.entity_id: f"sensor.renamed_{i}" for i, e in enumerate(snap.entities)}
    ents = tuple(replace(e, entity_id=mapping[e.entity_id]) for e in snap.entities)
    sts = tuple(replace(s, entity_id=mapping[s.entity_id]) for s in snap.states)
    return replace(snap, entities=ents, states=sts), mapping


def _entity_ids(profile: InstallationProfile) -> list[str]:
    out = []
    if profile.grid_meter:
        out.append(profile.grid_meter.power_entity.value)
    if profile.house_load:
        out.append(profile.house_load.power_entity.value)
    out += [p.power_entity.value for p in profile.pv]
    return out


@pytest.mark.parametrize("name", ["full", "no_battery", "noisy"])
def test_renamed_entity_ids_give_the_same_result(name):
    snap = _with_load(name)
    renamed, mapping = _rename(snap)
    before = run_classifiers(snap)
    after = run_classifiers(renamed)
    assert [mapping[i] for i in _entity_ids(before)] == _entity_ids(after)
    assert before.grid_meter.sign_convention == replace(
        after.grid_meter.sign_convention,
        source=before.grid_meter.sign_convention.source,
    )
    assert [p.power_entity.confidence for p in before.pv] == [
        p.power_entity.confidence for p in after.pv
    ]


def test_every_result_has_source_and_confidence():
    profile = run_classifiers(_with_load("full"))
    fields = [
        profile.grid_meter.power_entity,
        profile.grid_meter.sign_convention,
        profile.house_load.power_entity,
        profile.pv[0].power_entity,
    ]
    for f in fields:
        assert isinstance(f.confidence, Confidence)
        assert f.source.kind


def test_no_state_attributes_needed_for_grid():
    snap = ALL_SCENARIOS["grid_only"]().snapshot
    snap = replace(snap, states=tuple(StateSnap(s.entity_id) for s in snap.states))
    assert run_classifiers(snap).grid_meter is not None


def test_two_grid_devices_tie_is_uncertain():
    b = Builder()
    add_grid_meter(b, "grid_a")
    add_grid_meter(b, "grid_b")
    grid = run_classifiers(b.build("x").snapshot).grid_meter
    assert grid.power_entity.confidence is Confidence.UNCERTAIN
    assert grid.power_entity.needs_confirmation


def test_module_source_has_no_denied_tokens():
    source = Path(module.__file__).read_text(encoding="utf-8")
    assert find_denied(source) == []


def _power(b, eid, dev, key=None):
    b.entity(
        eid,
        device_id=dev,
        category=None,
        device_class="power",
        unit="W",
        state_class="measurement",
        translation_key=key,
    )


def _inverter_with_grid(b):
    dev = b.device("hyb", "Hybrid inverter")
    _power(b, "sensor.hyb_grid_power", dev, "grid_power")
    _power(b, "sensor.hyb_pv1_power", dev)
    return dev


def test_dedicated_meter_beats_inverter_grid_power():
    # Inverter first in sort order and equally "named": meter must still win.
    b = Builder()
    _inverter_with_grid(b)
    meter = b.device("p1", "P1 smart meter")
    _power(b, "sensor.p1_power", meter, "grid_power")
    grid = run_classifiers(b.build("both").snapshot).grid_meter
    assert grid.power_entity.value == "sensor.p1_power"
    assert grid.power_entity.confidence is Confidence.LIKELY
    assert not grid.power_entity.needs_confirmation


def test_inverter_only_grid_unchanged():
    b = Builder()
    _inverter_with_grid(b)
    profile = run_classifiers(b.build("inv").snapshot)
    assert profile.grid_meter.power_entity.value == "sensor.hyb_grid_power"


def test_hybrid_inverter_pv_string_is_pv_even_when_grid_device():
    b = Builder()
    dev = _inverter_with_grid(b)
    profile = run_classifiers(b.build("inv").snapshot)
    assert [p.ref for p in profile.pv] == [dev]
    assert profile.pv[0].power_entity.value == "sensor.hyb_pv1_power"


def test_non_inverter_grid_device_is_not_pv():
    profile = _profile("grid_only")
    assert profile.pv == ()


def _pv_of(b, name="pvx"):
    return run_classifiers(b.build(name).snapshot).pv


def test_total_and_strings_choose_the_total_and_mark_balance():
    b = Builder()
    dev = b.device("inv", "Solar inverter")
    _power(b, "sensor.inv_pv1_power", dev)
    _power(b, "sensor.inv_pv2_power", dev)
    _power(b, "sensor.inv_pv_power", dev)
    (pv,) = _pv_of(b)
    assert pv.power_entity.value == "sensor.inv_pv_power"
    assert pv.total_ref == "sensor.inv_pv_power"
    assert pv.string_refs == ("sensor.inv_pv1_power", "sensor.inv_pv2_power")
    assert pv.balance_ready.total_ref == pv.total_ref
    assert pv.balance_ready.string_refs == pv.string_refs


def test_strings_only_are_summed_not_picked():
    b = Builder()
    dev = b.device("inv", "Solar inverter")
    _power(b, "sensor.inv_pv1_power", dev)
    _power(b, "sensor.inv_pv2_power", dev)
    (pv,) = _pv_of(b)
    assert pv.power_entity is None
    assert len(pv.string_refs) == 2
    assert pv.total_ref is None and pv.balance_ready is None


def test_forecast_is_never_a_pv_measurement():
    b = Builder()
    dev = b.device("fc", "Solar forecast service")
    _power(b, "sensor.fc_pv_forecast_power", dev)
    _power(b, "sensor.fc_pv_power", dev)
    (pv,) = _pv_of(b)
    assert pv.power_entity.value == "sensor.fc_pv_power"
    assert "sensor.fc_pv_forecast_power" not in pv.string_refs


def test_forecast_only_device_yields_no_pv():
    b = Builder()
    dev = b.device("fc", "Solar forecast service")
    _power(b, "sensor.fc_pv_forecast_power", dev)
    assert _pv_of(b) == ()


def test_deviceless_inverter_yields_pv():
    b = Builder()
    _power(b, "sensor.zeta_inverter_power", None)
    (pv,) = _pv_of(b)
    assert pv.power_entity.value == "sensor.zeta_inverter_power"


def test_deviceless_non_pv_power_yields_nothing():
    b = Builder()
    _power(b, "sensor.zeta_kettle_power", None)
    assert _pv_of(b) == ()


def test_hybrid_with_grid_and_total_yields_pv_total():
    b = Builder()
    dev = _inverter_with_grid(b)
    _power(b, "sensor.hyb_solar_power", dev)
    (pv,) = _pv_of(b, "hyb")
    assert pv.ref == dev
    assert pv.power_entity.value == "sensor.hyb_solar_power"
    assert pv.balance_ready.string_refs == ("sensor.hyb_pv1_power",)


def _grid_with_counters(*counters):
    """Grid device with a named power sensor plus (name, class, state) counters."""
    b = Builder()
    dev = b.device("p1", "P1 smart meter")
    _power(b, "sensor.p1_power", dev, "grid_power")
    for name, dclass, sclass in counters:
        b.entity(
            f"sensor.{name}",
            device_id=dev,
            category=None,
            device_class=dclass,
            unit="kWh",
            state_class=sclass,
        )
    return b


def _export_of(b, mutate=None):
    snap = b.build("x").snapshot
    if mutate:
        snap = replace(snap, entities=tuple(mutate(e) for e in snap.entities))
    return run_classifiers(snap).grid_meter.export_energy_entity


def test_export_counter_found_with_confidence_and_source():
    b = _grid_with_counters(
        ("p1_energy_import", "energy", "total_increasing"),
        ("p1_energy_export", "energy", "total_increasing"),
    )
    found = _export_of(b)
    assert found.value == "sensor.p1_energy_export"
    assert found.confidence is Confidence.LIKELY
    assert found.source.ref is not None


def test_export_counter_absent_when_none():
    b = _grid_with_counters(("p1_energy_import", "energy", "total_increasing"))
    assert _export_of(b) is None


def test_export_counter_absent_when_several():
    b = _grid_with_counters(
        ("p1_energy_export_t1", "energy", "total_increasing"),
        ("p1_energy_export_t2", "energy", "total_increasing"),
    )
    assert _export_of(b) is None


@pytest.mark.parametrize(
    ("dclass", "sclass"),
    [("energy", "total"), ("energy", "measurement"), ("power", "total_increasing")],
)
def test_export_counter_wrong_kind_never_picked(dclass, sclass):
    b = _grid_with_counters(("p1_energy_export", dclass, sclass))
    assert _export_of(b) is None


def test_export_counter_import_counter_never_picked():
    b = _grid_with_counters(("p1_energy_import", "energy", "total_increasing"))
    assert _export_of(b) is None
    b = _grid_with_counters(("p1_import_not_export", "energy", "total_increasing"))
    assert _export_of(b) is None


@pytest.mark.parametrize("flag", ["disabled", "hidden"])
def test_export_counter_disabled_or_hidden_never_picked(flag):
    b = _grid_with_counters(("p1_energy_export", "energy", "total_increasing"))
    assert (
        _export_of(
            b,
            lambda e: (
                replace(e, **{flag: True})
                if e.entity_id == "sensor.p1_energy_export"
                else e
            ),
        )
        is None
    )


def test_export_counter_on_other_device_never_picked():
    b = _grid_with_counters(("p1_energy_import", "energy", "total_increasing"))
    other = b.device("other", "Other device")
    b.entity(
        "sensor.other_energy_export",
        device_id=other,
        category=None,
        device_class="energy",
        unit="kWh",
        state_class="total_increasing",
    )
    assert _export_of(b) is None


def _house_with_energy(*sensors):
    """House device: load power plus (name, state class, attrs) energy sensors."""
    b = Builder()
    dev = b.device("house", "Home energy hub")
    _power(b, "sensor.hub_power", dev, "house_load")
    attrs = {}
    for name, sclass, extra in sensors:
        b.entity(
            f"sensor.{name}",
            device_id=dev,
            category=None,
            device_class="energy",
            unit="kWh",
            state_class=sclass,
        )
        attrs[f"sensor.{name}"] = extra
    return b, attrs


def _daily_of(b, attrs=None, mutate=None):
    snap = b.build("x").snapshot
    states = tuple(
        replace(s, attributes=s.attributes + tuple((attrs or {}).get(s.entity_id, ())))
        for s in snap.states
    )
    snap = replace(snap, states=states)
    if mutate:
        snap = replace(snap, entities=tuple(mutate(e) for e in snap.entities))
    return run_classifiers(snap).house_load.daily_energy_entity


def test_daily_total_with_last_reset_found():
    b, attrs = _house_with_energy(
        ("hub_energy", "total", (("last_reset", "2026-12-13T00:00:00"),))
    )
    found = _daily_of(b, attrs)
    assert found.value == "sensor.hub_energy"
    assert found.confidence is Confidence.LIKELY
    assert found.source.ref == "dev_house"


def test_daily_total_with_today_token_found():
    b, attrs = _house_with_energy(("hub_energy_today", "total", ()))
    assert _daily_of(b, attrs).value == "sensor.hub_energy_today"


def test_daily_lifetime_counter_never_selected():
    b, attrs = _house_with_energy(
        ("hub_energy_today", "total_increasing", ()),
        ("hub_energy_lifetime", "total_increasing", (("last_reset", "x"),)),
    )
    assert _daily_of(b, attrs) is None


def test_daily_total_without_reset_signal_not_selected():
    b, attrs = _house_with_energy(("hub_energy", "total", ()))
    assert _daily_of(b, attrs) is None


def test_daily_several_candidates_empty():
    b, attrs = _house_with_energy(
        ("hub_energy_today", "total", ()),
        ("hub_energy_daily", "total", ()),
    )
    assert _daily_of(b, attrs) is None


def test_daily_on_other_device_never_picked():
    b, attrs = _house_with_energy()
    other = b.device("other", "Other device")
    b.entity(
        "sensor.other_energy_today",
        device_id=other,
        category=None,
        device_class="energy",
        unit="kWh",
        state_class="total",
    )
    assert _daily_of(b, attrs) is None


def test_daily_other_asset_name_never_picked():
    b, attrs = _house_with_energy(
        ("hub_battery_today", "total", ()),
    )
    assert _daily_of(b, attrs) is None


def test_daily_not_set_when_house_load_ambiguous():
    b, attrs = _house_with_energy(("hub_energy_today", "total", ()))
    _power(b, "sensor.other_house_power", "dev_house", "home_load")
    assert _daily_of(b, attrs) is None


def test_daily_disabled_never_picked():
    b, attrs = _house_with_energy(("hub_energy_today", "total", ()))
    assert (
        _daily_of(
            b,
            attrs,
            lambda e: (
                replace(e, disabled=True)
                if e.entity_id == "sensor.hub_energy_today"
                else e
            ),
        )
        is None
    )


# --- grid meter on the scoring core (F1-F3 and device-less) -------------------
from tests.ems.discovery.scenarios import grid_fixtures as fx  # noqa: E402


def _grid_of(scenario):
    return run_classifiers(scenario.snapshot).grid_meter


def test_f1_localized_meter_found_with_phases_and_counters():
    grid = _grid_of(fx.fixture_localized())
    assert grid.power_entity.value == "sensor.stroomnet_vermogen"
    assert [p.value for p in grid.phase_power_entities] == [
        "sensor.stroomnet_vermogen_fase_1",
        "sensor.stroomnet_vermogen_fase_2",
    ]
    assert [c.value for c in grid.import_energy_entities] == [
        "sensor.stroomnet_afgenomen"
    ]
    assert [c.value for c in grid.export_energy_entities] == [
        "sensor.stroomnet_teruglevering"
    ]
    assert grid.export_energy_entity.value == "sensor.stroomnet_teruglevering"


def test_f2_split_power_is_composed_not_chosen():
    grid = _grid_of(fx.fixture_split_kw())
    assert grid.power_entity is None
    assert grid.import_power_entity.value == "sensor.netzbezug_leistung"
    assert grid.export_power_entity.value == "sensor.netzeinspeisung_leistung"
    assert grid.import_power_entity.confidence is Confidence.LIKELY
    assert not grid.import_power_entity.needs_confirmation


def test_f2_mixed_units_are_flagged_not_summed_blind():
    b = Builder()
    dev = b.device("zaehler", "Stromzähler Beta")
    fx._power(b, "sensor.bezug_leistung", dev, "W", translation_key="grid_import")
    fx._power(b, "sensor.einspeisung_leistung", dev, "kW")
    grid = _grid_of(b.build("mixed"))
    assert grid.import_power_entity.confidence is Confidence.UNCERTAIN
    assert grid.import_power_entity.needs_confirmation


def test_f3_meter_inside_inverter_device_is_found_but_pv_stays_pv():
    profile = run_classifiers(fx.fixture_inverter_grid().snapshot)
    assert profile.grid_meter.power_entity.value == "sensor.gamma_smart_meter_power"
    assert profile.pv


def test_deviceless_split_meter_found_via_pseudo_device_weakly():
    grid = _grid_of(fx.fixture_deviceless_split())
    assert grid.import_power_entity.value == "sensor.delta_grid_import_power"
    assert grid.export_power_entity.value == "sensor.delta_grid_export_power"
    # Grouping is circumstantial: never better than uncertain, confirmed.
    assert grid.import_power_entity.confidence is Confidence.UNCERTAIN
    assert grid.import_power_entity.needs_confirmation


def test_new_grid_scenarios_never_infer_limit_and_keep_sign_uncertain():
    for make in (
        fx.fixture_localized,
        fx.fixture_split_kw,
        fx.fixture_inverter_grid,
        fx.fixture_deviceless_split,
    ):
        grid = _grid_of(make())
        assert grid.connection_limit_kw is None
        assert grid.sign_convention.value == "import_positive"
        assert grid.sign_convention.confidence is Confidence.UNCERTAIN
        assert grid.sign_convention.needs_confirmation


def test_lone_import_sensor_is_not_taken_as_signed_power():
    b = Builder()
    dev = b.device("m", "Meter")
    fx._power(b, "sensor.grid_import_power", dev)
    grid = _grid_of(b.build("lone"))
    assert grid.power_entity is None
    assert grid.import_power_entity.value == "sensor.grid_import_power"
    assert grid.export_power_entity is None
