"""Battery flow allocation day totals on the finance day row (synthetic data)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from custom_components.alpha_ems_manager.ems.insight import day_history
from custom_components.alpha_ems_manager.ems.insight.day_history import (
    ALLOCATION_COUNT_FIELD,
    ALLOCATION_FIELDS,
    FLOW_FIELDS,
    PERIOD_SUM_FIELDS,
    FinanceDay,
    build_day_row,
    build_period_records,
    decode_row,
    encode_row,
    sum_allocation_day,
)
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve

from ...test_investment_plan_unchanged import _night_problem
from .test_day_history import _row


def _q(grid, pv, to_grid, to_house, reason=None):
    return {
        "grid_charge_kwh": grid,
        "pv_charge_kwh": pv,
        "battery_to_grid_kwh": to_grid,
        "battery_to_house_kwh": to_house,
        "reason": reason,
    }


SECTION = {
    "quarters": {
        "10:00": _q(1.0, 0.5, 0.25, 0.75),
        "10:15": _q(2.0, 0.0, 0.0, 1.5),
        "10:30": _q(None, None, None, None, "unknown_flow"),
    }
}


def test_day_sums_equal_the_quarter_records_per_field() -> None:  # AC-1
    out = sum_allocation_day(SECTION)
    assert out["grid_charge_kwh"] == pytest.approx(3.0)
    assert out["pv_charge_kwh"] == pytest.approx(0.5)
    assert out["battery_to_grid_kwh"] == pytest.approx(0.25)
    assert out["battery_to_house_kwh"] == pytest.approx(2.25)
    assert out[ALLOCATION_COUNT_FIELD] == 3


def test_sealed_row_carries_the_four_fields_and_the_count() -> None:  # AC-1
    row = _row("2026-06-01", allocation=sum_allocation_day(SECTION))
    assert row.grid_charge_kwh == pytest.approx(3.0)
    assert row.pv_charge_kwh == pytest.approx(0.5)
    assert row.battery_to_grid_kwh == pytest.approx(0.25)
    assert row.battery_to_house_kwh == pytest.approx(2.25)
    assert row.allocation_quarters_recorded == 3
    back = decode_row(encode_row(row))
    assert back is not None
    for name in (*ALLOCATION_FIELDS, ALLOCATION_COUNT_FIELD):
        assert getattr(back, name) == getattr(row, name), name
    for name in ALLOCATION_FIELDS:
        assert name not in row.reasons


@pytest.mark.parametrize("section", [None, {"quarters": {}}])
def test_day_without_records_is_none_with_a_reason_never_zero(section) -> None:  # AC-2
    row = _row("2026-06-01", allocation=sum_allocation_day(section))
    for name in ALLOCATION_FIELDS:
        assert getattr(row, name) is None, name
        assert row.reasons[name] == "no_allocation", name
    assert row.allocation_quarters_recorded == 0


def test_day_of_unknown_quarters_keeps_the_quarter_reason() -> None:  # AC-2
    only_unknown = {"quarters": {"10:30": SECTION["quarters"]["10:30"]}}
    row = _row("2026-06-01", allocation=sum_allocation_day(only_unknown))
    for name in ALLOCATION_FIELDS:
        assert getattr(row, name) is None, name
        assert row.reasons[name] == "unknown_flow", name
    assert row.allocation_quarters_recorded == 1


def test_a_known_field_beside_an_unknown_one_is_not_zero_filled() -> None:  # AC-2
    part = {"quarters": {"10:00": _q(1.0, 0.5, None, None, "unknown_export")}}
    out = sum_allocation_day(part)
    assert out["grid_charge_kwh"] == pytest.approx(1.0)
    assert out["battery_to_grid_kwh"] is None
    assert out["reasons"]["battery_to_grid_kwh"] == "unknown_export"


def test_row_built_without_allocation_names_no_reason() -> None:  # AC-3
    row = _row("2026-06-01")
    for name in (*ALLOCATION_FIELDS, ALLOCATION_COUNT_FIELD):
        assert getattr(row, name) is None, name
    for name in ALLOCATION_FIELDS:
        assert name not in row.reasons


def test_old_row_without_the_keys_decodes_as_none_and_reencodes_empty() -> None:  # AC-3
    stored = encode_row(_row("2026-06-01"))
    for name in (*ALLOCATION_FIELDS, ALLOCATION_COUNT_FIELD):
        stored.pop(name)
    decoded = decode_row(stored)
    assert decoded is not None
    for name in (*ALLOCATION_FIELDS, ALLOCATION_COUNT_FIELD):
        assert getattr(decoded, name) is None, name
    again = encode_row(decoded)
    for name in (*ALLOCATION_FIELDS, ALLOCATION_COUNT_FIELD):
        assert again[name] is None, name
    assert not any(name in decoded.reasons for name in ALLOCATION_FIELDS)
    assert decoded.complete == decode_row(encode_row(_row("2026-06-01"))).complete


def test_reconstructed_row_keeps_the_fields_none() -> None:  # AC-4
    row = build_day_row("2026-06-01", "1", None, None, "", None, None, None, None)
    row = FinanceDay(**{**row.__dict__, "data_source": "reconstructed"})
    decoded = decode_row(encode_row(row))
    assert decoded is not None and decoded.data_source == "reconstructed"
    for name in (*ALLOCATION_FIELDS, ALLOCATION_COUNT_FIELD):
        assert getattr(decoded, name) is None, name
    records = build_period_records([decoded])
    assert not any(
        name in rec for rec in records.values() for name in ALLOCATION_FIELDS
    )


def test_allocation_fields_stay_out_of_flow_and_period_sums() -> None:  # AC-5
    for name in ALLOCATION_FIELDS:
        assert name not in FLOW_FIELDS
        assert name not in PERIOD_SUM_FIELDS
    assert ALLOCATION_COUNT_FIELD not in PERIOD_SUM_FIELDS
    assert FLOW_FIELDS[:4] == ("import_kwh", "export_kwh", "load_kwh", "pv_kwh")


def test_idle_residual_and_period_records_equal_with_and_without_values() -> (
    None
):  # AC-5
    flows = {name: 1.0 + i for i, name in enumerate(FLOW_FIELDS)}
    plain = _row("2026-06-01", flows=flows)
    with_alloc = _row("2026-06-01", flows=flows, allocation=sum_allocation_day(SECTION))
    assert plain.idle_residual_eur == with_alloc.idle_residual_eur
    assert plain.idle_residual_kwh == with_alloc.idle_residual_kwh
    assert plain.complete == with_alloc.complete
    assert build_period_records([plain]) == build_period_records([with_alloc])
    assert day_history.aggregate([plain], "month") == day_history.aggregate(
        [with_alloc], "month"
    )


def test_allocation_is_not_required_for_complete() -> None:  # AC-6
    assert not set(ALLOCATION_FIELDS) & set(day_history.REQUIRED_FIELDS)
    assert ALLOCATION_COUNT_FIELD not in day_history.REQUIRED_FIELDS


def test_inventory_lists_the_new_fields_in_the_finance_row() -> None:  # AC-7
    doc = Path(__file__).parents[3] / "docs" / "LEARNED_DATA_INVENTORY.md"
    row = next(
        line
        for line in doc.read_text().splitlines()
        if line.startswith("| Finance day rows")
    )
    for name in (*ALLOCATION_FIELDS, ALLOCATION_COUNT_FIELD):
        assert f"`{name}`" in row, name
    assert "`FINANCE_DAY_STORAGE_VERSION` = 3" in row


def test_night_plan_equal_with_allocation_fields_present() -> None:  # AC-8
    before = build_and_solve(_night_problem(0.05))
    _row("2026-06-01", allocation=sum_allocation_day(SECTION))
    after = build_and_solve(_night_problem(0.05))
    for name in (
        "charge_ac_kwh",
        "discharge_ac_kwh",
        "soc_kwh",
        "emergency_floor_kwh",
        "physical_floor_kwh",
    ):
        assert np.array_equal(getattr(before, name), getattr(after, name)), name


def _lq(loss):
    return {**_q(1.0, 0.0, 0.0, 0.5), "loss_dc_kwh": loss}


def test_day_loss_sums_known_quarters_including_negative() -> None:  # AC-4
    section = {"quarters": {"10:00": _lq(0.3), "10:15": _lq(-0.1), "10:30": _lq(None)}}
    out = sum_allocation_day(section)
    assert out["loss_dc_kwh_measured"] == pytest.approx(0.2)
    assert out["loss_quarters_recorded"] == 2
    row = _row("2026-06-01", allocation=out)
    assert row.loss_dc_kwh_measured == pytest.approx(0.2)
    assert row.loss_quarters_recorded == 2
    back = decode_row(encode_row(row))
    assert back is not None and back.loss_quarters_recorded == 2


def test_day_without_known_loss_is_none_never_zero() -> None:  # AC-4
    out = sum_allocation_day({"quarters": {"10:00": _lq(None)}})
    assert out["loss_dc_kwh_measured"] is None
    assert out["loss_quarters_recorded"] is None
    assert sum_allocation_day(None)["loss_dc_kwh_measured"] is None


def test_old_row_without_loss_keys_loads_and_reencodes() -> None:  # AC-4
    stored = encode_row(_row("2026-06-01"))
    stored.pop("loss_dc_kwh_measured")
    stored.pop("loss_quarters_recorded")
    decoded = decode_row(stored)
    assert decoded is not None
    assert decoded.loss_dc_kwh_measured is None
    assert decoded.loss_quarters_recorded is None
    assert encode_row(decoded)["loss_dc_kwh_measured"] is None
    assert "loss_dc_kwh_measured" not in decoded.reasons
