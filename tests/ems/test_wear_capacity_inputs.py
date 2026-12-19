"""Capacity provenance in the wear resolution inputs (#2777)."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.ems.optimizer.wear_derivation import (
    resolve_wear_dc,
)


def test_capacity_inputs_publish_nominal_learned_used_and_range() -> None:
    res = resolve_wear_dc(
        {"battery_investment_eur": 10000.0},
        22.69,
        "system",
        0.95,
        0.95,
        None,
        None,
        nominal_capacity_kwh=22.8,
        learned_capacity_kwh=22.69,
    )
    assert res.inputs["nominal_capacity_kwh"] == 22.8
    assert res.inputs["learned_capacity_kwh"] == 22.69
    assert res.inputs["used_capacity_kwh"] == 22.69
    assert res.inputs["capacity_range_frac"] == [0.7, 1.05]


def test_capacity_inputs_default_to_none_and_ignore_bad_values() -> None:
    res = resolve_wear_dc(None, None, "option", 1.0, 1.0)
    assert res.inputs["nominal_capacity_kwh"] is None
    assert res.inputs["learned_capacity_kwh"] is None
    assert res.inputs["used_capacity_kwh"] is None
    bad = resolve_wear_dc(
        None,
        10.0,
        "option",
        1.0,
        1.0,
        nominal_capacity_kwh=float("nan"),
        learned_capacity_kwh="x",
    )
    assert bad.inputs["nominal_capacity_kwh"] is None
    assert bad.inputs["learned_capacity_kwh"] is None
    assert bad.inputs["used_capacity_kwh"] == 10.0


def test_wear_is_derived_on_usable_not_nominal_capacity() -> None:
    options = {"battery_investment_eur": 10000.0}
    nominal = resolve_wear_dc(options, 20.0, "system", 1.0, 1.0)
    usable = resolve_wear_dc(
        options, 20.0, "system", 1.0, 1.0, usable_capacity_kwh=16.0
    )
    assert usable.inputs["used_capacity_kwh"] == 16.0
    assert usable.inputs["capacity_kwh"] == 20.0
    assert usable.eur_per_dc_kwh == pytest.approx(nominal.eur_per_dc_kwh * 20 / 16)
    bad = resolve_wear_dc(options, 20.0, "system", 1.0, 1.0, usable_capacity_kwh=0.0)
    assert bad.eur_per_dc_kwh == pytest.approx(nominal.eur_per_dc_kwh)
