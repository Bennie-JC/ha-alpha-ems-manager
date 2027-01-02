"""Diagnostics block battery_flow_register (synthetic evidence, fixed clock)."""

from __future__ import annotations

import ast
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import numpy as np
import pytest

from custom_components.alpha_ems_manager import diagnostics
from custom_components.alpha_ems_manager.diagnostics import (
    BATTERY_FLOW_REGISTER_FIELDS,
    _battery_flow_register_block,
)
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve

from .test_investment_plan_unchanged import _night_problem

TZ = ZoneInfo("Europe/Amsterdam")
NOW = datetime(2027, 3, 12, 12, 7, tzinfo=TZ)  # last closed quarter 11:45


def _entry(grid=1.0, pv=0.5, to_grid=0.25, to_house=0.75, reason=None):
    return {
        "grid_charge_kwh": grid,
        "pv_charge_kwh": pv,
        "battery_to_grid_kwh": to_grid,
        "battery_to_house_kwh": to_house,
        "reason": reason,
    }


class FakeEvidence:
    def __init__(self, quarters_by_day: dict[str, dict[str, dict]], history=None):
        self.data = quarters_by_day
        self.history = history or {}
        self.get_calls: list[str] = []
        self.other_calls: list[str] = []

    def get_day(self, day):
        self.get_calls.append(day)
        quarters = self.data.get(day)
        if quarters is None and day not in self.history:
            return None
        out = {}
        if quarters is not None:
            out["battery_allocation"] = {"quarters": quarters}
        if day in self.history:
            out["quarter_history"] = {"quarters": self.history[day]}
        return out

    def __getattr__(self, name):  # any other access is a side-effect risk
        self.other_calls.append(name)
        raise AttributeError(name)


def _block(data, now=NOW, history=None):
    return _battery_flow_register_block(
        SimpleNamespace(evidence_store=FakeEvidence(data, history)), now
    )


def test_block_is_registered_in_the_report_source() -> None:  # AC-1
    tree = ast.parse(Path(diagnostics.__file__).read_text())
    keys = [
        t.slice.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Assign)
        for t in node.targets
        if isinstance(t, ast.Subscript)
        and isinstance(t.slice, ast.Constant)
        and isinstance(t.slice.value, str)
    ]
    assert "battery_flow_register" in keys


def test_block_has_totals_label_and_coverage_fields() -> None:  # AC-1
    block = _block(
        {"2027-03-12": {"10:00": _entry(), "10:15": _entry(2.0, 0.0, 0.0, 1.5)}}
    )
    assert block["label"] == "estimated"
    assert block["grid_charge_kwh"] == pytest.approx(3.0)
    assert block["pv_charge_kwh"] == pytest.approx(0.5)
    assert block["battery_to_grid_kwh"] == pytest.approx(0.25)
    assert block["battery_to_house_kwh"] == pytest.approx(2.25)
    assert block["quarters_recorded"] == 2
    assert block["quarters_expected"] == 8  # 10:00 .. 11:45
    assert block["coverage_ratio"] == pytest.approx(0.25)
    assert block["reason"] is None
    assert block["year"] == 2027


def test_no_recorded_quarters_gives_none_totals_with_a_reason() -> None:  # AC-3
    block = _block({})
    for name in BATTERY_FLOW_REGISTER_FIELDS:
        assert block[name] is None, name
        assert block["field_reasons"][name] == "no_quarters"
    assert block["reason"] == "no_quarters"
    assert block["quarters_recorded"] is None
    assert block["quarters_expected"] is None
    assert block["coverage_ratio"] is None


def test_missing_evidence_store_does_not_raise() -> None:  # AC-3
    block = _battery_flow_register_block(SimpleNamespace(), NOW)
    assert block["reason"] == "no_evidence_store"
    assert all(block[name] is None for name in BATTERY_FLOW_REGISTER_FIELDS)


def test_counter_samples_empty_and_filled_buffer() -> None:  # AC-2
    from custom_components.alpha_ems_manager.alphaess_device import (
        SENSOR_BATTERY_TOTAL_CHARGE,
    )
    from custom_components.alpha_ems_manager.ems.insight.counter_samples import (
        CounterSamples,
    )

    empty = _battery_flow_register_block(
        SimpleNamespace(evidence_store=None, counter_samples=CounterSamples()), NOW
    )["counter_samples"]
    assert empty == {
        "charge": {"count": 0, "oldest": None, "newest": None},
        "discharge": {"count": 0, "oldest": None, "newest": None},
    }
    buf = CounterSamples()
    t0 = NOW.astimezone(ZoneInfo("UTC"))
    buf.add(SENSOR_BATTERY_TOTAL_CHARGE, t0, 1.0)
    buf.add(SENSOR_BATTERY_TOTAL_CHARGE, t0 + timedelta(minutes=5), 2.0)
    block = _battery_flow_register_block(
        SimpleNamespace(evidence_store=FakeEvidence({}, None), counter_samples=buf),
        NOW,
    )["counter_samples"]
    assert block["charge"] == {
        "count": 2,
        "oldest": t0.isoformat(),
        "newest": (t0 + timedelta(minutes=5)).isoformat(),
    }
    assert block["discharge"]["count"] == 0


def test_counter_samples_missing_or_failing_buffer_does_not_raise() -> None:  # AC-6
    none = {"count": 0, "oldest": None, "newest": None}
    expected = {"charge": none, "discharge": none}
    assert (
        _battery_flow_register_block(SimpleNamespace(), NOW)["counter_samples"]
        == expected
    )
    boom = SimpleNamespace(samples=lambda _name: 1 / 0)
    assert (
        _battery_flow_register_block(SimpleNamespace(counter_samples=boom), NOW)[
            "counter_samples"
        ]
        == expected
    )


def test_failing_store_does_not_raise() -> None:  # AC-3
    class Boom:
        def get_day(self, day):
            raise RuntimeError("x")

    block = _battery_flow_register_block(SimpleNamespace(evidence_store=Boom()), NOW)
    assert block["reason"] == "read_failed"


def test_unknown_quarters_lower_coverage_and_are_not_zero() -> None:  # AC-4
    unknown = _entry(None, None, None, None, "unknown_flow")
    block = _block(
        {"2027-03-12": {"10:00": _entry(), "10:15": unknown, "10:30": unknown}}
    )
    assert block["quarters_recorded"] == 1
    assert block["quarters_expected"] == 8
    assert block["coverage_ratio"] == pytest.approx(1 / 8)
    assert block["grid_charge_kwh"] == pytest.approx(
        1.0
    )  # not 1.0 + 0 + 0 changes nothing, but:
    only_unknown = _block({"2027-03-12": {"10:00": unknown}})
    for name in BATTERY_FLOW_REGISTER_FIELDS:
        assert only_unknown[name] is None, name
        assert only_unknown["field_reasons"][name] == "no_known_figures"
    assert only_unknown["quarters_recorded"] == 0
    assert only_unknown["coverage_ratio"] == 0.0


def test_only_the_current_calendar_year_is_summed() -> None:  # AC-5
    data = {
        "2026-12-31": {"23:45": _entry(100.0, 100.0, 100.0, 100.0)},
        "2027-01-01": {"00:00": _entry(1.0, 2.0, 3.0, 4.0)},
    }
    store = FakeEvidence(data)
    block = _battery_flow_register_block(SimpleNamespace(evidence_store=store), NOW)
    assert block["grid_charge_kwh"] == pytest.approx(1.0)
    assert block["pv_charge_kwh"] == pytest.approx(2.0)
    assert block["battery_to_grid_kwh"] == pytest.approx(3.0)
    assert block["battery_to_house_kwh"] == pytest.approx(4.0)
    assert "2026-12-31" not in store.get_calls


def test_first_entry_on_10_march_starts_the_expected_count_there() -> None:  # AC-6
    now = datetime(2027, 3, 10, 10, 0, tzinfo=TZ)  # last closed quarter 09:45
    block = _block({"2027-03-10": {"09:00": _entry()}}, now)
    assert block["quarters_expected"] == 4  # 09:00, 09:15, 09:30, 09:45
    block = _block({"2027-03-10": {"00:00": _entry()}}, now)
    assert block["quarters_expected"] == 40  # 00:00 .. 09:45
    now = datetime(2027, 3, 12, 0, 0, tzinfo=TZ)
    block = _block({"2027-03-10": {"09:00": _entry()}}, now)
    # 10 March 09:00 up to 11 March 23:45
    assert block["quarters_expected"] == (60 + 96)


def test_first_entry_at_1_january_gives_a_full_year_count() -> None:  # AC-6
    now = datetime(2027, 12, 31, 23, 59, tzinfo=TZ)  # last closed 23:30
    block = _block({"2027-01-01": {"00:00": _entry()}}, now)
    start = datetime(2027, 1, 1, tzinfo=TZ)
    last = datetime(2027, 12, 31, 23, 30, tzinfo=TZ)
    assert block["quarters_expected"] == int((last - start) / timedelta(minutes=15)) + 1


def test_year_is_read_per_day_in_one_pass_without_side_effects() -> None:  # AC-7
    store = FakeEvidence({"2027-03-12": {"10:00": _entry()}})
    _battery_flow_register_block(SimpleNamespace(evidence_store=store), NOW)
    expected_days = [
        (datetime(2027, 1, 1) + timedelta(days=i)).date().isoformat() for i in range(71)
    ]
    assert store.get_calls == expected_days  # 1 Jan .. 12 Mar, each exactly once
    assert store.other_calls == []


def test_fields_are_documented() -> None:  # AC-8
    root = Path(diagnostics.__file__).parents[2]
    for doc in (
        "docs/en/diagnostics.md",
        "docs/nl/diagnostics.md",
        "docs/LEARNED_DATA_INVENTORY.md",
    ):
        text = (root / doc).read_text()
        assert "battery_flow_register" in text, doc
        for name in (
            *BATTERY_FLOW_REGISTER_FIELDS,
            "quarters_recorded",
            "quarters_expected",
            "coverage_ratio",
            "quarters_unrecorded",
            "unrecorded_reasons",
            "loss_unrecorded_reasons",
            "unrecorded_quarter_list",
            "unrecorded_quarter_list_total",
            "unrecorded_quarter_list_truncated",
            "quarter_start",
            "raw_charge_kwh",
            "no_record",
            "legacy_record",
            "unspecified",
            "reason_missing",
            "energy_reference_kwh",
            "energy_gap_kwh",
            "energy_gap_quarters",
            "energy_gap_other_kwh",
            "energy_overbooked_kwh",
            "energy_gap_unreferenced_kwh",
            "energy_coverage_ratio",
            "energy_reference_quarters_unknown",
            "discharge_energy_reference_kwh",
            "discharge_energy_gap_kwh",
            "discharge_energy_coverage_ratio",
            "discharge_energy_gap_quarters",
            "charge_quarters_recorded",
            "discharge_quarters_recorded",
        ):
            assert f"`{name}`" in text, (doc, name)


def test_days_fields_are_documented_in_en_and_nl() -> None:  # AC-8
    root = Path(diagnostics.__file__).parents[2]
    for doc in ("docs/en/diagnostics.md", "docs/nl/diagnostics.md"):
        text = (root / doc).read_text()
        for name in (
            "days",
            "days_truncated",
            "date",
            "loss_quarters_recorded",
            "loss_coverage_ratio",
            "discharge_kwh",
            "battery_to_grid_kwh",
            "battery_to_house_kwh",
            "discharge_quarters_recorded",
            "counter_samples",
            "counter_detail",
            "counter_missing",
            "counter_gap",
            "counter_reset",
        ):
            assert f"`{name}`" in text, (doc, name)


def test_night_plan_equal_with_the_block_called() -> None:  # AC-9
    before = build_and_solve(_night_problem(0.05))
    _block({"2027-03-12": {"10:00": _entry()}})
    after = build_and_solve(_night_problem(0.05))
    for name in (
        "charge_ac_kwh",
        "discharge_ac_kwh",
        "soc_kwh",
        "emergency_floor_kwh",
        "physical_floor_kwh",
    ):
        assert np.array_equal(getattr(before, name), getattr(after, name)), name


def _lentry(loss, **kw):
    return {**_entry(**kw), "loss_dc_kwh": loss}


def test_loss_is_summed_signed_with_its_own_coverage() -> None:  # AC-5
    data = {
        "2027-03-12": {
            "10:00": _lentry(0.30),
            "10:15": _lentry(-0.10),
            "10:30": _lentry(None),  # known charge, unknown loss: a loss gap
        }
    }
    block = _block(data)
    assert block["loss_dc_kwh"] == pytest.approx(0.2)
    assert block["loss_quarters_recorded"] == 2
    assert block["quarters_recorded"] == 3
    assert block["loss_coverage_ratio"] == round(2 / block["quarters_expected"], 4)
    assert block["coverage_ratio"] == round(3 / block["quarters_expected"], 4)
    assert block["grid_charge_kwh"] == pytest.approx(3.0)


def test_loss_none_without_known_loss_names_a_reason() -> None:  # AC-5
    block = _block({"2027-03-12": {"10:00": _lentry(None)}})
    assert block["loss_dc_kwh"] is None
    assert block["loss_quarters_recorded"] == 0
    assert block["field_reasons"]["loss_dc_kwh"] == "no_known_figures"
    assert block["quarters_recorded"] == 1


def test_loss_is_labelled_measured_block_label_stays_estimated() -> None:  # AC-6
    for block in (
        _block({"2027-03-12": {"10:00": _lentry(0.1)}}),
        _block({}),
        _battery_flow_register_block(SimpleNamespace(), NOW),
    ):
        assert block["field_labels"] == {"loss_dc_kwh": "measured"}
        assert block["label"] == "estimated"
        assert (
            "loss_dc_kwh" in block["field_reasons"] or block["loss_dc_kwh"] is not None
        )


def test_loss_is_not_a_non_negative_register_field() -> None:  # AC-5
    assert "loss_dc_kwh" not in BATTERY_FLOW_REGISTER_FIELDS


def _hist(charge):
    return {"raw_battery_charge_kwh": charge}


def test_unrecorded_reasons_split_codes_and_count_missing_quarters() -> None:  # AC-1
    none = {"grid_charge_kwh": None, "pv_charge_kwh": None}
    empty = {**_entry(None, None, None, None)}
    data = {
        "2027-03-12": {
            "10:00": _entry(),
            "10:15": {**empty, "reason": "unknown_flow,no_meter_coverage"},
            "10:30": {**empty, "reason": "unknown_flow"},
            "10:45": {**empty, **none, "reason": None},
            # 11:00 .. 11:45 have no entry at all
        }
    }
    block = _block(data)
    assert block["quarters_expected"] == 8
    assert block["quarters_recorded"] == 1
    assert block["unrecorded_reasons"] == {
        "unknown_flow": 2,
        "no_meter_coverage": 1,
        "legacy_record": 1,
        "no_record": 4,
    }
    assert block["quarters_unrecorded"] == 7
    assert block["quarters_unrecorded"] == (
        block["quarters_expected"] - block["quarters_recorded"]
    )
    # every quarter but the first has an unknown loss
    assert block["loss_unrecorded_reasons"]["no_record"] == 4
    assert block["loss_unrecorded_reasons"]["legacy_record"] == 2  # 10:00 + 10:45
    assert "unspecified" not in block["loss_unrecorded_reasons"]


def test_energy_coverage_with_a_gap_and_unknown_reference() -> None:  # AC-2
    data = {"2027-03-12": {"10:00": _entry(1.0, 0.5), "10:15": _entry(1.0, 0.0)}}
    history = {
        "2027-03-12": {
            "10:00": _hist(2.0),
            "10:15": _hist(2.0),
            "10:30": _hist(1.0),
            "10:45": {"raw_battery_charge_kwh": None},
        }
    }
    block = _block(data, history=history)
    assert block["energy_reference_kwh"] == pytest.approx(5.0)
    assert block["energy_gap_kwh"] == pytest.approx(5.0 - 2.5)
    assert block["energy_coverage_ratio"] == pytest.approx(0.5)
    # 8 expected quarters, 3 with a reference
    assert block["energy_reference_quarters_unknown"] == 5


def test_energy_figures_none_without_reference() -> None:  # AC-2
    block = _block({"2027-03-12": {"10:00": _entry()}})
    assert block["energy_gap_kwh"] is None
    assert block["energy_coverage_ratio"] is None
    assert block["field_reasons"]["energy_gap_kwh"] == "no_reference"
    assert block["field_reasons"]["energy_coverage_ratio"] == "no_reference"
    assert block["energy_reference_quarters_unknown"] == block["quarters_expected"]


def test_new_fields_leave_existing_values_unchanged() -> None:  # AC-3
    block = _block({"2027-03-12": {"10:00": _entry(), "10:15": _entry()}})
    assert block["quarters_recorded"] == 2
    assert block["coverage_ratio"] == round(2 / 8, 4)
    assert block["grid_charge_kwh"] == pytest.approx(2.0)


def test_unreadable_history_does_not_raise() -> None:  # AC-5
    history = {"2027-03-12": {"bad": _hist(1.0), "10:00": "x"}}
    block = _block({"2027-03-12": {"10:00": _entry()}}, history=history)
    assert block["reason"] is None
    assert block["energy_coverage_ratio"] is None


def test_new_soc_reason_codes_and_source_are_counted_correctly() -> None:  # AC-6
    base = _entry()
    data = {
        "2027-03-12": {
            "10:00": {**base, "loss_dc_kwh": 0.2, "soc_source": "boundary"},
            "10:15": {**base, "loss_dc_kwh": 0.1, "soc_source": "nearest"},
            "10:30": {
                **base,
                "loss_dc_kwh": None,
                "soc_source": None,
                "reason": "unknown_soc_start,unknown_soc_end",
            },
            "10:45": {
                **base,
                "loss_dc_kwh": None,
                "soc_source": None,
                "reason": "unknown_soc_end",
            },
        }
    }
    block = _block(data)
    assert block["quarters_recorded"] == 4
    assert block["loss_quarters_recorded"] == 2
    assert block["loss_dc_kwh"] == pytest.approx(0.3)
    assert block["loss_unrecorded_reasons"]["unknown_soc_start"] == 1
    assert block["loss_unrecorded_reasons"]["unknown_soc_end"] == 2
    assert "soc_source" not in block


# --- per-local-day split (days / days_truncated) ---------------------------


def _days(block):
    return {row["date"]: row for row in block["days"]}


def test_days_one_row_per_day_with_gap_oldest_first() -> None:  # AC-1, AC-2
    data = {
        "2027-03-12": {
            "10:00": _entry(grid=2.0, pv=1.0),
            "10:15": _entry(None, None, None, None),
        },
        "2027-03-10": {"00:00": _entry(grid=1.0, pv=0.25, to_grid=None)},
    }
    block = _block(data)
    assert [r["date"] for r in block["days"]] == ["2027-03-10", "2027-03-12"]
    assert block["days_truncated"] is False
    first, last = block["days"]
    assert set(first) == {
        "date",
        "grid_charge_kwh",
        "pv_charge_kwh",
        "discharge_kwh",
        "battery_to_grid_kwh",
        "battery_to_house_kwh",
        "discharge_quarters_recorded",
        "quarters_recorded",
        "quarters_expected",
        "coverage_ratio",
        "loss_quarters_recorded",
        "loss_coverage_ratio",
    }
    assert first["grid_charge_kwh"] == 1.0 and first["pv_charge_kwh"] == 0.25
    assert first["quarters_expected"] == 96  # full day from 10 March 00:00
    assert first["quarters_recorded"] == 1
    assert first["coverage_ratio"] == round(1 / 96, 4)
    assert last["quarters_recorded"] == 1  # the all-None quarter is a gap
    assert last["quarters_expected"] == 48  # 00:00 .. 11:45 on 12 March
    assert sum(r["grid_charge_kwh"] for r in block["days"]) == pytest.approx(
        block["grid_charge_kwh"]
    )
    assert sum(r["pv_charge_kwh"] for r in block["days"]) == pytest.approx(
        block["pv_charge_kwh"]
    )


def test_days_loss_coverage_per_day() -> None:  # AC-1
    data = {
        "2027-03-12": {"10:00": {**_entry(), "loss_dc_kwh": -0.1}, "10:15": _entry()}
    }
    row = _block(data)["days"][0]
    assert row["loss_quarters_recorded"] == 1
    assert row["loss_coverage_ratio"] == round(1 / row["quarters_expected"], 4)


def test_day_discharge_sums_three_quarters_and_splits_grid_and_house() -> None:
    data = {
        "2027-03-12": {
            "10:00": _entry(to_grid=0.5, to_house=1.0),
            "10:15": _entry(to_grid=0.25, to_house=None),
            "10:30": _entry(to_grid=None, to_house=2.0),
            "10:45": _entry(to_grid=None, to_house=None),
        }
    }
    block = _block(data)
    row = block["days"][0]
    assert row["discharge_kwh"] == 3.75
    assert row["battery_to_grid_kwh"] == 0.75
    assert row["battery_to_house_kwh"] == 3.0
    assert (
        row["discharge_kwh"]
        == row["battery_to_grid_kwh"] + (row["battery_to_house_kwh"])
    )
    assert row["discharge_quarters_recorded"] == 3
    total = block["battery_to_grid_kwh"] + block["battery_to_house_kwh"]
    assert sum(r["discharge_kwh"] for r in block["days"]) == pytest.approx(total)


def test_day_without_known_discharge_gives_none_not_zero() -> None:
    data = {"2027-03-12": {"10:00": _entry(to_grid=None, to_house=None)}}
    row = _block(data)["days"][0]
    assert row["discharge_kwh"] is None
    assert row["battery_to_grid_kwh"] is None
    assert row["battery_to_house_kwh"] is None
    assert row["discharge_quarters_recorded"] == 0
    assert row["grid_charge_kwh"] == 1.0


def test_day_discharge_only_grid_side_known() -> None:
    data = {"2027-03-12": {"10:00": _entry(to_grid=0.5, to_house=None)}}
    row = _block(data)["days"][0]
    assert row["discharge_kwh"] == 0.5 and row["battery_to_house_kwh"] is None


def test_discharge_splits_at_local_midnight_in_january() -> None:
    now = datetime(2027, 1, 16, 12, 7, tzinfo=TZ)
    data = {
        "2027-01-14": {"23:45": _entry(to_grid=1.0, to_house=1.0)},
        "2027-01-15": {"00:00": _entry(to_grid=2.0, to_house=3.0)},
    }
    days = _days(_block(data, now=now))
    assert days["2027-01-14"]["discharge_kwh"] == 2.0
    assert days["2027-01-15"]["discharge_kwh"] == 5.0


def test_discharge_on_the_dst_spring_day_stays_on_local_days() -> None:
    now = datetime(2027, 3, 29, 12, 7, tzinfo=TZ)
    data = {
        "2027-03-27": {"23:45": _entry(to_grid=1.0, to_house=0.0)},
        "2027-03-28": {
            "00:00": _entry(to_grid=0.5, to_house=0.5),
            "01:45": _entry(to_grid=0.25, to_house=0.25),
            "03:00": _entry(to_grid=0.125, to_house=0.125),
            "23:45": _entry(to_grid=2.0, to_house=0.0),
        },
        "2027-03-29": {"00:00": _entry(to_grid=4.0, to_house=0.0)},
    }
    block = _block(data, now=now)
    days = _days(block)
    assert days["2027-03-27"]["discharge_kwh"] == 1.0
    assert days["2027-03-28"]["discharge_kwh"] == 3.75
    assert days["2027-03-28"]["discharge_quarters_recorded"] == 4
    assert days["2027-03-28"]["quarters_expected"] == 92
    assert days["2027-03-29"]["discharge_kwh"] == 4.0


def test_truncated_days_keep_only_newest_discharge_rows() -> None:
    data = {}
    for i in range(40):
        day = datetime(2027, 1, 1) + timedelta(days=i)
        data[day.date().isoformat()] = {"10:00": _entry(to_grid=1.0, to_house=1.0)}
    block = _block(data)
    assert block["days_truncated"] is True
    assert len(block["days"]) == 31
    assert all(r["discharge_kwh"] == 2.0 for r in block["days"])
    assert block["days"][0]["date"] == "2027-01-10"


def test_days_truncated_to_latest_31() -> None:  # AC-3
    data = {}
    for i in range(40):
        day = datetime(2027, 1, 1) + timedelta(days=i)
        data[day.date().isoformat()] = {"10:00": _entry(grid=1.0)}
    block = _block(data)
    assert len(block["days"]) == 31
    assert block["days_truncated"] is True
    assert block["days"][0]["date"] == "2027-01-10"
    assert block["days"][-1]["date"] == "2027-02-09"
    assert block["grid_charge_kwh"] == 40.0  # year totals unchanged


def test_exactly_31_days_is_not_truncated() -> None:  # AC-3
    data = {
        (datetime(2027, 2, 1) + timedelta(days=i)).date().isoformat(): {
            "10:00": _entry()
        }
        for i in range(31)
    }
    block = _block(data)
    assert len(block["days"]) == 31 and block["days_truncated"] is False


def test_day_without_known_figures_gives_none_not_zero() -> None:  # AC-4
    data = {
        "2027-03-11": {"10:00": _entry(None, None, None, None, reason="no_soc")},
        "2027-03-12": {"10:00": _entry(grid=1.0, pv=None)},
    }
    days = _days(_block(data))
    empty = days["2027-03-11"]
    assert empty["grid_charge_kwh"] is None and empty["pv_charge_kwh"] is None
    assert empty["quarters_recorded"] == 0
    assert empty["coverage_ratio"] == 0.0
    assert days["2027-03-12"]["grid_charge_kwh"] == 1.0
    assert days["2027-03-12"]["pv_charge_kwh"] is None


def test_initial_and_early_return_blocks_keep_the_days_keys() -> None:  # AC-4, AC-7
    for block in (
        _battery_flow_register_block(SimpleNamespace(evidence_store=None), NOW),
        _block({}),
    ):
        assert block["days"] == [] and block["days_truncated"] is False


def test_dst_spring_day_has_92_expected_quarters() -> None:  # AC-5
    now = datetime(2027, 3, 29, 12, 7, tzinfo=TZ)  # 28 March is the 23 h day
    block = _block({"2027-03-28": {"00:00": _entry()}}, now=now)
    assert _days(block)["2027-03-28"]["quarters_expected"] == 92


def test_dst_autumn_day_has_100_expected_quarters() -> None:  # AC-5
    now = datetime(2027, 10, 31, 12, 7, tzinfo=TZ)  # 31 Oct is the 25 h day
    block = _block({"2027-10-30": {"00:00": _entry()}}, now=now)
    assert _days(block)["2027-10-30"]["quarters_expected"] == 96
    now = datetime(2027, 11, 1, 12, 7, tzinfo=TZ)
    block = _block({"2027-10-31": {"00:00": _entry()}}, now=now)
    assert _days(block)["2027-10-31"]["quarters_expected"] == 100


def test_day_clamps_to_first_and_last_closed_quarter() -> None:  # AC-6
    data = {"2027-03-10": {"10:00": _entry()}, "2027-03-12": {"10:00": _entry()}}
    days = _days(_block(data))
    # First day starts at the first recorded quarter, not at local midnight.
    assert days["2027-03-10"]["quarters_expected"] == 56  # 10:00 .. 23:45
    assert days["2027-03-12"]["quarters_expected"] == 48  # 00:00 .. 11:45
    assert days["2027-03-10"]["coverage_ratio"] == round(1 / 56, 4)


def test_day_fully_after_last_closed_has_none_ratios() -> None:  # AC-6
    now = datetime(2027, 3, 12, 0, 5, tzinfo=TZ)  # last closed 23:45 on the 11th
    block = _block(
        {"2027-03-11": {"23:30": _entry()}, "2027-03-12": {"00:00": _entry()}}, now=now
    )
    row = _days(block)["2027-03-12"]
    assert row["quarters_expected"] == 0
    assert row["coverage_ratio"] is None and row["loss_coverage_ratio"] is None


def test_year_fields_unchanged_by_days() -> None:  # AC-7
    block = _block({"2027-03-12": {"10:00": _entry()}})
    assert block["grid_charge_kwh"] == 1.0
    assert block["quarters_recorded"] == 1
    assert block["quarters_expected"] == 8


def test_unrecorded_quarter_list_names_gaps_with_reasons_and_raw_charge() -> None:
    empty = _entry(None, None, None, None)
    data = {
        "2027-03-12": {
            "10:00": _lentry(0.1),  # complete: not listed
            "10:15": {**empty, "reason": "unknown_flow"},
            "10:30": _lentry(None),  # flows known, loss unknown
            # 10:45 .. 11:45 have no record
        }
    }
    history = {"2027-03-12": {"10:15": _hist(0.4), "10:30": _hist(1.5)}}
    block = _block(data, history=history)
    rows = block["unrecorded_quarter_list"]
    assert [r["quarter_start"] for r in rows][:2] == [
        "2027-03-12T09:15:00+00:00",
        "2027-03-12T09:30:00+00:00",
    ]
    assert rows[0] == {
        "quarter_start": "2027-03-12T09:15:00+00:00",
        "flows_recorded": False,
        "loss_recorded": False,
        "reasons": ["unknown_flow"],
        "raw_charge_kwh": 0.4,
    }
    assert rows[1]["flows_recorded"] is True
    assert rows[1]["loss_recorded"] is False
    assert rows[1]["reasons"] == ["unspecified"]  # has a loss key: current format
    assert rows[1]["raw_charge_kwh"] == 1.5
    assert rows[2]["reasons"] == ["no_record"]
    assert rows[2]["flows_recorded"] is False
    assert rows[2]["raw_charge_kwh"] is None
    assert block["unrecorded_quarter_list_total"] == 7
    assert block["unrecorded_quarter_list_truncated"] is False
    assert sum(not r["flows_recorded"] for r in rows) == block["quarters_unrecorded"]


def test_unrecorded_quarter_list_keeps_the_newest_48() -> None:
    now = datetime(2027, 3, 13, 0, 0, tzinfo=TZ)  # last closed 23:45
    block = _block({"2027-03-12": {"00:00": _entry()}}, now)
    rows = block["unrecorded_quarter_list"]
    assert block["quarters_expected"] == 96
    assert block["unrecorded_quarter_list_total"] == 96  # all lack a loss
    assert block["unrecorded_quarter_list_truncated"] is True
    assert len(rows) == 48
    assert rows[-1]["quarter_start"] == "2027-03-12T22:45:00+00:00"  # 23:45 local
    assert rows[0]["quarter_start"] == "2027-03-12T11:00:00+00:00"
    assert block["quarters_unrecorded"] == 95


def test_unrecorded_quarter_list_default_without_quarters() -> None:
    for block in (_block({}), _battery_flow_register_block(SimpleNamespace(), NOW)):
        assert block["unrecorded_quarter_list"] == []
        assert block["unrecorded_quarter_list_truncated"] is False


def test_reader_reason_precedence_legacy_record_unspecified_stored() -> None:  # AC-3
    empty = _entry(None, None, None, None)
    data = {
        "2027-03-12": {
            "10:00": {**empty, "reason": ""},  # legacy: no schema, no loss key
            "10:15": {**empty, "reason": " , "},  # legacy
            "10:30": {**empty},  # legacy
            "10:45": {**empty, "schema": 1, "reason": None},  # current format
            "11:00": {**_lentry(None), "reason": ""},  # loss key, no codes
            "11:15": {**empty, "reason": "unknown_flow"},  # stored reason wins
            "11:30": {**empty, "schema": 1, "reason": "not_fed,unknown_flow"},
        }
    }
    block = _block(data)
    assert block["unrecorded_reasons"]["legacy_record"] == 3
    assert block["unrecorded_reasons"]["unspecified"] == 1  # 11:00 has flows
    assert block["unrecorded_reasons"]["unknown_flow"] == 2
    assert block["unrecorded_reasons"]["not_fed"] == 1
    assert block["loss_unrecorded_reasons"]["legacy_record"] == 3
    assert block["loss_unrecorded_reasons"]["unspecified"] == 2
    assert "legacy_no_reason" not in block["unrecorded_reasons"]


def test_night_plan_equal_with_the_reason_guard() -> None:  # AC-5
    from custom_components.alpha_ems_manager.ems.insight.evidence_sections import (
        merge_allocation_quarter,
    )

    before = build_and_solve(_night_problem(0.05))
    merge_allocation_quarter(None, "10:00", {"loss_dc_kwh": None, "reason": None})
    after = build_and_solve(_night_problem(0.05))
    for name in (
        "charge_ac_kwh",
        "discharge_ac_kwh",
        "soc_kwh",
        "emergency_floor_kwh",
        "physical_floor_kwh",
    ):
        assert np.array_equal(getattr(before, name), getattr(after, name)), name


GAP_KEYS = (
    "energy_gap_quarters",
    "energy_gap_other_kwh",
    "energy_overbooked_kwh",
    "energy_gap_unreferenced_kwh",
)


def _identity(block) -> float:
    return (
        sum(r["gap_kwh"] for r in block["energy_gap_quarters"])
        + block["energy_gap_other_kwh"]
        - block["energy_overbooked_kwh"]
        + block["energy_gap_unreferenced_kwh"]
        - block["energy_gap_kwh"]
    )


def test_gap_quarters_carry_reason_and_figures() -> None:  # AC-1
    data = {
        "2027-03-12": {
            "10:00": _entry(1.0, 0.0, reason="unknown_flow,soc_missing"),
            "10:15": _entry(0.5, 0.0),  # figures, no codes
        }
    }
    history = {
        "2027-03-12": {"10:00": _hist(2.0), "10:15": _hist(1.0), "10:30": _hist(0.5)}
    }
    block = _block(data, history=history)
    rows = {r["quarter_start"]: r for r in block["energy_gap_quarters"]}
    assert rows["2027-03-12T09:00:00+00:00"] == {
        "quarter_start": "2027-03-12T09:00:00+00:00",
        "reason": "unknown_flow,soc_missing",
        "reference_kwh": 2.0,
        "registered_kwh": 1.0,
        "gap_kwh": 1.0,
    }
    assert rows["2027-03-12T09:15:00+00:00"]["reason"] == "unexplained"
    assert rows["2027-03-12T09:30:00+00:00"]["reason"] == "no_record"
    assert rows["2027-03-12T09:30:00+00:00"]["registered_kwh"] == 0.0
    assert abs(_identity(block)) < 2e-4


def _big_fixture():
    """60 gap quarters on 11 March (gaps 0.5..) plus overbooked and unreferenced."""
    entries = {}
    history = {}
    for i in range(60):
        key = f"{i // 4 + 1:02d}:{i % 4 * 15:02d}"
        entries[key] = _entry(0.1, 0.0, reason="unknown_flow")
        # gaps: 0.2 + i*0.01; two ties at the cut (0.3 twice below)
        history[key] = _hist(0.3 if i in (11, 12) else 0.1 + 0.2 + i * 0.01 + 0.0)
    # overbooked quarter and a booked quarter without reference
    entries["20:00"] = _entry(2.0, 0.0)
    history["20:00"] = _hist(1.0)
    entries["20:15"] = _entry(0.7, 0.3)
    return {"2027-03-11": entries}, {"2027-03-11": history}


def test_gap_list_is_capped_to_the_largest_sorted_by_time_and_identity_holds() -> None:
    # AC-2, AC-3, AC-4
    data, history = _big_fixture()
    before = _block(data, history=history)
    block = before
    rows = block["energy_gap_quarters"]
    assert len(rows) == 48
    starts = [r["quarter_start"] for r in rows]
    assert starts == sorted(starts)
    kept = {r["gap_kwh"] for r in rows}
    assert block["energy_gap_other_kwh"] > 0
    smallest_kept = min(kept)
    # every non-listed gap is not larger than the smallest listed one
    assert block["energy_gap_other_kwh"] <= 12 * smallest_kept + 1e-3
    assert block["energy_overbooked_kwh"] == pytest.approx(1.0)
    assert block["energy_gap_unreferenced_kwh"] == pytest.approx(-1.0)
    assert abs(_identity(block)) < 2e-4


def test_gap_cap_tie_keeps_the_earliest_quarters() -> None:  # AC-2
    data = {"2027-03-11": {}}
    history = {"2027-03-11": {}}
    for i in range(50):
        key = f"{i // 4 + 1:02d}:{i % 4 * 15:02d}"
        data["2027-03-11"][key] = _entry(0.0, 0.0)
        history["2027-03-11"][key] = _hist(1.0)  # identical gaps
    block = _block(data, history=history)
    starts = [r["quarter_start"] for r in block["energy_gap_quarters"]]
    assert len(starts) == 48
    assert starts[0] == "2027-03-11T00:00:00+00:00"  # earliest kept on a tie
    assert starts[-1] == "2027-03-11T11:45:00+00:00"  # keys 13:00 and 13:15 dropped
    assert block["energy_gap_other_kwh"] == pytest.approx(2.0)
    assert abs(_identity(block)) < 2e-4


def test_unreferenced_and_out_of_range_booking_keeps_gap_and_identity() -> None:
    # AC-4: booked without reference and outside the expected range
    data = {
        "2027-03-12": {
            "10:00": _entry(1.0, 0.0),
            "10:15": _entry(0.4, 0.1),  # booked, no reference
            "13:00": _entry(0.25, 0.0),  # after the last closed quarter
        },
    }
    history = {"2027-03-12": {"10:00": _hist(2.0)}}
    block = _block(data, history=history)
    assert block["energy_gap_kwh"] == pytest.approx(2.0 - (1.0 + 0.5 + 0.25))
    assert block["energy_gap_unreferenced_kwh"] == pytest.approx(-0.75)
    assert abs(_identity(block)) < 2e-4


def test_gap_keys_none_without_reference_with_reasons() -> None:  # AC-5
    block = _block({"2027-03-12": {"10:00": _entry()}})
    for key in GAP_KEYS:
        assert block[key] is None, key
        assert block["field_reasons"][key] == "no_reference", key
    zero = _block(
        {"2027-03-12": {"10:00": _entry()}},
        history={"2027-03-12": {"10:00": _hist(0.0)}},
    )
    for key in GAP_KEYS:
        assert zero[key] is None
        assert zero["field_reasons"][key] == "reference_zero"


def test_night_plan_equal_with_the_gap_explanation_computed() -> None:  # AC-7
    before = build_and_solve(_night_problem(0.05))
    data, history = _big_fixture()
    assert _block(data, history=history)["energy_gap_quarters"]
    after = build_and_solve(_night_problem(0.05))
    for name in ("charge_ac_kwh", "discharge_ac_kwh", "soc_kwh"):
        assert np.array_equal(getattr(before, name), getattr(after, name)), name


def _dhist(charge, discharge):
    return {
        "raw_battery_charge_kwh": charge,
        "raw_battery_discharge_kwh": discharge,
    }


def test_known_charge_unknown_discharge_lowers_only_discharge_ratio() -> None:
    # AC-1, AC-4, AC-5
    data = {
        "2027-03-12": {
            "10:00": _entry(1.0, 0.5, 0.25, 0.75),
            "10:15": _entry(1.0, 0.5, None, None),
        }
    }
    history = {"2027-03-12": {"10:00": _dhist(1.5, 1.0), "10:15": _dhist(1.5, 1.0)}}
    block = _block(data, history=history)
    assert block["discharge_energy_reference_kwh"] == pytest.approx(2.0)
    assert block["discharge_energy_gap_kwh"] == pytest.approx(1.0)
    assert block["discharge_energy_coverage_ratio"] == pytest.approx(0.5)
    assert block["energy_coverage_ratio"] == pytest.approx(1.0)
    assert block["quarters_recorded"] == 2
    assert block["coverage_ratio"] == round(2 / 8, 4)
    assert block["charge_quarters_recorded"] == 2
    assert block["discharge_quarters_recorded"] == 1
    rows = block["discharge_energy_gap_quarters"]
    assert [r["quarter_start"][11:16] for r in rows] == ["09:15"]
    assert rows[0]["gap_kwh"] == pytest.approx(1.0)
    assert block["energy_gap_quarters"] == []


def test_discharge_reference_falls_back_to_the_record_counter() -> None:  # AC-2
    data = {
        "2027-03-12": {
            "10:00": {
                **_entry(1.0, 0.5, 0.25, 0.5),
                "counter_battery_discharge_kwh": 1.5,
            },
            # raw wins over the counter
            "10:15": {
                **_entry(1.0, 0.5, 0.5, 0.5),
                "counter_battery_discharge_kwh": 9.0,
            },
        }
    }
    history = {"2027-03-12": {"10:15": _dhist(None, 1.0)}}
    block = _block(data, history=history)
    assert block["discharge_energy_reference_kwh"] == pytest.approx(2.5)
    assert block["discharge_energy_coverage_ratio"] == pytest.approx(1.75 / 2.5)
    assert block["discharge_energy_reference_quarters_unknown"] == 6


def test_discharge_figures_are_none_without_reference() -> None:  # AC-3
    block = _block({"2027-03-12": {"10:00": _entry()}})
    for name in (
        "discharge_energy_reference_kwh",
        "discharge_energy_gap_kwh",
        "discharge_energy_coverage_ratio",
    ):
        assert block[name] is None
    assert block["field_reasons"]["discharge_energy_coverage_ratio"] == "no_reference"
    assert block["discharge_quarters_recorded"] == 1


def test_discharge_only_gap_leaves_charge_ratio_below_one() -> None:  # AC-1, AC-6
    data = {"2027-03-12": {"10:00": _entry(None, None, 1.0, 0.0)}}
    history = {"2027-03-12": {"10:00": _dhist(2.0, 1.0)}}
    block = _block(data, history=history)
    assert block["charge_quarters_recorded"] == 0
    assert block["discharge_quarters_recorded"] == 1
    assert block["energy_coverage_ratio"] == pytest.approx(0.0)
    assert block["discharge_energy_coverage_ratio"] == pytest.approx(1.0)
    assert block["discharge_energy_gap_quarters"] == []
    assert block["energy_gap_quarters"][0]["gap_kwh"] == pytest.approx(2.0)


def test_discharge_gap_identity_and_unreferenced() -> None:  # AC-6
    data = {
        "2027-03-12": {
            "10:00": _entry(1.0, 0.5, 0.5, 0.0),
            "10:15": _entry(1.0, 0.5, 0.25, 0.0),  # no reference: unreferenced
        }
    }
    history = {"2027-03-12": {"10:00": _dhist(1.5, 2.0)}}
    block = _block(data, history=history)
    gap = block["discharge_energy_gap_kwh"]
    listed = sum(r["gap_kwh"] for r in block["discharge_energy_gap_quarters"])
    assert gap == pytest.approx(1.25)  # reference 2.0 - registered 0.75
    assert listed == pytest.approx(1.5)
    assert block["discharge_energy_gap_unreferenced_kwh"] == pytest.approx(-0.25)
    assert (
        listed
        + block["discharge_energy_gap_other_kwh"]
        - block["discharge_energy_overbooked_kwh"]
        + block["discharge_energy_gap_unreferenced_kwh"]
    ) == pytest.approx(gap)


def test_idle_noise_entry_is_not_counted_as_reason_missing() -> None:  # AC-5
    base = {
        "schema": "battery_flow_allocation_v1",
        "grid_charge_kwh": 0.01,
        "pv_charge_kwh": 0.0,
        "battery_to_grid_kwh": 0.0,
        "battery_to_house_kwh": 0.01,
    }
    data = {
        "2027-03-12": {
            "10:00": {**base, "loss_dc_kwh": None, "reason": "idle_noise"},
            "10:15": {**base, "loss_dc_kwh": 0.0, "reason": None},
        }
    }
    block = _block(data)
    assert block["loss_unrecorded_reasons"]["idle_noise"] == 1
    assert "reason_missing" not in block["loss_unrecorded_reasons"]
