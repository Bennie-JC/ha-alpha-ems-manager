"""Capacity provenance in the wear resolution inputs (#2777)."""

from __future__ import annotations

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


def _coordinator(margin: float):
    from types import SimpleNamespace

    cfg = SimpleNamespace(
        battery_capacity_kwh=22.8,
        battery_max_charge_kw=10.0,
        battery_max_discharge_kw=10.0,
        battery_round_trip_efficiency_percent=90.0,
        battery_min_soc_percent=10.0,
        grid_charge_margin_eur_per_kwh=margin,
        minimum_trade_gain_eur=0.10,
    )
    return SimpleNamespace(config=cfg, learned_battery=None, entry=None)


def test_hurdle_report_names_the_binding_margin() -> None:
    from datetime import UTC, datetime

    from custom_components.alpha_ems_manager.ems_bridge import hurdle_report

    now = datetime(2027, 1, 15, 12, tzinfo=UTC)
    low = hurdle_report(_coordinator(0.0), now)
    assert low is not None
    assert low["binding_margin"] == "wear"
    assert low["effective_hurdle_eur_per_kwh"] == 0.0
    high = hurdle_report(_coordinator(0.5), now)
    assert high is not None
    assert high["binding_margin"] == "grid_charge_margin"
    assert high["effective_hurdle_eur_per_kwh"] > 0
    assert high["inputs"]["eta_charge"] > 0
    assert hurdle_report(object(), now) is None
