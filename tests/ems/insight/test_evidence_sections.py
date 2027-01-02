"""Evidence sections of a closed quarter (invented data)."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from custom_components.alpha_ems_manager.const import (
    DISPATCH_LIMIT_EXPORT_SAFETY,
    DISPATCH_LIMIT_GRID_LIMIT,
    DISPATCH_LIMIT_HEADROOM,
    DISPATCH_LIMIT_MIN_SOC,
    DISPATCH_LIMIT_NONE,
)
from custom_components.alpha_ems_manager.diagnostics import _quarter_history_block
from custom_components.alpha_ems_manager.ems.insight.evidence_sections import (
    battery_discharged_during_ev,
    ev_discharge_quarters,
    execution_entry,
    history_entry,
    merge_allocation_quarter,
    merge_quarter,
    missing_history_rows,
    no_plan_history_entry,
    no_trace_history_entry,
    plan_entry,
    quarter_key,
    soc_cross_check,
)
from custom_components.alpha_ems_manager.ems.insight.ledger import LedgerSample
from custom_components.alpha_ems_manager.ems.insight.plan_execution import (
    PlanExecutionTrace,
    QuarterTrace,
)
from custom_components.alpha_ems_manager.ems.planner.committed import SequencedSample
from custom_components.alpha_ems_manager.ems_evidence_store import EmsEvidenceStore
from custom_components.alpha_ems_manager.ems_runner import ShadowRunner

T0 = datetime(2030, 1, 1, 10, 0, tzinfo=UTC)
NOW = datetime(2030, 1, 1, 12, 0, tzinfo=UTC)
ENTRY = "entry1"


def _trace(**kw: Any) -> QuarterTrace:
    base = {
        "slot_start": T0,
        "planned_battery_kwh": 0.5,
        "measured_battery_kwh": 0.45,
        "samples": 15,
        "commanded_battery_kw": 2.0,
        "measured_battery_kw": 1.8,
        "measured_grid_kw": 0.1,
        "first_response_s": 30.0,
    }
    base.update(kw)
    return QuarterTrace(**base)


def _sample(seq: int, slot: datetime = T0, source: str = "lp") -> SequencedSample:
    return SequencedSample(seq, LedgerSample(source, slot, 1.0, 0, 0, 0.5, 0))


def test_sample_returns_the_closed_trace_only_on_close() -> None:
    trace = PlanExecutionTrace()
    trace.plan(T0, 0.5)
    assert trace.sample(T0, 2000.0, 0.0) is None
    assert trace.sample(T0 + timedelta(minutes=5), 2000.0, 0.0) is None
    assert trace.sample(T0 + timedelta(minutes=5), None, None) is None
    closed = trace.sample(T0 + timedelta(minutes=15), 2000.0, 0.0)
    assert closed is not None and closed is trace.traces[-1]


def test_entries_are_labelled_and_hold_no_price() -> None:
    plan = plan_entry(_trace(), [_sample(3), _sample(4, T0 + timedelta(minutes=15))])
    assert plan["planned_battery_kwh"] == {"value": 0.5, "label": "model"}
    assert plan["sources"] == ["lp"] and plan["sequence"] == 3
    ex = execution_entry(_trace())
    assert ex["measured_battery_kwh"] == {"value": 0.45, "label": "measured"}
    assert ex["measured_grid_kw"]["label"] == "measured"
    assert ex["samples"] == 15
    text = json.dumps([plan, ex])
    assert "eur" not in text and "price" not in text


@pytest.mark.parametrize(
    ("planned", "measured", "written", "expected"),
    [
        (0.87, -0.15, True, "discharged_instead"),
        (0.87, -0.15, False, "discharged_instead"),
        (0.87, 0.05, True, "not_executed"),
        (0.87, 0.05, None, "not_executed"),
        (0.87, 0.05, False, "not_commanded"),
        (0.87, 0.0, False, "not_commanded"),
        (0.40, 0.20, True, None),
        (0.40, 0.10, True, None),
        (0.40, 0.20, False, None),
        (0.0, -0.2, True, None),
        (-0.5, 0.05, True, None),
        (None, 0.05, True, None),
        (0.87, None, True, None),
    ],
)
def test_execution_gap_reasons(planned, measured, written, expected) -> None:
    ex = execution_entry(
        _trace(
            planned_battery_kwh=planned,
            measured_battery_kwh=measured,
            command_written=written,
        )
    )
    assert ex["execution_gap"] == expected


def test_execution_gap_keeps_other_keys_and_survives_merge_quarter() -> None:
    base = execution_entry(_trace())
    gap = execution_entry(_trace(planned_battery_kwh=0.87, measured_battery_kwh=-0.15))
    assert set(gap) == set(base)
    assert base["execution_gap"] is None
    assert gap["measured_battery_kwh"] == {"value": -0.15, "label": "measured"}
    day = merge_quarter(None, "10:00", gap)
    day = merge_quarter(day, "10:15", base)
    assert day["quarters"]["10:00"]["execution_gap"] == "discharged_instead"
    assert json.loads(json.dumps(day)) == day


def test_quarter_without_samples_is_not_computed_never_zero() -> None:
    ex = execution_entry(
        _trace(
            measured_battery_kwh=None,
            measured_battery_kw=None,
            measured_grid_kw=None,
            samples=0,
        )
    )
    for k in ("measured_battery_kwh", "measured_battery_kw"):
        assert ex[k] == {"label": "not computed", "reason": "no_samples"}
    assert ex["measured_grid_kw"]["label"] == "not computed"
    assert ex["samples"] == 0


def test_merge_quarter_replaces_same_key() -> None:
    day = merge_quarter(None, "10:00", {"a": 1})
    day = merge_quarter(day, "10:15", {"a": 2})
    day = merge_quarter(day, "10:00", {"a": 3})
    assert day == {"quarters": {"10:00": {"a": 3}, "10:15": {"a": 2}}}


def test_quarter_key_uses_local_day() -> None:
    from zoneinfo import ZoneInfo

    t = _trace(slot_start=datetime(2030, 1, 1, 23, 15, tzinfo=UTC))
    assert quarter_key(t, ZoneInfo("Europe/Amsterdam")) == ("2030-01-02", "00:15")


def _runner(samples: list[SequencedSample]) -> ShadowRunner:
    runner = ShadowRunner()
    runner.committed_samples = samples
    return runner


async def test_runner_records_once_and_survives_restart(
    hass: Any, hass_storage: dict[str, Any]
) -> None:
    store = EmsEvidenceStore(hass, ENTRY, now=lambda: NOW)
    await store.async_load()
    coord = SimpleNamespace(evidence_store=store)
    runner = _runner([_sample(1)])
    for _ in range(2):  # a repeated quarter must not duplicate
        runner._record_closed_quarter(coord, _trace(), UTC)
    runner._record_closed_quarter(
        coord, _trace(slot_start=T0 + timedelta(minutes=15)), UTC
    )
    day = store.get_day("2030-01-01")
    assert set(day) == {"plans", "execution", "quarter_history"}
    assert list(day["plans"]["quarters"]) == ["10:00", "10:15"]
    assert runner.evidence_quarters_recorded == 3
    await store.async_flush()
    fresh = EmsEvidenceStore(hass, ENTRY, now=lambda: NOW)
    await fresh.async_load()
    assert fresh.get_day("2030-01-01") == day
    again = _runner([])
    again._record_closed_quarter(SimpleNamespace(evidence_store=fresh), _trace(), UTC)
    # the replaced plan entry now has no committed sample behind it
    plans = fresh.get_day("2030-01-01")["plans"]["quarters"]
    assert plans["10:00"]["sequence"] is None
    assert list(fresh.get_day("2030-01-01")["execution"]["quarters"]) == [
        "10:00",
        "10:15",
    ]


async def test_read_only_store_causes_no_write_and_no_error(
    hass: Any, hass_storage: dict[str, Any]
) -> None:
    key = f"alpha_ems_manager.{ENTRY}.ev.2030-01"
    hass_storage[key] = {
        "version": 99,
        "minor_version": 1,
        "key": key,
        "data": {"days": {}},
    }
    before = json.dumps(hass_storage[key], sort_keys=True)
    store = EmsEvidenceStore(hass, ENTRY, now=lambda: NOW)
    await store.async_load()
    runner = _runner([])
    runner._record_closed_quarter(SimpleNamespace(evidence_store=store), _trace(), UTC)
    await store.async_flush()
    assert store.get_day("2030-01-01") is None
    assert runner.evidence_sections_written == 0
    assert json.dumps(hass_storage[key], sort_keys=True) == before


@pytest.mark.parametrize("store", [None, object()])
def test_missing_or_broken_store_never_raises(store: Any) -> None:
    runner = _runner([])
    runner._record_closed_quarter(SimpleNamespace(evidence_store=store), _trace(), UTC)
    assert runner.evidence_sections_written == 0


HISTORY_FIELDS = {
    "quarter_start",
    "planned_action",
    "first_planned_action",
    "plan_solve_count",
    "lp_row_action",
    "lp_row_kwh",
    "planned_battery_kw",
    "planned_battery_kwh",
    "price",
    "export_price_eur_kwh",
    "market_price_eur_kwh",
    "grid_net_kwh",
    "grid_net_source",
    "grid_net_sample_mean_kwh",
    "grid_net_samples",
    "price_estimated",
    "price_estimated_reason",
    "measured_battery_kw",
    "measured_battery_kwh",
    "measured_source",
    "measured_reason",
    "source_entity_id",
    "last_value",
    "last_value_at",
    "counter_reason",
    "measured_coverage",
    "soc_start_pct",
    "soc_end_pct",
    "soc_delta_kwh",
    "soc_mismatch",
    "command_written",
    "steering",
    "battery_held",
    "value_eur",
    "held_value_eur_per_kwh",
    "meter_basis_diff_kwh",
    "meter_basis_diff_eur",
    "meter_basis_reason",
    "raw_battery_charge_kwh",
    "raw_battery_discharge_kwh",
    "raw_battery_command",
    "raw_battery_source",
    "counter_battery_charge_kwh",
    "counter_battery_discharge_kwh",
    "over_limit_samples",
    "over_limit_discharge_kwh",
    "over_limit_charge_kwh",
    "peak_w",
    "over_limit_reason",
    "ev_charger_kw",
    "ev_charger_kwh",
    "ev_charger_reason",
    "grid_export_target_kwh",
    "battery_kwh",
    "dispatch_limit_reason",
    "dispatch_pre_clamp_kw",
    "dispatch_path",
    "dispatch_fallback_reason",
    "direction_gate_on_planned_export",
}


def test_history_entry_has_every_field_and_unmeasured_is_null() -> None:
    row = history_entry(_trace(measured_battery_kwh=None, measured_battery_kw=None))
    assert set(row) == HISTORY_FIELDS
    assert row["quarter_start"] == "2030-01-01T10:00:00+00:00"
    assert row["measured_battery_kwh"] is None and row["price"] is None
    assert row["planned_action"] is None and row["command_written"] is None
    json.dumps(row, allow_nan=False)


def test_history_entry_planned_kw_is_kwh_over_a_quarter_hour() -> None:
    row = history_entry(
        _trace(
            planned_battery_kwh=-0.3,
            planned_action="discharge",
            price=0.21,
            soc_start_pct=50.0,
            soc_end_pct=47.0,
            command_written=True,
        )
    )
    assert row["planned_battery_kw"] == pytest.approx(-1.2)
    assert row["planned_battery_kwh"] == -0.3
    assert (row["planned_action"], row["price"], row["command_written"]) == (
        "discharge",
        0.21,
        True,
    )
    assert (row["soc_start_pct"], row["soc_end_pct"]) == (50.0, 47.0)


async def test_runner_writes_one_history_row_and_replaces_on_repeat(
    hass: Any, hass_storage: dict[str, Any]
) -> None:
    store = EmsEvidenceStore(hass, ENTRY, now=lambda: NOW)
    await store.async_load()
    coord = SimpleNamespace(evidence_store=store)
    runner = _runner([])
    runner._record_closed_quarter(coord, _trace(price=0.1), UTC)
    runner._record_closed_quarter(coord, _trace(price=0.2), UTC)
    quarters = store.get_day("2030-01-01")["quarter_history"]["quarters"]
    assert "10:00" in quarters and "10:15" not in quarters
    assert quarters["10:00"]["price"] == 0.2
    assert quarters["09:45"]["measured_reason"] == "no_trace"


async def test_runner_passes_the_configured_capacity_to_the_history_row(
    hass: Any, hass_storage: dict[str, Any]
) -> None:
    store = EmsEvidenceStore(hass, ENTRY, now=lambda: NOW)
    await store.async_load()
    config = SimpleNamespace(battery_capacity_kwh=22.8)
    coord = SimpleNamespace(evidence_store=store, config=config)
    trace = _trace(measured_battery_kwh=-1.12, soc_start_pct=70.4, soc_end_pct=60.0)
    _runner([])._record_closed_quarter(coord, trace, UTC)
    row = store.get_day("2030-01-01")["quarter_history"]["quarters"]["10:00"]
    assert row["soc_delta_kwh"] == pytest.approx(-2.371, abs=0.001)
    assert row["soc_mismatch"] is True


def test_soc_cross_check_flags_the_beta72_export_quarter() -> None:
    # -4.47 kW is -1.12 kWh; the SoC fell 70.4 -> 60 % on 22.8 kWh (-2.37 kWh)
    delta, mismatch = soc_cross_check(-1.12, 70.4, 60.0, 22.8)
    assert delta == pytest.approx(-2.371, abs=0.001)
    assert mismatch is True


def test_soc_cross_check_accepts_conversion_loss() -> None:
    # 2.0 kWh AC against 2.37 kWh DC: within the 35 % fraction
    delta, mismatch = soc_cross_check(-2.0, 70.4, 60.0, 22.8)
    assert delta is not None
    assert mismatch is False


def test_soc_cross_check_floor_covers_small_deltas() -> None:
    assert soc_cross_check(0.25, 50.0, 50.0, 10.0) == (0.0, False)
    assert soc_cross_check(0.31, 50.0, 50.0, 10.0) == (0.0, True)


@pytest.mark.parametrize(
    "args",
    [
        (None, 70.0, 60.0, 22.8),
        (-1.0, None, 60.0, 22.8),
        (-1.0, 70.0, None, 22.8),
        (-1.0, 70.0, 60.0, None),
        (-1.0, 70.0, 60.0, 0.0),
        (-1.0, 70.0, 60.0, -5.0),
    ],
)
def test_soc_cross_check_missing_input_is_none_never_a_mismatch(args) -> None:
    assert soc_cross_check(*args) == (None, None)


def test_history_entry_carries_cross_check_and_never_changes_the_value() -> None:
    trace = _trace(
        measured_battery_kwh=-1.12,
        soc_start_pct=70.4,
        soc_end_pct=60.0,
        measured_reason=None,
        measured_coverage=1.0,
    )
    row = history_entry(trace, 22.8)
    assert row["soc_mismatch"] is True
    assert row["measured_battery_kwh"] == -1.12
    assert row["measured_coverage"] == 1.0
    no_capacity = history_entry(trace)
    assert no_capacity["soc_delta_kwh"] is None
    assert no_capacity["soc_mismatch"] is None


def test_history_entry_unmeasured_quarter_has_reason_and_no_mismatch() -> None:
    trace = _trace(
        measured_battery_kwh=None,
        measured_battery_kw=None,
        soc_start_pct=70.0,
        soc_end_pct=60.0,
        measured_reason="low_coverage",
        measured_coverage=0.2,
    )
    row = history_entry(trace, 22.8)
    assert row["measured_reason"] == "low_coverage"
    assert row["soc_mismatch"] is None
    entry = execution_entry(trace)
    assert entry["measured_battery_kwh"]["reason"] == "low_coverage"


@pytest.mark.parametrize(
    "measured",
    [
        {"measured_source": "integrated", "measured_coverage": 0.95},
        {
            "measured_battery_kwh": None,
            "measured_battery_kw": None,
            "measured_reason": "low_coverage",
            "measured_coverage": 0.4,
        },
        {
            "measured_battery_kwh": None,
            "measured_battery_kw": None,
            "measured_reason": "no_meter",
        },
    ],
)
def test_history_row_serialises_without_nan(measured) -> None:
    trace = _trace(soc_start_pct=50.0, soc_end_pct=52.0, **measured)
    row = history_entry(trace, 10.0)
    assert set(row) == HISTORY_FIELDS
    assert json.loads(json.dumps(row, allow_nan=False)) == row
    for key in ("measured_source", "measured_reason", "measured_coverage"):
        assert row[key] == getattr(trace, key)


def test_history_entry_null_measured_always_has_reason() -> None:
    row = history_entry(_trace(measured_battery_kwh=None, measured_reason=None))
    assert row["measured_battery_kwh"] is None
    assert row["measured_reason"] == "no_samples"
    kept = history_entry(_trace(measured_battery_kwh=None, measured_reason="x"))
    assert kept["measured_reason"] == "x"
    assert history_entry(_trace())["measured_reason"] is None


def test_missing_history_rows_fill_full_day_and_keep_existing() -> None:
    existing = {"quarters": {"10:00": {"keep": 1}, "10:15": {"keep": 2}}}
    rows = missing_history_rows(existing, "2030-01-01", UTC)
    assert len(rows) == 94 and "10:00" not in rows and "10:15" not in rows
    assert all(
        r["measured_battery_kwh"] is None and r["measured_reason"] == "no_trace"
        for r in rows.values()
    )
    early = missing_history_rows(None, "2030-01-01", UTC, before=T0)
    assert len(early) == 40 and max(early) == "09:45"


async def test_runner_fills_gaps_to_96_rows_without_overwrite(
    hass: Any, hass_storage: dict[str, Any]
) -> None:
    store = EmsEvidenceStore(hass, ENTRY, now=lambda: NOW)
    await store.async_load()
    coord = SimpleNamespace(evidence_store=store)
    runner = _runner([_sample(1)])
    midnight = datetime(2030, 1, 1, tzinfo=UTC)
    for i in (0, 1, 3):  # 00:30 missing
        runner._record_closed_quarter(
            coord, _trace(slot_start=midnight + timedelta(minutes=15 * i)), UTC
        )
    # next day's first quarter closes the previous day
    runner._record_closed_quarter(
        coord, _trace(slot_start=midnight + timedelta(days=1)), UTC
    )
    rows = store.get_day("2030-01-01")["quarter_history"]["quarters"]
    assert len(rows) == 96
    assert rows["00:30"]["measured_reason"] == "no_trace"
    assert rows["00:30"]["measured_battery_kwh"] is None
    assert rows["00:45"]["measured_battery_kwh"] == 0.45  # existing row kept
    assert all(
        r["measured_reason"] for r in rows.values() if r["measured_battery_kwh"] is None
    )
    assert runner.evidence_quarters_filled == 93
    again = runner.evidence_quarters_filled
    runner._record_closed_quarter(
        coord, _trace(slot_start=midnight + timedelta(days=1, minutes=15)), UTC
    )
    assert runner.evidence_quarters_filled == again


# --- #3559 / #3560: steering, battery_held, value_eur, held value ----------


def test_value_eur_is_minus_measured_kwh_times_price() -> None:
    discharge = history_entry(_trace(measured_battery_kwh=-0.5, price=0.2))
    assert discharge["value_eur"] == pytest.approx(0.1)  # delivered: positive
    charge = history_entry(_trace(measured_battery_kwh=0.5, price=0.2))
    assert charge["value_eur"] == pytest.approx(-0.1)
    zero = history_entry(_trace(measured_battery_kwh=0.0, price=0.2))
    assert zero["value_eur"] == 0.0 and str(zero["value_eur"]) == "0.0"


@pytest.mark.parametrize(
    ("kwh", "price"), [(None, 0.2), (-0.5, None), (None, None), (float("nan"), 0.2)]
)
def test_value_eur_is_none_when_an_input_is_missing(kwh, price) -> None:
    row = history_entry(_trace(measured_battery_kwh=kwh, price=price))
    assert row["value_eur"] is None
    if kwh is None:
        assert row["measured_reason"] == "no_samples"  # unchanged


def test_held_value_and_steering_are_copied_from_the_trace() -> None:
    row = history_entry(
        _trace(hold_value_eur_kwh=0.07, steering="own_mode", battery_held=True)
    )
    assert row["held_value_eur_per_kwh"] == 0.07
    assert row["steering"] == "own_mode" and row["battery_held"] is True
    bare = history_entry(_trace())
    assert bare["held_value_eur_per_kwh"] is None
    assert bare["steering"] is None and bare["battery_held"] is None


def test_no_trace_entry_has_the_new_keys_and_never_hold() -> None:
    row = no_trace_history_entry(T0)
    assert set(row) == HISTORY_FIELDS
    assert row["steering"] is None and row["battery_held"] is None
    assert row["value_eur"] is None and row["held_value_eur_per_kwh"] is None
    noted = no_trace_history_entry(T0, "recovery_gate", False)
    assert noted["steering"] == "recovery_gate" and noted["battery_held"] is False
    assert noted["planned_action"] is None


def test_missing_history_rows_pass_the_noted_steering_through() -> None:
    noted = {T0: ("own_mode", True)}
    rows = missing_history_rows(
        None, "2030-01-01", UTC, steering_of=lambda s: noted.get(s, (None, None))
    )
    assert rows["10:00"]["steering"] == "own_mode"
    assert rows["10:00"]["battery_held"] is True
    assert rows["10:15"]["steering"] is None


async def test_stored_row_carries_the_new_fields(
    hass: Any, hass_storage: dict[str, Any]
) -> None:
    """The runner's record path stores value, held value and steering."""
    store = EmsEvidenceStore(hass, ENTRY, now=lambda: NOW)
    await store.async_load()
    runner = _runner([_sample(1)])
    runner.plan_execution.note_steering(T0, "own_mode", True)
    runner.plan_execution.note_steering(
        T0 - timedelta(minutes=15), "recovery_gate", False
    )
    runner._record_closed_quarter(
        SimpleNamespace(evidence_store=store),
        _trace(
            measured_battery_kwh=-0.4,
            price=0.25,
            hold_value_eur_kwh=0.05,
            steering="own_mode",
            battery_held=True,
            planned_action="native",
        ),
        UTC,
    )
    row = store.get_day("2030-01-01")["quarter_history"]["quarters"]["10:00"]
    assert row["value_eur"] == pytest.approx(0.1)
    assert row["held_value_eur_per_kwh"] == 0.05
    assert row["steering"] == "own_mode" and row["battery_held"] is True
    assert row["planned_action"] == "native"
    quarters = store.get_day("2030-01-01")["quarter_history"]["quarters"]
    gap = quarters["09:45"]
    assert gap["measured_reason"] == "no_trace"
    assert gap["steering"] == "recovery_gate" and gap["battery_held"] is False
    assert gap["planned_action"] is None
    assert quarters["08:00"]["steering"] is None


def test_older_rows_without_the_new_keys_still_render() -> None:
    """A stored row from before these fields is plain data: readers use get."""
    old = dict.fromkeys(HISTORY_FIELDS - {"steering", "battery_held"})
    assert old.get("steering") is None and old.get("value_eur") is None
    merged = merge_quarter(
        {"quarters": {"10:00": old}}, "10:15", history_entry(_trace())
    )
    assert set(merged["quarters"]) == {"10:00", "10:15"}
    json.dumps(merged, allow_nan=False)


def test_history_entry_carries_the_meter_basis_diff_and_its_price() -> None:
    row = history_entry(_trace(price=0.25), None, (0.00625, None))
    assert row["meter_basis_diff_kwh"] == 0.00625
    assert row["meter_basis_diff_eur"] == pytest.approx(0.0015625)
    assert row["meter_basis_reason"] is None
    unpriced = history_entry(_trace(), None, (0.00625, None))
    assert unpriced["meter_basis_diff_kwh"] == 0.00625
    assert unpriced["meter_basis_diff_eur"] is None


def test_history_entry_without_a_diff_is_none_with_reason_never_zero() -> None:
    row = history_entry(_trace(price=0.25), None, (None, "no_alt_source"))
    assert row["meter_basis_diff_kwh"] is None
    assert row["meter_basis_diff_eur"] is None
    assert row["meter_basis_reason"] == "no_alt_source"
    plain = history_entry(_trace(price=0.25))
    assert plain["meter_basis_diff_kwh"] is None


def test_no_trace_row_carries_none_for_the_meter_basis() -> None:
    row = no_trace_history_entry(T0)
    assert row["meter_basis_diff_kwh"] is None
    assert row["meter_basis_diff_eur"] is None
    assert row["meter_basis_reason"] == "no_trace"


def test_raw_flow_fields_carry_unfloored_energy_and_none_without_it() -> None:
    row = history_entry(_trace(command_written=True), raw_flow=(0.0125, 0.0))
    assert row["raw_battery_charge_kwh"] == 0.0125
    assert row["raw_battery_discharge_kwh"] == 0.0
    assert row["raw_battery_command"] is True
    # Low coverage / no meter: None, never 0.
    row = history_entry(_trace(command_written=True), raw_flow=None)
    assert row["raw_battery_charge_kwh"] is None
    assert row["raw_battery_discharge_kwh"] is None
    assert row["raw_battery_command"] is None
    gap = no_trace_history_entry(T0)
    assert gap["raw_battery_charge_kwh"] is None
    assert gap["raw_battery_command"] is None


@pytest.mark.parametrize(
    ("action", "planned", "written", "expected"),
    [
        ("charge", 0.5, True, True),
        ("discharge", -0.3, True, True),
        ("hold", 0.0, False, False),
        ("hold", 0.5, True, False),
        ("native", 0.5, True, False),
        ("self_consume", 0.001, True, False),
        ("self_consume", 0.0, False, False),
        ("charge", 0.5, False, False),
    ],
)
def test_raw_battery_command_flag(action, planned, written, expected) -> None:
    trace = _trace(
        planned_action=action, planned_battery_kwh=planned, command_written=written
    )
    row = history_entry(trace, raw_flow=(0.0, 0.0))
    assert row["raw_battery_command"] is expected


def _hold(**kw: Any) -> QuarterTrace:
    base = {
        "planned_action": "hold",
        "planned_battery_kwh": 0.0,
        "measured_battery_kwh": -0.15,
        "command_written": False,
        "hold_active": False,
        "reserve_pct": 10.0,
        "soc_start_pct": 50.0,
        "soc_end_pct": 48.0,
    }
    base.update(kw)
    return _trace(**base)


@pytest.mark.parametrize(
    ("kw", "expected"),
    [
        ({}, "hold_leak"),
        ({"measured_battery_kwh": -0.1}, None),
        ({"measured_battery_kwh": -0.05}, None),
        ({"measured_battery_kwh": 0.2}, None),
        ({"hold_active": True}, None),
        ({"hold_active": None}, None),
        ({"command_written": True}, None),
        ({"command_written": None}, None),
        ({"reserve_pct": None}, None),
        ({"soc_end_pct": 11.0}, None),
        ({"planned_action": "lp"}, None),
    ],
)
def test_execution_gap_hold_leak_matches_predicate(kw, expected) -> None:
    from custom_components.alpha_ems_manager.ems.insight.plan_execution import (
        hold_leak_kwh,
    )

    trace = _hold(**kw)
    got = execution_entry(trace)["execution_gap"]
    assert got == expected
    assert (got == "hold_leak") == (
        hold_leak_kwh(trace.planned_action, trace) is not None
    )


@pytest.mark.parametrize(
    ("kw", "gap", "excluded", "adjustment"),
    [
        # AC-1: all of the loss is over-limit energy, so no hold leak.
        (
            {"measured_battery_kwh": -0.12, "over_limit_discharge_kwh": 0.12},
            None,
            0.12,
            "applied",
        ),
        # AC-2: still a leak after the exclusion.
        (
            {"measured_battery_kwh": -0.3, "over_limit_discharge_kwh": 0.05},
            "hold_leak",
            0.05,
            "applied",
        ),
        (
            {"measured_battery_kwh": -0.3, "measured_source": "counter"},
            "hold_leak",
            0.0,
            "counter_basis",
        ),
        ({"measured_battery_kwh": -0.3}, "hold_leak", 0.0, "no_over_limit_data"),
        ({"planned_action": "lp"}, None, None, None),
    ],
)
def test_execution_entry_reports_the_excluded_hold_energy(
    kw, gap, excluded, adjustment
) -> None:
    base = {"measured_source": "integrated"}
    base.update(kw)
    row = execution_entry(_hold(**base))
    assert row["execution_gap"] == gap
    assert row["hold_leak_kwh_excluded"] == excluded
    assert row["hold_leak_adjustment"] == adjustment


def test_charge_codes_unchanged_next_to_hold_leak() -> None:
    charge = _hold(
        planned_action="lp", planned_battery_kwh=0.87, measured_battery_kwh=-0.15
    )
    assert execution_entry(charge)["execution_gap"] == "discharged_instead"


_SRC = {
    "source_entity_id": "sensor.battery_power_placeholder",
    "last_value": -1234.0,
    "last_value_at": T0 + timedelta(minutes=20),
}


@pytest.mark.parametrize("reason", ["low_coverage", "no_samples"])
def test_unmeasured_quarter_names_the_source_sensor_and_last_value(reason) -> None:
    trace = _trace(
        measured_battery_kwh=None,
        measured_battery_kw=None,
        measured_reason=reason,
        **_SRC,
    )
    row = history_entry(trace)
    assert row["measured_reason"] == reason
    assert row["source_entity_id"] == "sensor.battery_power_placeholder"
    assert row["last_value"] == -1234.0
    assert row["last_value_at"] == (T0 + timedelta(minutes=20)).isoformat()


def test_no_samples_default_reason_also_names_the_source() -> None:
    row = history_entry(_trace(measured_battery_kwh=None, measured_reason=None, **_SRC))
    assert row["measured_reason"] == "no_samples"
    assert row["source_entity_id"] == "sensor.battery_power_placeholder"


def test_measured_quarter_carries_the_source_keys_as_none() -> None:
    row = history_entry(_trace(measured_reason=None, **_SRC))
    assert row["measured_reason"] is None
    assert row["source_entity_id"] is None
    assert row["last_value"] is None and row["last_value_at"] is None


def test_unmeasured_quarter_without_source_info_is_none_not_invented() -> None:
    row = history_entry(_trace(measured_battery_kwh=None, measured_reason="no_meter"))
    assert row["source_entity_id"] is None and row["last_value"] is None
    assert row["last_value_at"] is None
    gap = no_trace_history_entry(T0)
    assert gap["source_entity_id"] is None and gap["last_value_at"] is None


OVER_LIMIT_KEYS = {
    "over_limit_samples",
    "over_limit_discharge_kwh",
    "over_limit_charge_kwh",
    "peak_w",
    "over_limit_reason",
}


def test_execution_entry_carries_over_limit_fields_and_hold_source() -> None:
    row = execution_entry(
        _trace(
            planned_action="hold",
            measured_source="counter",
            over_limit_samples=2,
            over_limit_discharge_kwh=0.0124,
            over_limit_charge_kwh=0.0,
            peak_w=11150.0,
            over_limit_reason=None,
        )
    )
    assert row["measured_source"] == "counter"
    assert row["over_limit_samples"] == 2
    assert row["over_limit_discharge_kwh"] == 0.0124
    assert row["over_limit_charge_kwh"] == 0.0
    assert row["peak_w"] == 11150.0
    assert row["over_limit_reason"] is None
    json.dumps(row, allow_nan=False)


def test_unknown_over_limit_is_null_with_reason_never_zero() -> None:
    trace = _trace(over_limit_reason="raw_coverage_low")
    for row in (execution_entry(trace), history_entry(trace)):
        assert row["over_limit_reason"] == "raw_coverage_low"
        for key in OVER_LIMIT_KEYS - {"over_limit_reason"}:
            assert row[key] is None


def test_history_entry_carries_the_over_limit_fields() -> None:
    row = history_entry(
        _trace(over_limit_samples=1, over_limit_discharge_kwh=0.1, peak_w=11150.0)
    )
    assert set(row) >= OVER_LIMIT_KEYS
    assert row["over_limit_samples"] == 1 and row["peak_w"] == 11150.0


def test_history_entry_stores_charger_power_when_sampled() -> None:
    row = history_entry(_trace(ev_charger_kw=7.0, ev_charger_kwh=1.75))
    assert row["ev_charger_kw"] == 7.0
    assert row["ev_charger_kwh"] == 1.75
    assert row["ev_charger_reason"] is None


def test_history_entry_without_charger_samples_is_null_with_reason_never_zero() -> None:
    row = history_entry(_trace())
    assert row["ev_charger_kw"] is None and row["ev_charger_kwh"] is None
    assert row["ev_charger_reason"]
    gap = no_trace_history_entry(T0)
    assert gap["ev_charger_kw"] is None and gap["ev_charger_kwh"] is None
    assert gap["ev_charger_reason"]


def test_real_trace_close_feeds_history_entry_and_helper() -> None:
    from datetime import timedelta

    from custom_components.alpha_ems_manager.ems.insight.plan_execution import (
        PlanExecutionTrace,
    )

    tracker = PlanExecutionTrace()
    tracker.plan(T0, -0.5)
    for m in range(15):
        now = T0 + timedelta(minutes=m)
        tracker.ev_sample(now, 7.0 if m % 2 else 5.0)
        tracker.sample(now, 0.0, 2000.0)
    # A reading of the next quarter before the sample that closes this one.
    tracker.ev_sample(T0 + timedelta(minutes=15), 11.0)
    closed = tracker.sample(T0 + timedelta(minutes=15), 0.0, 2000.0)
    assert closed is not None
    assert closed.ev_charger_kw == pytest.approx(6.0, abs=0.1)
    assert closed.ev_charger_kwh == pytest.approx(closed.ev_charger_kw * 0.25)
    row = history_entry(replace(closed, measured_battery_kwh=-0.5))
    assert row["ev_charger_reason"] is None
    assert battery_discharged_during_ev(row)
    clean = history_entry(replace(closed, measured_battery_kwh=0.1))
    assert not battery_discharged_during_ev(clean)
    assert ev_discharge_quarters([row, clean]) == [row["quarter_start"]]


def test_unsampled_quarter_of_real_tracker_has_reason() -> None:
    from datetime import timedelta

    from custom_components.alpha_ems_manager.ems.insight.plan_execution import (
        PlanExecutionTrace,
    )

    tracker = PlanExecutionTrace()
    tracker.plan(T0, 0.1)
    tracker.ev_sample(T0, None)
    tracker.sample(T0, 1000.0, 0.0)
    closed = tracker.sample(T0 + timedelta(minutes=15), 1000.0, 0.0)
    row = history_entry(closed)
    assert row["ev_charger_kw"] is None and row["ev_charger_kwh"] is None
    assert row["ev_charger_reason"] == "no_samples"


@pytest.mark.parametrize(
    "row",
    [
        {},
        {"quarter_start": "x", "measured_battery_kwh": -1.0},
        {"ev_charger_kw": None, "measured_battery_kwh": -1.0},
        {"ev_charger_kw": 7.0, "measured_battery_kwh": None},
        {"ev_charger_kw": 7.0, "measured_battery_kwh": 0.0},
        {"ev_charger_kw": 0.0, "measured_battery_kwh": -1.0},
    ],
)
def test_helper_passes_clean_and_old_format_rows(row) -> None:
    assert battery_discharged_during_ev(row) is False


def test_history_entry_new_price_fields_default_to_none() -> None:
    row = history_entry(_trace(measured_grid_kw=None))
    for key in (
        "export_price_eur_kwh",
        "market_price_eur_kwh",
        "grid_net_kwh",
        "price_estimated",
        "price_estimated_reason",
    ):
        assert row[key] is None


def test_history_entry_grid_net_kwh_is_a_quarter_of_the_net_mean() -> None:
    assert history_entry(_trace(measured_grid_kw=2.0))["grid_net_kwh"] == 0.5
    assert history_entry(_trace(measured_grid_kw=-1.2))["grid_net_kwh"] == -0.3


def test_history_entry_stores_the_prices_tuple() -> None:
    row = history_entry(_trace(), prices=(-0.01, -0.05, 1, None))
    assert row["export_price_eur_kwh"] == -0.01
    assert row["market_price_eur_kwh"] == -0.05
    assert row["price_estimated"] == 1 and row["price_estimated_reason"] is None
    row = history_entry(_trace(), prices=(None, None, None, "no_flag"))
    assert row["price_estimated"] is None
    assert row["price_estimated_reason"] == "no_flag"


def test_no_plan_entry_carries_power_and_steering_and_is_kept() -> None:
    row = no_plan_history_entry(T0, 3.5, "own_mode", True)
    assert set(row) == HISTORY_FIELDS
    assert row["measured_reason"] == "no_plan"
    assert row["planned_action"] is None
    assert row["measured_battery_kw"] == 3.5
    assert row["steering"] == "own_mode" and row["battery_held"] is True
    assert no_plan_history_entry(T0, None)["measured_battery_kw"] is None
    assert no_trace_history_entry(T0)["measured_reason"] == "no_trace"
    local = T0.astimezone(UTC)
    existing = {"quarters": {local.strftime("%H:%M"): row}}
    rows = missing_history_rows(existing, local.date().isoformat(), UTC)
    assert local.strftime("%H:%M") not in rows


def _closed(tracker: PlanExecutionTrace) -> QuarterTrace:
    tracker.sample(T0, 2000.0, 0.0)
    closed = tracker.sample(T0 + timedelta(minutes=15), 2000.0, 0.0)
    assert closed is not None
    return closed


def test_clamped_quarter_row_names_the_last_dispatch_limit() -> None:
    tracker = PlanExecutionTrace()
    tracker.plan(T0, -0.5, grid_export_target_kwh=2.1, row_battery_kwh=-2.5)
    tracker.note_dispatch(T0, DISPATCH_LIMIT_EXPORT_SAFETY, -9.2)
    tracker.note_dispatch(T0 + timedelta(minutes=1), DISPATCH_LIMIT_GRID_LIMIT, -8.0)
    # a later unclamped tick keeps the last clamp of the quarter
    tracker.note_dispatch(T0 + timedelta(minutes=2), DISPATCH_LIMIT_NONE, -3.0)
    row = history_entry(_closed(tracker))
    assert row["grid_export_target_kwh"] == 2.1
    assert row["battery_kwh"] == -2.5
    assert row["dispatch_limit_reason"] == DISPATCH_LIMIT_GRID_LIMIT
    assert row["dispatch_pre_clamp_kw"] == -8.0
    json.dumps(row, allow_nan=False)


def test_unclamped_quarter_row_has_a_null_reason() -> None:
    tracker = PlanExecutionTrace()
    tracker.plan(T0, 0.5, grid_export_target_kwh=0.0, row_battery_kwh=0.5)
    tracker.note_dispatch(T0, DISPATCH_LIMIT_NONE, 1.0)
    row = history_entry(_closed(tracker))
    assert row["dispatch_limit_reason"] is None
    assert row["dispatch_pre_clamp_kw"] is None
    assert row["battery_kwh"] == 0.5


def test_non_finite_pre_clamp_value_is_dropped() -> None:
    tracker = PlanExecutionTrace()
    tracker.plan(T0, 0.5)
    tracker.note_dispatch(T0, DISPATCH_LIMIT_MIN_SOC, float("nan"))
    row = history_entry(_closed(tracker))
    assert row["dispatch_limit_reason"] == DISPATCH_LIMIT_MIN_SOC
    assert row["dispatch_pre_clamp_kw"] is None
    json.dumps(row, allow_nan=False)


async def test_old_format_row_without_the_keys_still_loads(
    hass: Any, hass_storage: dict[str, Any]
) -> None:
    store = EmsEvidenceStore(hass, ENTRY, now=lambda: NOW)
    await store.async_load()
    old = history_entry(_trace())
    for key in (
        "grid_export_target_kwh",
        "battery_kwh",
        "dispatch_limit_reason",
        "dispatch_pre_clamp_kw",
        "dispatch_path",
        "dispatch_fallback_reason",
        "direction_gate_on_planned_export",
    ):
        del old[key]
    new = history_entry(
        _trace(
            slot_start=T0 + timedelta(minutes=15),
            grid_export_target_kwh=1.0,
            row_battery_kwh=-1.2,
            dispatch_limit_reason=DISPATCH_LIMIT_HEADROOM,
            dispatch_pre_clamp_kw=-6.0,
        )
    )
    store.merge_section(
        "2030-01-01", "quarter_history", merge_quarter(None, "10:00", old)
    )
    store.merge_section(
        "2030-01-01",
        "quarter_history",
        merge_quarter(store.get_day("2030-01-01")["quarter_history"], "10:15", new),
    )
    await store.async_flush()
    fresh = EmsEvidenceStore(hass, ENTRY, now=lambda: NOW)
    await fresh.async_load()
    rows = fresh.recent_quarter_history(96)
    assert "dispatch_limit_reason" not in rows[0]
    assert rows[0].get("dispatch_limit_reason") is None
    assert rows[1]["dispatch_limit_reason"] == DISPATCH_LIMIT_HEADROOM
    block = _quarter_history_block(SimpleNamespace(evidence_store=fresh))
    assert len(block["quarters"]) == 2
    assert len(json.dumps(block)) < 20_000


def test_history_entry_p1_integral_wins_and_keeps_the_mean() -> None:
    """AC-1, AC-3, AC-5: a spike makes the sample mean differ from the integral."""
    row = history_entry(
        _trace(measured_grid_kw=2.0, grid_samples=15), grid_p1_net_kwh=0.047
    )
    assert row["grid_net_kwh"] == 0.047
    assert row["grid_net_source"] == "p1_integral"
    assert row["grid_net_sample_mean_kwh"] == 0.5
    assert row["grid_net_samples"] == 15


def test_history_entry_falls_back_to_the_sample_mean() -> None:
    """AC-2, AC-7: no P1 value (low coverage or not closed yet) never raises."""
    row = history_entry(_trace(measured_grid_kw=2.0), grid_p1_net_kwh=None)
    assert row["grid_net_kwh"] == 0.5
    assert row["grid_net_source"] == "sample_mean"
    late = history_entry(_trace(measured_grid_kw=2.0), grid_p1_net_kwh=-0.1)
    assert late["grid_net_kwh"] == -0.1
    assert late["grid_net_source"] == "p1_integral"


def test_history_entry_without_any_grid_value_and_keys_in_every_row() -> None:
    """AC-2, AC-3: both unknown gives None; every row type carries the keys."""
    from custom_components.alpha_ems_manager.ems.insight.evidence_sections import (
        no_plan_history_entry,
        no_trace_history_entry,
    )

    rows = [
        history_entry(_trace(measured_grid_kw=None)),
        no_trace_history_entry(T0),
        no_plan_history_entry(T0, None),
    ]
    for row in rows:
        assert row["grid_net_kwh"] is None
        for key in ("grid_net_source", "grid_net_sample_mean_kwh", "grid_net_samples"):
            assert key in row and row[key] is None


def test_battery_allocation_section_name_and_merge_quarter() -> None:
    from custom_components.alpha_ems_manager.ems.insight.evidence_sections import (
        SECTION_BATTERY_ALLOCATION,
    )

    assert SECTION_BATTERY_ALLOCATION == "battery_allocation"
    merged = merge_quarter(None, "10:15", {"a": 1})
    merged = merge_quarter(merged, "10:00", {"a": 2})
    assert list(merged["quarters"]) == ["10:00", "10:15"]


def test_merge_allocation_quarter_keeps_register_figures_both_orders() -> None:
    from custom_components.alpha_ems_manager.ems.insight.evidence_sections import (
        merge_allocation_quarter,
    )

    real = {
        "grid_charge_kwh": 1.0,
        "pv_charge_kwh": 0.5,
        "battery_to_grid_kwh": None,
        "battery_to_house_kwh": None,
        "reason": None,
    }
    only = {
        "grid_charge_kwh": None,
        "pv_charge_kwh": None,
        "battery_to_grid_kwh": None,
        "battery_to_house_kwh": None,
        "reason": "not_fed",
    }
    # a reason-only record never replaces a real one
    kept = merge_allocation_quarter(
        merge_allocation_quarter(None, "10:00", real), "10:00", only
    )
    assert kept["quarters"]["10:00"] == real
    # a real record replaces a reason-only one
    swapped = merge_allocation_quarter(
        merge_allocation_quarter(None, "10:00", only), "10:00", real
    )
    assert swapped["quarters"]["10:00"] == real
    # reason-only over reason-only replaces; other quarters are kept and sorted
    again = merge_allocation_quarter(swapped, "09:45", only)
    assert list(again["quarters"]) == ["09:45", "10:00"]
    assert merge_allocation_quarter(None, "10:00", only)["quarters"]["10:00"] == only


def test_history_entry_carries_first_action_and_solve_count() -> None:
    row = history_entry(
        _trace(planned_action="hold", first_planned_action="charge", plan_solve_count=2)
    )
    assert row["planned_action"] == "hold"
    assert row["first_planned_action"] == "charge"
    assert row["plan_solve_count"] == 2


def test_history_entry_without_a_record_has_null_first_action_and_count() -> None:
    row = history_entry(_trace())
    assert row["first_planned_action"] is None
    assert row["plan_solve_count"] is None


def test_history_entry_carries_the_lp_row_fields_real_and_default() -> None:
    row = history_entry(_trace(lp_row_action="self_consume", lp_row_kwh=-0.4))
    assert row["lp_row_action"] == "self_consume"
    assert row["lp_row_kwh"] == -0.4
    plain = history_entry(_trace())
    assert plain["lp_row_action"] is None
    assert plain["lp_row_kwh"] is None


def _alloc(reason, grid=None):
    return {
        "grid_charge_kwh": grid,
        "pv_charge_kwh": None,
        "battery_to_grid_kwh": None,
        "battery_to_house_kwh": None,
        "reason": reason,
    }


def test_merge_allocation_new_record_replaces_reasonless_legacy_entry() -> None:
    existing = {"quarters": {"10:00": _alloc(None)}}
    merged = merge_allocation_quarter(existing, "10:00", _alloc("unknown_flow"))
    assert merged["quarters"]["10:00"]["reason"] == "unknown_flow"


def test_merge_allocation_never_drops_a_reason() -> None:
    cases = [
        (_alloc("a", grid=1.0), _alloc("b")),  # figures kept, reason-only ignored
        (_alloc("a"), _alloc("b")),
        (_alloc("a"), _alloc("b", grid=2.0)),
        (_alloc(None), _alloc("b")),
    ]
    for old, new in cases:
        merged = merge_allocation_quarter({"quarters": {"10:00": old}}, "10:00", new)
        if old["reason"] or new["reason"]:
            assert merged["quarters"]["10:00"]["reason"], (old, new)
    kept = merge_allocation_quarter(
        {"quarters": {"10:00": _alloc("a", grid=1.0)}}, "10:00", _alloc("b")
    )
    assert kept["quarters"]["10:00"]["reason"] == "a"


def _loss_entry(loss, reason, grid=None):
    return {**_alloc(reason, grid=grid), "loss_dc_kwh": loss}


def test_ensure_reason_adds_reason_missing_when_loss_and_reason_unknown() -> None:
    from custom_components.alpha_ems_manager.ems.insight import (
        battery_flow_allocation as bfa,
    )

    REASON_MISSING, ensure_reason = bfa.REASON_MISSING, bfa.ensure_reason

    bare = _loss_entry(None, None)
    assert ensure_reason(bare)["reason"] == REASON_MISSING == "reason_missing"
    assert bare["reason"] is None  # input is not mutated
    assert ensure_reason(_loss_entry(None, "  "))["reason"] == "reason_missing"
    assert ensure_reason(_loss_entry(float("nan"), ""))["reason"] == "reason_missing"
    no_key = {"grid_charge_kwh": 1.0}  # pre-loss record: left to the reader
    assert ensure_reason(no_key) is no_key
    for same in (_loss_entry(0.2, None), _loss_entry(None, "unknown_flow")):
        assert ensure_reason(same) is same


def test_merge_allocation_never_stores_unknown_loss_without_reason() -> None:
    for entry in (
        _loss_entry(None, None, grid=1.0),  # metered record, reason lost
        _loss_entry(None, "", grid=None),  # reason-only / charge_only record
        {**_alloc(None), "loss_dc_kwh": None},  # unknown_flow, reason cleared
    ):
        stored = merge_allocation_quarter(None, "10:00", entry)["quarters"]["10:00"]
        assert stored["reason"] == "reason_missing", entry
    # a reasonless reason-only record still never replaces a figured record
    figured = _loss_entry(0.1, None, grid=1.0)
    kept = merge_allocation_quarter(
        {"quarters": {"10:00": figured}}, "10:00", _loss_entry(None, None)
    )
    assert kept["quarters"]["10:00"] == figured


_COUNTER_KEYS = ("counter_battery_charge_kwh", "counter_battery_discharge_kwh")


def test_raw_battery_source_meter_has_no_counter_fields() -> None:
    row = history_entry(_trace(), raw_flow=(0.0125, 0.0), counter_fill=(0.3, 0.1))
    assert row["raw_battery_source"] == "meter"
    assert row["raw_battery_charge_kwh"] == 0.0125
    assert [row[k] for k in _COUNTER_KEYS] == [None, None]


def test_raw_battery_source_counter_delta_keeps_raw_fields_none() -> None:
    row = history_entry(_trace(), counter_fill=(0.3, 0.0))
    assert row["raw_battery_source"] == "counter_delta"
    assert [row[k] for k in _COUNTER_KEYS] == [0.3, 0.0]
    assert row["raw_battery_charge_kwh"] is None
    assert row["raw_battery_discharge_kwh"] is None
    one = history_entry(_trace(), counter_fill=(None, 0.2))
    assert one["raw_battery_source"] == "counter_delta"
    assert [one[k] for k in _COUNTER_KEYS] == [None, 0.2]


@pytest.mark.parametrize("fill", [None, (None, None)])
def test_raw_battery_source_none_without_meter_or_counter(fill) -> None:
    row = history_entry(_trace(), counter_fill=fill)
    assert row["raw_battery_source"] is None
    assert [row[k] for k in _COUNTER_KEYS] == [None, None]
