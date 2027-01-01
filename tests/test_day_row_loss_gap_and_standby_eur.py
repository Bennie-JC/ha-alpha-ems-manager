"""Finance day row: modelled-vs-measured loss gap and raw negative standby EUR."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.coordinator import (
    _day_battery_standby_fields,
)
from custom_components.alpha_ems_manager.ems.insight.day_history import (
    build_day_row,
    decode_row,
    encode_row,
)
from custom_components.alpha_ems_manager.ems_finance_day_store import _LATE_FIELDS


def _q(charge, discharge, price=0.30):
    return {
        "raw_battery_command": False,
        "raw_battery_charge_kwh": charge,
        "raw_battery_discharge_kwh": discharge,
        "price": price,
    }


def _row(loss=None, measured=None, **kw):
    flows = {"conversion_loss_kwh": loss} if loss is not None else None
    allocation = {"loss_dc_kwh_measured": measured} if measured is not None else None
    return build_day_row(
        "2026-12-31",
        "v",
        None,
        None,
        "x",
        None,
        None,
        None,
        allocation=allocation,
        flows=flows,
        **kw,
    )


def test_negative_net_eur_uses_each_quarters_own_price() -> None:
    sections = {
        "quarter_history": {
            "quarters": {"a": _q(0.1, 0.5, price=0.10), "b": _q(0.0, 0.2, price=0.40)}
        }
    }
    f = _day_battery_standby_fields(sections)
    assert f["battery_standby_kwh"] == 0.0
    assert f["battery_standby_eur"] == 0.0
    assert f["battery_standby_negative_net_kwh"] == pytest.approx(-0.6)
    assert f["battery_standby_negative_net_eur"] == pytest.approx(-0.04 - 0.08)


def test_negative_net_eur_none_when_price_unknown_or_net_not_negative() -> None:
    f = _day_battery_standby_fields(
        {"quarter_history": {"quarters": {"a": _q(0.1, 0.5, price=None)}}}
    )
    assert f["battery_standby_negative_net_kwh"] == pytest.approx(-0.4)
    assert f["battery_standby_negative_net_eur"] is None
    f = _day_battery_standby_fields(
        {"quarter_history": {"quarters": {"a": _q(0.5, 0.1)}}}
    )
    assert f["battery_standby_negative_net_eur"] is None


def test_negative_net_eur_reaches_row_and_survives_roundtrip() -> None:
    row = _row(battery_standby_negative_net_eur=-0.51)
    assert row.battery_standby_negative_net_eur == -0.51
    assert decode_row(encode_row(row)).battery_standby_negative_net_eur == -0.51
    assert _row().battery_standby_negative_net_eur is None
    assert "battery_standby_negative_net_eur" in _LATE_FIELDS


def test_loss_gap_and_flag_for_negative_measured_loss() -> None:
    row = _row(loss=0.5, measured=-0.002)
    assert row.conversion_loss_gap_kwh == pytest.approx(0.502)
    assert row.efficiency_above_100 is True
    back = decode_row(encode_row(row))
    assert back.conversion_loss_gap_kwh == pytest.approx(0.502)
    assert back.efficiency_above_100 is True


def test_loss_gap_flag_false_for_positive_and_zero_measured_loss() -> None:
    assert _row(loss=0.5, measured=0.3).conversion_loss_gap_kwh == pytest.approx(0.2)
    assert _row(loss=0.5, measured=0.3).efficiency_above_100 is False
    zero = _row(loss=0.5, measured=0.0)
    assert zero.efficiency_above_100 is False
    assert zero.conversion_loss_gap_kwh == pytest.approx(0.5)


def test_loss_gap_and_flag_none_when_input_missing() -> None:
    no_model = _row(measured=-0.1)
    assert no_model.conversion_loss_gap_kwh is None
    assert no_model.efficiency_above_100 is True
    no_measured = _row(loss=0.5)
    assert no_measured.conversion_loss_gap_kwh is None
    assert no_measured.efficiency_above_100 is None
    assert "conversion_loss_gap_kwh" not in no_measured.reasons
