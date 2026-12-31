"""`role_gap_report`: per closed day, quarters missing a role measurement."""

from __future__ import annotations

import copy
from dataclasses import asdict
from datetime import date, timedelta
from unittest.mock import patch

import pytest

from custom_components.alpha_ems_manager.ems_runtime import load_models
from custom_components.alpha_ems_manager.ems_runtime.load_models import (
    _day_sums,
    role_gap_report,
)
from custom_components.alpha_ems_manager.storage import DayRecord

TODAY = date(2026, 3, 20)
FLEX = frozenset({"airco", "boiler"})


def _record(
    offset: int,
    airco_gaps: tuple[int, ...] | None = (),
    boiler_gaps: tuple[int, ...] | None = (),
    household_gaps: tuple[int, ...] = (),
) -> DayRecord:
    record = DayRecord(
        day=TODAY - timedelta(days=offset),
        tz_key="Europe/Amsterdam",
        interval_count=96,
        measured=[None if i in household_gaps else 0.1 for i in range(96)],
        ev=[None] * 96,
        ev_expected=[False] * 96,
    )
    for role, gaps in (("airco", airco_gaps), ("boiler", boiler_gaps)):
        if gaps is not None:
            record.role_kwh[role] = [None if i in gaps else 0.01 for i in range(96)]
    return record


CASES = {
    "complete": _record(1),
    "airco_1_gap": _record(1, airco_gaps=(7,)),
    "boiler_5_gaps": _record(1, boiler_gaps=(3, 4, 5, 6, 90)),
    "airco_10_gaps": _record(1, airco_gaps=tuple(range(20, 30))),
    "role_absent": _record(1, boiler_gaps=None),
    "household_gap": _record(1, household_gaps=(2,)),
}


@pytest.mark.parametrize("name", list(CASES))
def test_base_valid_equals_live_rule(name: str) -> None:
    record = CASES[name]
    day = role_gap_report([record], FLEX, TODAY)["per_day"][0]
    assert day["base_valid"] == (_day_sums(record, FLEX)[0] is not None)


def test_order_and_fields() -> None:
    report = role_gap_report(
        [CASES["airco_10_gaps"], _record(2, boiler_gaps=None)], FLEX, TODAY
    )
    old, new = report["per_day"]
    assert (old["day"], new["day"]) == ("2026-03-18", "2026-03-19")
    assert new["roles"]["airco"] == {
        "missing_quarters": 10,
        "reason": "quarters_not_recorded",
        "first_missing_slot": 20,
        "last_missing_slot": 29,
    }
    assert new["roles"]["boiler"]["reason"] == "none"
    assert new["roles"]["boiler"]["first_missing_slot"] is None
    assert old["roles"]["boiler"] == {
        "missing_quarters": 96,
        "reason": "role_absent",
        "first_missing_slot": 0,
        "last_missing_slot": 95,
    }
    assert new["interval_count"] == 96 and new["household_missing_quarters"] == 0


def test_today_excluded_and_cap_of_30_newest_last() -> None:
    records = [_record(i) for i in range(0, 41)] + [_record(-1)]
    report = role_gap_report(records, FLEX, TODAY)
    days = [d["day"] for d in report["per_day"]]
    assert report["days_total"] == 30 == len(days)
    assert days == sorted(days)
    assert days[-1] == "2026-03-19" and days[0] == "2026-02-18"
    assert TODAY.isoformat() not in days


def test_summary_and_histogram() -> None:
    records = [
        CASES["complete"],
        _record(2, airco_gaps=(1,)),
        _record(3, boiler_gaps=(1,)),
        _record(4, airco_gaps=(1, 2), household_gaps=(9,)),
        _record(5, household_gaps=(9,)),
    ]
    report = role_gap_report(records, FLEX, TODAY)
    assert report["days_total"] == 5
    assert report["days_base_invalid"] == 4
    assert report["days_invalid_by_role_gaps_only"] == 2
    assert report["missing_quarters_histogram"] == {"0": 2, "1": 2, "2": 1}
    assert sum(report["missing_quarters_histogram"].values()) == report["days_total"]


def test_empty_input() -> None:
    report = role_gap_report([], FLEX, TODAY)
    assert report["days_total"] == 0 and report["missing_quarters_histogram"] == {}


def test_records_not_mutated() -> None:
    records = list(CASES.values())
    snapshot = copy.deepcopy([asdict(r) for r in records])
    role_gap_report(records, FLEX, TODAY)
    assert [asdict(r) for r in records] == snapshot


def test_no_restart_reason_and_independent_of_restart_count() -> None:
    records = list(CASES.values())
    first = role_gap_report(records, FLEX, TODAY)
    with patch.object(load_models, "_LOGGER"):
        second = role_gap_report(records, FLEX, TODAY)
    assert first == second
    reasons = {r["reason"] for d in first["per_day"] for r in d["roles"].values()}
    assert reasons == {"none", "quarters_not_recorded", "role_absent"}
    assert "restart" not in repr(first)


@pytest.mark.asyncio
async def test_in_diagnostics_report_and_exception_gives_none(
    hass, setup_integration
) -> None:
    from custom_components.alpha_ems_manager import diagnostics

    report = await diagnostics.async_get_config_entry_diagnostics(
        hass, setup_integration
    )
    assert "role_gap_report" in report
    assert report["role_gap_report"]["days_total"] >= 0

    def boom(*_a, **_k):
        raise RuntimeError("x")

    with patch.object(diagnostics, "role_gap_report", boom):
        report = await diagnostics.async_get_config_entry_diagnostics(
            hass, setup_integration
        )
    assert report["role_gap_report"] is None
