"""Tests for the built-in inverter class table and its pure selection."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.ems.forecast.inverter_profiles import (
    INVERTER_CLASSES,
    select_inverter_profile,
)

ROWS_WITH_PATTERNS = [r for r in INVERTER_CLASSES if r.patterns]

# One synthetic registry string per pattern, in table order.
MODEL_CASES = [
    ("Huawei", "SUN2000-10KTL-M1", "hv_hybrid"),
    ("Huawei", "SUN2000-5MB-0", "hv_hybrid"),
    ("Sungrow", "SH10RT", "hv_hybrid"),
    ("Sungrow", "SH5.0RT", "hv_hybrid"),
    ("Solax", "X1-Hybrid-5.0-HV", "hv_hybrid"),
    ("Solax", "X3-Ultra-10K-HV", "hv_hybrid"),
    ("Deye", "SG04HP3", "hv_hybrid"),
    ("Victron", "MultiPlus-II 48/5000", "lv48_hybrid"),
    ("Victron", "Quattro 48/10000", "lv48_hybrid"),
    ("Victron", "Multi RS Solar", "lv48_hybrid"),
    ("Growatt", "SPF 5000 ES", "lv48_hybrid"),
    ("Growatt", "SPF5000", "lv48_hybrid"),
    ("Deye", "SG05LP1", "lv48_hybrid"),
    ("SMA", "Sunny Boy Storage 3.7", "ac_coupled"),
    ("SMA", "SBS2.5", "ac_coupled"),
    ("Tesla", "Powerwall 2", "ac_coupled"),
    ("Enphase", "IQ Battery 5P", "ac_coupled"),
]


@pytest.mark.parametrize(("maker", "model", "key"), MODEL_CASES)
def test_registry_pattern_selects_its_row(maker, model, key):
    profile = select_inverter_profile(maker, model, None)
    assert (profile.key, profile.source) == (key, "registry")
    row = next(r for r in INVERTER_CLASSES if r.key == key)
    assert (profile.eta_i, profile.measuring_side) == (row.eta_i, row.measuring_side)


def test_every_pattern_row_is_covered_by_a_case():
    assert {r.key for r in ROWS_WITH_PATTERNS} == {k for _, _, k in MODEL_CASES}


def test_match_is_case_insensitive_and_registry_beats_voltage():
    profile = select_inverter_profile("VICTRON", "MULTIPLUS-II", 590.0)
    assert (profile.key, profile.source) == ("lv48_hybrid", "registry")


@pytest.mark.parametrize(
    ("volts", "key"),
    [
        (590.0, "hv_hybrid"),
        (51.0, "lv48_hybrid"),
        (40.0, "lv48_hybrid"),
        (60.0, "lv48_hybrid"),
        (140.1, "hv_hybrid"),
    ],
)
def test_voltage_class_without_model(volts, key):
    profile = select_inverter_profile(None, None, volts)
    assert (profile.key, profile.source) == (key, "voltage_class")


@pytest.mark.parametrize("volts", [100.0, 60.5, 140.0, 39.9, None, float("nan"), True])
def test_no_class_gives_default(volts):
    profile = select_inverter_profile(None, "", volts)
    assert (profile.key, profile.source) == ("generic_default", "default")
    assert profile.eta_i == 0.95 and profile.measuring_side == "dc"


def test_unmatched_model_falls_back_to_voltage_then_default():
    assert select_inverter_profile("Acme", "Foo 1", 590.0).source == "voltage_class"
    assert select_inverter_profile("Acme", "Foo 1", None).source == "default"


def test_ac_coupled_row_is_ac_side_with_unit_efficiency():
    profile = select_inverter_profile("SMA", "Sunny Boy Storage 3.7", None)
    assert profile.eta_i == 1.0 and profile.measuring_side == "ac"


def test_voltage_class_never_yields_ac_coupled():
    for volts in range(0, 1000):
        assert select_inverter_profile(None, None, float(volts)).key != "ac_coupled"
