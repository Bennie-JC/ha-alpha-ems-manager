"""P1 import/export deltas on the finance day row (#4874). Invented data only."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import numpy as np
import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.coordinator import (
    AlphaEmsCoordinator,
    _day_ev_kwh,
)
from custom_components.alpha_ems_manager.ems.insight import day_history
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from custom_components.alpha_ems_manager.ems_runtime import finance_backfill as fb
from custom_components.alpha_ems_manager.storage import DayRecord
from tests.test_ems_finance_backfill import (  # noqa: F401  (autouse UTC fixture)
    IMP,
    NOW,
    _coord,
    _Hass,
    _Recorder,
    _stats,
    _store,
    _utc_days,
)
from tests.test_ems_finance_day_store import _fake_coordinator, _restart
from tests.test_investment_plan_unchanged import _night_problem

P1_COLUMNS = ("p1_import_delta_kwh", "p1_export_delta_kwh")
PAIRS = {
    "p1_import": (100.0, 148.5),
    "p1_export": (20.0, 26.25),
    "inv_import": None,
    "inv_export": None,
    "reasons": {},
}


def _row(**over):
    return day_history.build_day_row(
        date(2026, 6, 1), "1", None, None, "", 1.0, 0.1, 0.5, None, **over
    )


# AC-1 -------------------------------------------------------------------


def test_p1_deltas_round_trip_and_old_row_decodes_to_none() -> None:
    row = _row(p1_import_delta_kwh=48.5, p1_export_delta_kwh=6.25)
    data = day_history.encode_row(row)
    assert data["schema"] == day_history.SCHEMA == 3
    assert (data["p1_import_delta_kwh"], data["p1_export_delta_kwh"]) == (48.5, 6.25)
    assert day_history.decode_row(data) == row
    old = day_history.decode_row({"date": "2026-05-01", "schema": 2, "missed_eur": 1})
    assert old is not None
    assert old.p1_import_delta_kwh is None and old.p1_export_delta_kwh is None
    assert old.schema == 2


# AC-2 -------------------------------------------------------------------


def test_missing_counter_is_none_with_a_reason_never_zero() -> None:
    values, reasons = fb.p1_day_deltas({**PAIRS, "p1_export": None})
    assert values == {"p1_import_delta_kwh": 48.5, "p1_export_delta_kwh": None}
    assert reasons == {"p1_export_delta_kwh": "no_counter"}
    values, reasons = fb.p1_day_deltas(
        {**PAIRS, "p1_import": None, "reasons": {"p1_import": "statistics_gap"}}
    )
    assert values["p1_import_delta_kwh"] is None
    assert reasons["p1_import_delta_kwh"] == "statistics_gap"
    values, reasons = fb.p1_day_deltas(None)  # the whole read failed
    assert values == dict.fromkeys(P1_COLUMNS)
    assert set(reasons.values()) == {"counter_read_failed"}
    row = day_history.decode_row(
        day_history.encode_row(
            _row(
                p1_import_delta_kwh=None,
                p1_export_delta_kwh=6.25,
                p1_delta_reasons={"p1_import_delta_kwh": "statistics_gap"},
            )
        )
    )
    assert row.p1_import_delta_kwh is None
    assert row.reasons["p1_import_delta_kwh"] == "statistics_gap"
    assert "p1_export_delta_kwh" not in row.reasons


async def test_seal_stores_deltas_or_reasons(hass: HomeAssistant) -> None:
    day = date(2026, 6, 1)
    store = await _restart(hass)
    AlphaEmsCoordinator._seal_finance_row(
        _fake_coordinator(day, store), day, None, None, PAIRS
    )
    row = store.get_row("2026-06-01")
    assert row["p1_import_delta_kwh"] == 48.5
    assert row["p1_export_delta_kwh"] == 6.25
    other = date(2026, 6, 2)
    AlphaEmsCoordinator._seal_finance_row(
        _fake_coordinator(other, store), other, None, None, None
    )
    row = store.get_row("2026-06-02")
    for name in P1_COLUMNS:
        assert row[name] is None
        assert row["reasons"][name] == "counter_read_failed"


# AC-3 -------------------------------------------------------------------


async def test_counter_read_runs_in_the_recorder_executor() -> None:
    hass = _Hass()
    recorder = _Recorder(_stats())
    coord = _coord(hass, None)
    coord.hass = hass
    with (
        patch("homeassistant.components.recorder.get_instance", return_value=recorder),
        patch.object(fb, "read_hourly_statistics", side_effect=AssertionError) as read,
    ):
        coord.evidence_store = SimpleNamespace(get_day=lambda d: {"quarters": 1})
        pairs = await AlphaEmsCoordinator._seal_counter_pairs(coord, date(2027, 3, 5))
    assert pairs is not None and pairs["p1_import"] is not None
    assert len(recorder.calls) == 1  # one executor job
    read.assert_not_called()  # never called directly in the event loop


async def test_seal_counter_pairs_reads_even_with_quarter_basis() -> None:
    coord = SimpleNamespace(hass=object(), evidence_store=None)
    with patch(
        "custom_components.alpha_ems_manager.coordinator.day_counter_pairs",
        AsyncMock(return_value=PAIRS),
    ) as read:
        got = await AlphaEmsCoordinator._seal_counter_pairs(coord, date(2027, 3, 5))
    assert got == PAIRS and read.await_count == 1


# AC-4 -------------------------------------------------------------------


def test_ev_energy_is_inside_the_ems_day_import() -> None:
    """The row import is the measured grid import; the EV is not taken out."""
    record = DayRecord(date(2026, 6, 1), "UTC", interval_count=4)
    record.measured = [0.5, 0.5, 0.5, 0.5]
    record.ev = [None, None, None, None]
    record.ev_expected = [True] * 4
    record.grid_import = [None] * 4
    record.grid_export = [None] * 4
    # Quarter 2 carries a 2 kWh EV session on top of 0.5 kWh of house load.
    for index, (grid, ev) in enumerate(((0.5, 0.0), (0.5, 0.0), (2.5, 2.0), (0.5, 0))):
        assert record.record_interval(
            index, grid, ev, True, grid_import_kwh=grid, grid_export_kwh=0.0
        )
    day_import = sum(record.grid_import)
    assert day_import == pytest.approx(4.0)  # 2.0 of it is the EV session
    assert _day_ev_kwh(record) == pytest.approx(2.0)
    row = day_history.decode_row(
        day_history.encode_row(
            _row(flows={"import_kwh": day_import, "ev_kwh": _day_ev_kwh(record)})
        )
    )
    assert row.import_kwh == pytest.approx(4.0)  # EV not subtracted
    assert row.ev_kwh == pytest.approx(2.0)  # informational subset


# AC-5 -------------------------------------------------------------------


async def test_repair_names_why_the_sealed_import_stays_none(hass) -> None:
    """A sealed day with no flows and a statistics gap keeps a specific reason."""
    row = {
        **day_history.encode_row(_row()),
        "date": "2027-03-05",
        "reasons": {"import_kwh": "no_input", "export_kwh": "no_input"},
    }
    store = await _store(hass, {"2027-03-05": row})
    gap = {IMP: [r for i, r in enumerate(_stats()[IMP]) if i not in range(96, 100)]}
    with patch(
        "homeassistant.components.recorder.get_instance",
        return_value=_Recorder(_stats(**gap)),
    ):
        assert await fb.async_repair_finance_flows(_coord(_Hass(), store), NOW) == 1
    after = store.get_row("2027-03-05")
    assert after["import_kwh"] is None
    assert after["reasons"]["import_kwh"] == "statistics_gap"  # was no_input
    assert after["export_kwh"] is not None  # the other flow is repaired
    assert after["reasons"][fb.REPAIR_MARKER] == "repaired"


# AC-7 -------------------------------------------------------------------


def test_night_battery_plan_equal_with_and_without_p1_columns() -> None:
    before = build_and_solve(_night_problem(0.05))
    for values in ({}, {"p1_import_delta_kwh": 48.5, "p1_export_delta_kwh": 6.25}):
        day_history.encode_row(_row(**values))
        after = build_and_solve(_night_problem(0.05))
        assert float(before.charge_ac_kwh.sum()) > 0.0
        assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
        assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
        assert np.array_equal(before.soc_kwh, after.soc_kwh)
        assert before.emergency_floor_kwh == after.emergency_floor_kwh


def test_stored_values_do_not_change_with_the_p1_columns() -> None:
    plain = day_history.encode_row(_row())
    with_p1 = day_history.encode_row(
        _row(p1_import_delta_kwh=48.5, p1_export_delta_kwh=6.25)
    )
    skip = {*P1_COLUMNS, "reasons"}
    assert {k: v for k, v in plain.items() if k not in skip} == {
        k: v for k, v in with_p1.items() if k not in skip
    }


async def test_repair_names_the_reason_on_an_already_repaired_row(hass) -> None:
    """A row repaired before this change (marker set, reason generic) is reached."""
    row = {
        **day_history.encode_row(_row()),
        "date": "2027-03-05",
        "reasons": {"import_kwh": "no_input", fb.REPAIR_MARKER: "repaired"},
    }
    store = await _store(hass, {"2027-03-05": row})
    assert date(2027, 3, 5) in fb.repair_candidate_days(store, date(2027, 3, 10))
    gap = {IMP: [r for i, r in enumerate(_stats()[IMP]) if i not in range(96, 100)]}
    for expected in (1, 0):  # the second run has nothing left to name
        with patch(
            "homeassistant.components.recorder.get_instance",
            return_value=_Recorder(_stats(**gap)),
        ):
            assert (
                await fb.async_repair_finance_flows(_coord(_Hass(), store), NOW)
                == expected
            )
    after = store.get_row("2027-03-05")
    assert after["import_kwh"] is None  # reason-only: no value is written
    assert after["reasons"]["import_kwh"] == "statistics_gap"
    assert after["reasons"][fb.REPAIR_MARKER] == "repaired"
    assert date(2027, 3, 5) not in fb.repair_candidate_days(store, date(2027, 3, 10))


async def test_repaired_row_without_statistics_says_cause_unknown(hass) -> None:
    row = {
        **day_history.encode_row(_row()),
        "date": "2027-03-05",
        "reasons": {"import_kwh": "no_input", fb.REPAIR_MARKER: "repaired"},
    }
    store = await _store(hass, {"2027-03-05": row})
    with patch(
        "homeassistant.components.recorder.get_instance",
        return_value=_Recorder({}),
    ):
        await fb.async_repair_finance_flows(_coord(_Hass(), store), NOW)
    assert store.get_row("2027-03-05")["reasons"]["import_kwh"] == "cause_unknown"
