"""Tests for the per-destination value explainer."""

import pytest

from custom_components.alpha_ems_manager.ems.insight.destination_explainer import (
    BATTERY,
    BOILER,
    DEFINITIONS,
    DESTINATIONS,
    EV,
    EXPORT,
    explain_destination,
)

BASE = {
    "export_price": 0.05,
    "import_price": 0.20,
    "round_trip_efficiency": 0.8882,
    "battery_wear_eur_per_kwh": 0.02,
    "boiler_heat_cost_eur_per_kwh": 0.08,
    "ev_shortfall_price": None,
}


def _vals(r):
    return {a.destination: a.value_eur_per_kwh for a in r.alternatives}


@pytest.mark.parametrize(
    ("override", "chosen", "runner"),
    [
        ({"export_price": 0.40}, EXPORT, EV),
        (
            {"import_price": 0.10, "boiler_heat_cost_eur_per_kwh": 0.30},
            BOILER,
            EV,
        ),
        ({"import_price": 0.10, "ev_shortfall_price": 0.50}, EV, BOILER),
        (
            {
                "import_price": None,
                "export_price": 0.01,
                "boiler_heat_cost_eur_per_kwh": 0.0,
            },
            EXPORT,
            BOILER,
        ),
    ],
)
def test_chosen_is_highest_value(override, chosen, runner):
    r = explain_destination(**{**BASE, **override})
    assert r.chosen == chosen
    assert r.runner_up == runner


def test_battery_chosen_when_wear_adjusted_value_highest():
    r = explain_destination(
        export_price=0.05,
        import_price=0.30,
        round_trip_efficiency=0.9,
        battery_wear_eur_per_kwh=0.01,
        boiler_heat_cost_eur_per_kwh=0.05,
        ev_shortfall_price=0.10,
    )
    assert r.chosen == BATTERY
    assert _vals(r)[BATTERY] == pytest.approx(0.26)
    assert r.runner_up == EV


def test_every_alternative_has_value_and_definition():
    r = explain_destination(**BASE)
    assert [a.destination for a in r.alternatives] == list(DESTINATIONS)
    for a in r.alternatives:
        assert a.definition == DEFINITIONS[a.destination]
        assert a.value_eur_per_kwh is not None


def test_reasons_name_chosen_and_runner_up():
    r = explain_destination(**{**BASE, "export_price": 0.40})
    assert "export" in r.reason_en and "the EV" in r.reason_en
    assert "export" in r.reason_nl and "de EV" in r.reason_nl


@pytest.mark.parametrize(
    ("missing", "dest"),
    [
        ("export_price", EXPORT),
        ("round_trip_efficiency", BATTERY),
        ("battery_wear_eur_per_kwh", BATTERY),
        ("boiler_heat_cost_eur_per_kwh", BOILER),
    ],
)
def test_missing_input_is_unavailable_not_zero(missing, dest):
    r = explain_destination(**{**BASE, missing: None})
    alt = next(a for a in r.alternatives if a.destination == dest)
    assert alt.value_eur_per_kwh is None
    assert not alt.available
    assert r.chosen != dest


def test_ev_unavailable_without_shortfall_and_import():
    r = explain_destination(**{**BASE, "import_price": None})
    assert _vals(r)[EV] is None
    assert _vals(r)[BATTERY] is None


def test_nothing_available():
    r = explain_destination(
        export_price=None,
        import_price=None,
        round_trip_efficiency=None,
        battery_wear_eur_per_kwh=None,
        boiler_heat_cost_eur_per_kwh=None,
    )
    assert r.chosen is None and r.runner_up is None
    assert all(a.value_eur_per_kwh is None for a in r.alternatives)


def test_single_available_has_no_runner_up():
    r = explain_destination(
        export_price=0.1,
        import_price=None,
        round_trip_efficiency=None,
        battery_wear_eur_per_kwh=None,
        boiler_heat_cost_eur_per_kwh=None,
    )
    assert r.chosen == EXPORT and r.runner_up is None
