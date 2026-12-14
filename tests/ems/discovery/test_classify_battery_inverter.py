"""Battery and inverter classifier."""

from __future__ import annotations

import ast
import importlib.util
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.discovery import (
    Confidence,
    RegistrySnapshot,
)
from custom_components.alpha_ems_manager.ems.discovery import specs as specs_module
from custom_components.alpha_ems_manager.ems.discovery.classify import (
    battery_inverter as module,
)
from custom_components.alpha_ems_manager.ems.discovery.classify import (
    run_classifiers,
)
from custom_components.alpha_ems_manager.ems.discovery.specs import (
    SPECS,
    ModelSpec,
    lookup_spec,
)
from tests.ems.discovery.scenarios import ALL_SCENARIOS, find_denied
from tests.ems.discovery.scenarios.builders import (
    Builder,
    add_battery,
    add_inverter,
)

SPEC_KEY = ("Vendor A", "Model B")
GENERIC = {SPEC_KEY: ModelSpec(10.0, 5.0, 4.0, 0.9, verified=True)}
UNVERIFIED = {SPEC_KEY: ModelSpec(10.0, 5.0, 4.0, 0.9, verified=False)}


def _setup(model: str = "Model B") -> tuple[Builder, str, str]:
    b = Builder()
    inv = add_inverter(b)
    bat = add_battery(b, inv)
    b.devices[-1] = replace(b.devices[-1], model=model)
    return b, inv, bat


def _num(b: Builder, eid: str, dev: str, unit: str, **caps: object) -> None:
    b.entity(eid, device_id=dev, category=None, unit=unit, state="3000")
    i = len(b.entities) - 1
    b.entities[i] = replace(b.entities[i], capabilities=tuple(sorted(caps.items())))


def _sensor(b: Builder, eid: str, dev: str, unit: str, state: str, dc: str) -> None:
    b.entity(
        eid,
        device_id=dev,
        category=None,
        device_class=dc,
        unit=unit,
        state_class="measurement",
        state=state,
    )


def _run(b: Builder, specs=None) -> dict:
    return module.classify_battery_inverter(b.build("t").snapshot, specs)


def test_no_battery_scenario_is_empty():
    profile = run_classifiers(ALL_SCENARIOS["no_battery"]().snapshot)
    assert profile.batteries == ()
    assert len(profile.inverters) == 1


@pytest.mark.parametrize("name", ["ups_only", "ev_only", "grid_only", "heat_pump"])
def test_other_battery_like_devices_are_not_home_batteries(name):
    assert run_classifiers(ALL_SCENARIOS[name]().snapshot).batteries == ()


def test_device_batteries_are_not_home_batteries_but_real_one_is():
    profile = run_classifiers(ALL_SCENARIOS["device_batteries"]().snapshot)
    (bat,) = profile.batteries
    assert bat.soc_entity.value == "sensor.test_battery_soc"


def test_full_scenario_links_battery_to_inverter_via_device():
    profile = run_classifiers(ALL_SCENARIOS["full"]().snapshot)
    (bat,) = profile.batteries
    assert bat.inverter_ref == profile.inverters[0].ref
    assert bat.soc_entity.confidence is Confidence.LIKELY
    assert bat.power_entity.value == "sensor.test_battery_power"
    assert bat.capacity_kwh_net is None
    assert profile.confirmations_needed() == tuple(
        c for c in profile.confirmations_needed() if c.startswith("grid_meter")
    )


def test_inverter_model_and_sw_version():
    b, _inv, _ = _setup()
    b.devices[0] = replace(b.devices[0], sw_version="1.2.3")
    (info,) = _run(b)["inverters"]
    assert info.model.value == "Model X"
    assert info.sw_version.value == "1.2.3"
    assert info.control_capabilities is None


def test_via_device_chain_reaches_inverter():
    b, inv, _bat = _setup()
    mid = b.device("hub", "Test hub")
    b.devices[-1] = replace(b.devices[-1], via_device_id=inv)
    b.devices[1] = replace(b.devices[1], via_device_id=mid)
    (bat_info,) = _run(b)["batteries"]
    assert bat_info.inverter_ref == inv


def test_hybrid_device_is_inverter_and_battery():
    b = Builder()
    dev = b.device("hybrid_inverter", "Test hybrid inverter")
    _sensor(b, "sensor.test_hybrid_soc", dev, "%", "50", "battery")
    _sensor(b, "sensor.test_hybrid_ac_power", dev, "W", "10", "power")
    _sensor(b, "sensor.test_battery_power", dev, "W", "10", "power")
    out = _run(b)
    (bat,) = out["batteries"]
    (inv,) = out["inverters"]
    assert bat.inverter_ref == inv.ref == dev
    assert inv.is_hybrid.value is True
    assert bat.power_entity.value == "sensor.test_battery_power"


def test_capacity_from_kwh_sensor_is_likely_and_pending():
    b, _, bat = _setup()
    _sensor(
        b, "sensor.test_battery_usable_capacity", bat, "kWh", "9.5", "energy_storage"
    )
    profile = replace(run_classifiers(b.build("t").snapshot))
    cap = profile.batteries[0].capacity_kwh_net
    assert cap.value == 9.5
    assert cap.confidence is Confidence.LIKELY
    assert cap.needs_confirmation and cap.safety_critical
    assert profile.batteries[0].net_basis.value == "reported"
    assert "batteries[0].capacity_kwh_net" in profile.confirmations_needed()


def test_capacity_without_net_statement_is_assumed():
    b, _, bat = _setup()
    _sensor(b, "sensor.test_battery_capacity", bat, "Wh", "10000", "energy_storage")
    info = _run(b)["batteries"][0]
    assert info.capacity_kwh_net.value == 10.0
    assert info.capacity_kwh_net.confidence is Confidence.LIKELY
    assert info.net_basis.value == "assumed"
    assert info.net_basis.needs_confirmation


def test_gross_capacity_is_uncertain():
    b, _, bat = _setup()
    _sensor(b, "sensor.test_battery_rated_capacity", bat, "kWh", "12", "energy_storage")
    cap = _run(b)["batteries"][0].capacity_kwh_net
    assert cap.confidence is Confidence.UNCERTAIN
    assert cap.needs_confirmation


@pytest.mark.parametrize("state", ["unknown", "0", "-3", "nan", "inf"])
def test_unusable_capacity_state_is_ignored(state):
    b, _, bat = _setup()
    _sensor(b, "sensor.test_battery_capacity", bat, "kWh", state, "energy_storage")
    assert _run(b)["batteries"][0].capacity_kwh_net is None


def test_capacity_counter_is_not_a_capacity():
    b, _, bat = _setup()
    b.entity(
        "sensor.test_battery_capacity_total",
        device_id=bat,
        category=None,
        device_class="energy",
        unit="kWh",
        state_class="total_increasing",
        state="100",
    )
    assert _run(b)["batteries"][0].capacity_kwh_net is None


def test_verified_spec_is_certain_and_not_pending():
    b, _, _ = _setup()
    info = _run(b, GENERIC)["batteries"][0]
    for f in (info.capacity_kwh_net, info.max_charge_kw, info.max_discharge_kw):
        assert f.confidence is Confidence.CERTAIN
        assert not f.needs_confirmation
    assert info.net_basis.value == "reported"
    assert info.round_trip_efficiency.value == 0.9
    assert info.round_trip_efficiency.needs_confirmation
    profile = replace(run_classifiers(b.build("t").snapshot))
    assert profile.confirmations_needed() == ()


def test_verified_spec_beats_sensor_and_is_certain():
    b, _, bat = _setup()
    _sensor(b, "sensor.test_battery_capacity", bat, "kWh", "9.5", "energy_storage")
    cap = _run(b, GENERIC)["batteries"][0].capacity_kwh_net
    assert (cap.value, cap.confidence) == (10.0, Confidence.CERTAIN)


def test_unverified_spec_never_certain():
    b, _, _ = _setup()
    info = _run(b, UNVERIFIED)["batteries"][0]
    for f in (info.capacity_kwh_net, info.max_charge_kw, info.max_discharge_kw):
        assert f.confidence is not Confidence.CERTAIN
        assert f.needs_confirmation


def test_unverified_spec_does_not_override_sensor():
    b, _, bat = _setup()
    _sensor(
        b, "sensor.test_battery_usable_capacity", bat, "kWh", "9.5", "energy_storage"
    )
    cap = _run(b, UNVERIFIED)["batteries"][0].capacity_kwh_net
    assert (cap.value, cap.confidence) == (9.5, Confidence.LIKELY)


def test_spec_matches_on_inverter_device_in_chain():
    b, _, _ = _setup(model="Other")
    b.devices[0] = replace(b.devices[0], model="Model B")
    specs = {("vendor a", "model b"): ModelSpec(8.0, verified=True)}
    cap = _run(b, specs)["batteries"][0].capacity_kwh_net
    assert cap.confidence is Confidence.CERTAIN


def test_number_max_gives_likely_limits():
    b, inv, bat = _setup()
    _num(b, "number.test_max_charge_power", bat, "W", max=4600, min=0)
    _num(b, "number.test_max_discharge_power", inv, "kW", max=3.5, min=0)
    info = _run(b)["batteries"][0]
    assert info.max_charge_kw.value == 4.6
    assert info.max_charge_kw.confidence is Confidence.LIKELY
    assert info.max_discharge_kw.value == 3.5
    assert info.max_discharge_kw.confidence is Confidence.LIKELY
    assert info.max_charge_kw.needs_confirmation


def test_number_without_max_is_uncertain_setting():
    b, _, bat = _setup()
    _num(b, "number.test_charge_power", bat, "W")
    f = _run(b)["batteries"][0].max_charge_kw
    assert (f.value, f.confidence) == (3.0, Confidence.UNCERTAIN)
    assert f.needs_confirmation


def test_conflicting_limits_are_uncertain():
    b, inv, bat = _setup()
    _num(b, "number.test_max_charge_power", bat, "W", max=4000)
    _num(b, "number.test_charge_power_limit", inv, "W", max=5000)
    f = _run(b)["batteries"][0].max_charge_kw
    assert f.confidence is Confidence.UNCERTAIN


def test_number_without_power_unit_is_not_a_limit():
    b, _, bat = _setup()
    _num(b, "number.test_max_charge_current", bat, "A", max=50)
    assert _run(b)["batteries"][0].max_charge_kw is None


def test_all_safety_critical_below_certain_are_pending():
    b, _inv, bat = _setup()
    _sensor(b, "sensor.test_battery_capacity", bat, "kWh", "9.5", "energy_storage")
    _num(b, "number.test_max_charge_power", bat, "W", max=4000)
    _num(b, "number.test_max_discharge_power", bat, "W", max=3000)
    profile = run_classifiers(b.build("t").snapshot)
    assert set(profile.confirmations_needed()) >= {
        "batteries[0].capacity_kwh_net",
        "batteries[0].max_charge_kw",
        "batteries[0].max_discharge_kw",
    }


def test_control_capabilities_use_generic_names():
    b, inv, bat = _setup()
    _num(b, "number.test_max_charge_power", bat, "W", max=4000)
    _num(b, "number.test_discharge_power_limit", inv, "W", max=3000)
    _num(b, "number.test_export_power_limit", inv, "W")
    _num(b, "number.test_minimum_soc", inv, "%")
    _num(b, "number.test_unrelated_gain", inv, "x")
    for eid, dev in (
        ("select.test_working_mode", inv),
        ("switch.test_grid_charging", inv),
    ):
        b.entity(eid, device_id=dev, category=None, state="on")
    (info,) = _run(b)["inverters"]
    assert info.control_capabilities.value == (
        "select_operating_mode",
        "set_charge_power_limit",
        "set_discharge_power_limit",
        "set_export_limit",
        "set_min_soc",
        "toggle_grid_charging",
    )
    assert info.control_capabilities.confidence is Confidence.LIKELY


def test_ev_and_ups_controls_are_not_inverter_capabilities():
    b, _inv, _ = _setup()
    other = b.device("other", "Test other")
    _num(b, "number.test_charge_power", other, "W", max=1)
    (info,) = _run(b)["inverters"]
    assert info.control_capabilities is None


def test_round_trip_efficiency_hint_from_sensor():
    b, _, bat = _setup()
    _sensor(b, "sensor.test_round_trip_efficiency", bat, "%", "92", "")
    eff = _run(b)["batteries"][0].round_trip_efficiency
    assert eff.value == 0.92
    assert eff.confidence is Confidence.UNCERTAIN
    assert eff.needs_confirmation


def test_disabled_entities_are_ignored():
    b, _, bat = _setup()
    _num(b, "number.test_max_charge_power", bat, "W", max=4000)
    b.entities[-1] = replace(b.entities[-1], disabled=True)
    assert _run(b)["batteries"][0].max_charge_kw is None


def _batteries(name: str):
    return run_classifiers(ALL_SCENARIOS[name]().snapshot).batteries


def test_hybrid_without_device_gives_one_battery_and_no_soh_battery():
    (battery,) = _batteries("hybrid_no_device")
    assert battery.soc_entity.value == "sensor.hyb_battery_soc"
    assert battery.soc_entity.confidence is Confidence.LIKELY
    assert not battery.soc_entity.needs_confirmation
    assert battery.power_entity.value == "sensor.hyb_battery_power"


def test_only_device_batteries_give_no_battery():
    assert _batteries("device_batteries_only") == ()


def test_vehicle_without_ev_token_is_excluded():
    (battery,) = _batteries("vehicle_integration")
    assert battery.ref == "dev_battery"


def test_soc_without_storage_evidence_needs_confirmation():
    b = Builder()
    dev = b.device("lone", "Test lone")
    b.entity(
        "sensor.test_lone_soc",
        device_id=dev,
        category=None,
        device_class="battery",
        unit="%",
    )
    (battery,) = run_classifiers(b.build("lone").snapshot).batteries
    assert battery.soc_entity.needs_confirmation


def test_two_batteries_are_listed_separately():
    b, inv, _ = _setup()
    add_battery(b, inv, key="battery_two")
    out = _run(b)
    assert [x.ref for x in out["batteries"]] == ["dev_battery", "dev_battery_two"]


def test_empty_snapshot():
    out = module.classify_battery_inverter(RegistrySnapshot())
    assert out == {"inverters": (), "batteries": ()}


def test_runner_includes_classifier():
    assert (
        module.classify_battery_inverter
        in __import__(
            "custom_components.alpha_ems_manager.ems.discovery.classify",
            fromlist=["CLASSIFIERS"],
        ).CLASSIFIERS
    )


def test_specs_default_table_is_empty_and_lookup():
    assert len(SPECS) == 0
    assert lookup_spec("Vendor A", "Model B") is None
    assert lookup_spec(None, "Model B", GENERIC) is None
    assert lookup_spec(" vendor a", "MODEL B ", GENERIC).verified is True


def test_specs_imports_without_home_assistant():
    path = Path(specs_module.__file__)
    tree = ast.parse(path.read_text())
    roots = {
        (n.module or "").split(".")[0]
        for n in ast.walk(tree)
        if isinstance(n, ast.ImportFrom)
    } | {
        a.name.split(".")[0]
        for n in ast.walk(tree)
        if isinstance(n, ast.Import)
        for a in n.names
    }
    assert roots <= set(sys.stdlib_module_names) | {"__future__"}
    spec = importlib.util.spec_from_file_location("specs_isolated", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["specs_isolated"] = mod
    try:
        spec.loader.exec_module(mod)
    finally:
        del sys.modules["specs_isolated"]
    assert dict(mod.SPECS) == {}


def test_sources_contain_no_brand_names():
    for mod in (module, specs_module):
        assert find_denied(Path(mod.__file__).read_text()) == []
