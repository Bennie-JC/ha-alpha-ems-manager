"""Measured day flows are sealed with the net-return day (#3696)."""

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager.net_return import (
    DAY_FLOW_FIELDS,
    NetReturnAccumulator,
    SealedDay,
)
from custom_components.alpha_ems_manager.normalization import PowerFlows

TZ = UTC
D1 = datetime(2027, 1, 5, 23, 0, tzinfo=TZ)
PRICE = (0.30, 0.05)
WEAR = 0.1

# (house load, PV, import, export, charge, discharge) in W, all distinct.
STEPS = [
    (1000.0, 0.0, 1000.0, 0.0, 0.0, 0.0),
    (1500.0, 3000.0, 0.0, 800.0, 700.0, 0.0),
    (2000.0, 500.0, 300.0, 0.0, 0.0, 1200.0),
    (800.0, 100.0, 650.0, 0.0, 0.0, 250.0),
]


def _flows(row):
    names = (
        "house_load_w",
        "pv_w",
        "grid_import_w",
        "grid_export_w",
        "battery_charge_w",
        "battery_discharge_w",
    )
    return PowerFlows(**dict(zip(names, row, strict=True)))


def _add(acc, now, row):
    return acc.add(now, _flows(row), 5.0, PRICE, TZ, WEAR, None, None, None, None, None)


def _drive(rows):
    """Four quarter steps ending at midnight; the last refresh seals the day."""
    acc = NetReturnAccumulator()
    _add(acc, D1, STEPS[0])
    # An install running since local midnight (#5114).
    acc._before_first.clear()
    t = D1
    for row in rows:
        t += timedelta(minutes=15)
        _add(acc, t, row)
    return acc


def _expected(rows):
    h = 0.25 / 1000.0
    return {
        "load_kwh": sum(r[0] for r in rows) * h,
        "pv_kwh": sum(r[1] for r in rows) * h,
        "import_kwh": sum(r[2] for r in rows) * h,
        "export_kwh": sum(r[3] for r in rows) * h,
        "charge_dc_kwh": sum(r[4] for r in rows) * h,
        "discharge_dc_kwh": sum(r[5] for r in rows) * h,
    }


def test_sealed_day_carries_the_step_sums() -> None:
    acc = _drive(STEPS)
    days = acc.sealed_days()
    assert [d.date for d in days] == ["2027-01-05"]
    day = days[0]
    assert day.complete
    expected = _expected(STEPS)
    for name, value in expected.items():
        assert getattr(day, name) == pytest.approx(value, abs=1e-9), name
    # House load and PV are not mixed up with grid or battery figures.
    assert day.load_kwh != pytest.approx(day.import_kwh)
    assert day.pv_kwh != pytest.approx(day.export_kwh)


def test_day_with_an_unmeasured_gap_seals_none_not_zero() -> None:
    acc = NetReturnAccumulator()
    _add(acc, D1, STEPS[0])
    _add(acc, D1 + timedelta(minutes=15), STEPS[1])
    # A refresh without a value cannot be integrated.
    broken = PowerFlows(
        house_load_w=None,
        pv_w=0.0,
        grid_import_w=0.0,
        grid_export_w=0.0,
        battery_charge_w=0.0,
        battery_discharge_w=0.0,
    )
    acc.add(
        D1 + timedelta(minutes=30),
        broken,
        5.0,
        PRICE,
        TZ,
        WEAR,
        None,
        None,
        None,
        None,
        None,
    )
    _add(acc, datetime(2027, 1, 6, 0, 10, tzinfo=TZ), STEPS[0])
    day = acc.sealed_days()[0]
    assert not day.complete
    for name in DAY_FLOW_FIELDS:
        assert getattr(day, name) is None, name


def test_flows_survive_a_document_round_trip() -> None:
    acc = _drive(STEPS)
    day = acc.sealed_days()[0]
    back = SealedDay.from_dict(day.to_dict())
    for name in DAY_FLOW_FIELDS:
        assert getattr(back, name) == getattr(day, name)


def test_legacy_sealed_day_decodes_flows_as_none() -> None:
    legacy = {
        "date": "2027-01-05",
        "import_saving_eur": 1.0,
        "export_gain_eur": 0.5,
        "wear_eur": -0.1,
        "soc_adjust_eur": 0.0,
        "total_eur": 1.4,
        "steps": 96,
        "incomplete_minutes": 0.0,
        "complete": True,
    }
    day = SealedDay.from_dict(legacy)
    assert day.total_eur == 1.4 and day.complete
    for name in DAY_FLOW_FIELDS:
        assert getattr(day, name) is None
    assert not any(name in day.to_dict() for name in DAY_FLOW_FIELDS)


@pytest.mark.parametrize("bad", [-1.0, float("nan"), "x"])
def test_unusable_flow_value_is_refused(bad) -> None:
    doc = {
        "date": "2027-01-05",
        "import_saving_eur": 1.0,
        "export_gain_eur": 0.5,
        "wear_eur": -0.1,
        "soc_adjust_eur": 0.0,
        "total_eur": 1.4,
        "steps": 96,
        "incomplete_minutes": 0.0,
        "complete": True,
        "import_kwh": bad,
    }
    with pytest.raises((ValueError, TypeError)):
        SealedDay.from_dict(doc)


def test_sealed_day_carries_discharge_value_at_the_import_price() -> None:
    from custom_components.alpha_ems_manager.net_return import (
        discharge_saving_parts,
    )

    day = _drive(STEPS).sealed_days()[0]
    discharged = _expected(STEPS)["discharge_dc_kwh"]
    assert day.discharge_value_eur == pytest.approx(discharged * PRICE[0], abs=1e-9)
    value, wear, saving = discharge_saving_parts(
        day.discharge_value_eur, day.discharge_dc_kwh, day.wear_rate_eur_per_dc_kwh
    )
    assert wear == pytest.approx(WEAR * discharged, abs=1e-9)
    assert saving == pytest.approx(value - wear, abs=1e-9)
    # The wear equals the wear net_return already booked (a positive cost).
    assert wear == pytest.approx(-day.wear_eur, abs=1e-9)


def test_discharge_value_is_none_not_zero_on_a_gap_and_round_trips() -> None:
    from custom_components.alpha_ems_manager.net_return import (
        discharge_saving_parts,
    )

    day = _drive(STEPS).sealed_days()[0]
    back = SealedDay.from_dict(day.to_dict())
    assert back.discharge_value_eur == day.discharge_value_eur
    legacy = {k: v for k, v in day.to_dict().items() if k != "discharge_value_eur"}
    assert SealedDay.from_dict(legacy).discharge_value_eur is None
    assert discharge_saving_parts(None, 1.0, 0.1) == (None, None, None)
    assert discharge_saving_parts(0.5, None, 0.1) == (0.5, None, None)
    assert discharge_saving_parts(0.5, 1.0, None) == (0.5, None, None)


def test_discharge_value_helper_needs_measured_discharge() -> None:
    from custom_components.alpha_ems_manager.net_return import discharge_value_eur

    assert discharge_value_eur([], []) is None
    acc = NetReturnAccumulator()
    _add(acc, D1, STEPS[0])
    _add(acc, D1 + timedelta(minutes=15), STEPS[1])
    flows = list(acc._flows)
    prices = list(acc._prices)
    assert discharge_value_eur(flows, prices) == pytest.approx(0.0)
    assert discharge_value_eur(flows, prices[:-1]) is None


def test_sealed_days_kept_is_unchanged_and_cycle_fields_stay_off_the_lp_day() -> None:
    from custom_components.alpha_ems_manager import net_return

    assert net_return.SEALED_DAYS_KEPT == 400
    day = _drive(STEPS).sealed_days()[0]
    assert not any(k.startswith("cycle_") for k in day.to_dict())
