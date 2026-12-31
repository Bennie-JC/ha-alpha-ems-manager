"""Battery standby day figure: never negative, unknown quarters carry a reason.

The 30-12 shape: a day with many command-free quarters whose battery flow is
missing. Information only; nothing in the plan path reads these fields.
"""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.coordinator import (
    _day_battery_standby,
    _day_battery_standby_fields,
)


def _q(charge, discharge, price=0.30, command=False):
    return {
        "raw_battery_command": command,
        "raw_battery_charge_kwh": charge,
        "raw_battery_discharge_kwh": discharge,
        "price": price,
    }


def _sections(quarters, allocation=None):
    out = {"quarter_history": {"quarters": quarters}}
    if allocation is not None:
        out["battery_allocation"] = {"quarters": allocation}
    return out


def test_missing_flow_quarters_are_unknown_and_net_is_not_negative() -> None:
    """AC-1: discharge recorded, charge absent never drives the net negative."""
    quarters = {f"01:{i:02d}": _q(None, 0.05) for i in (0, 15, 30, 45)}
    quarters["02:00"] = _q(0.2, 0.0)
    f = _day_battery_standby_fields(_sections(quarters))
    assert f["battery_standby_kwh"] == pytest.approx(0.2)
    assert f["battery_standby_kwh"] >= 0
    assert f["battery_standby_unknown_quarters"] == 4
    assert f["battery_standby_unknown_reason"] == "no_flow_data"
    assert f["battery_standby_negative_net_kwh"] is None


def test_flow_register_marks_quarter_without_flow() -> None:
    """A quarter the flow register has no figure for is unknown; gap from it."""
    quarters = {
        "03:00": _q(0.5, 0.0),
        "03:15": _q(1.0, 0.0),  # raw charge, nothing registered: the gap
        "03:30": _q(0.0, 0.9),  # no register entry at all
    }
    allocation = {
        "03:00": {"grid_charge_kwh": 0.5},
        "03:15": {"grid_charge_kwh": None, "pv_charge_kwh": None},
    }
    f = _day_battery_standby_fields(_sections(quarters, allocation))
    assert f["battery_standby_kwh"] == pytest.approx(0.5)
    assert f["battery_standby_unknown_quarters"] == 2
    assert f["battery_standby_unknown_kwh"] == pytest.approx(1.0)
    assert f["battery_standby_unknown_reason"] == "no_flow_data"


def test_non_finite_and_negative_raw_values_are_unknown() -> None:
    quarters = {
        "a": _q(float("nan"), 0.0),
        "b": _q(0.1, float("inf")),
        "c": _q(-0.1, 0.0),
        "d": _q(True, 0.0),
    }
    f = _day_battery_standby_fields(_sections(quarters))
    assert f["battery_standby_kwh"] is None
    assert f["battery_standby_unknown_quarters"] == 4


def test_complete_flow_negative_net_is_clamped_with_eur() -> None:
    """AC-2: raw value kept, kWh and EUR clamped."""
    f = _day_battery_standby_fields(_sections({"a": _q(0.1, 0.4)}))
    assert f["battery_standby_kwh"] == 0.0
    assert f["battery_standby_eur"] == 0.0
    assert f["battery_standby_negative_net_kwh"] == pytest.approx(-0.3)
    assert f["battery_standby_unknown_quarters"] == 0
    assert f["battery_standby_unknown_reason"] is None
    assert f["battery_standby_unknown_kwh"] is None


def test_no_contributing_quarter_stays_none_not_zero() -> None:
    """AC-3."""
    for quarters in ({}, {"a": _q(1.0, 0.0, command=True)}, {"a": _q(None, None)}):
        f = _day_battery_standby_fields(_sections(quarters))
        assert f["battery_standby_kwh"] is None
        assert f["battery_standby_eur"] is None
        assert f["battery_standby_negative_net_kwh"] is None
    assert _day_battery_standby(None) == (None, None)


def test_non_negative_complete_day_is_unchanged() -> None:
    """AC-5: 0.43 - 0.41 at 0.30 stays 0.02 kWh / 0.006 EUR."""
    quarters = {"a": _q(0.43, 0.0), "b": _q(0.0, 0.41)}
    allocation = {"a": {"grid_charge_kwh": 0.43}, "b": {"battery_to_house_kwh": 0.41}}
    for sections in (_sections(quarters), _sections(quarters, allocation)):
        kwh, eur = _day_battery_standby(sections)
        assert kwh == pytest.approx(0.02)
        assert eur == pytest.approx(0.006)


def test_missing_price_keeps_eur_none_after_clamp() -> None:
    f = _day_battery_standby_fields(_sections({"a": _q(0.1, 0.4, price=None)}))
    assert f["battery_standby_kwh"] == 0.0
    assert f["battery_standby_eur"] is None
