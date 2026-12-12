"""Measure the JSON size of the forecast-error archive on the invented seed.

Measurement only (S3, review correction 8): nothing here adds a store. The sizes
come from the invented beta.59 set (``tests/fixtures/beta59/seed.py``), so they
approximate real ones; ``docs/ems-beta60/S3_MEASUREMENT.md`` records the numbers.
"""

from __future__ import annotations

import json
from datetime import date
from typing import Any

from tests.fixtures.beta59 import seed

#: Candidate S3 row bound: quarters per day x lead buckets x forecast families.
MAX_QUARTERS = 100  # the longest local day (autumn DST change)
NOMINAL_QUARTERS = 96
LEAD_BUCKETS = 3
FAMILIES = 4
ROW_BOUND_PER_DAY = NOMINAL_QUARTERS * LEAD_BUCKETS * FAMILIES


def _size(value: Any) -> int:
    """Bytes of the compact, deterministic JSON form (as the seed writes it)."""
    return len(json.dumps(value, sort_keys=True, separators=(",", ":")).encode())


def _documents() -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    files = seed.build_set("healthy")
    index = json.loads(files[seed.KEY_FORECAST_INDEX])["data"]
    months = {
        key.rsplit(".", 1)[1]: json.loads(raw)["data"]
        for key, raw in files.items()
        if key.startswith(f"{seed.DOMAIN}.{seed.ENTRY_ID}.forecast.")
    }
    return index, months


def _candidate_rows(day_entry: dict[str, Any]) -> list[list[Any]]:
    """Worst-case candidate rows of one day.

    One row per (target quarter, lead bucket, family): ``[quarter, lead, family,
    forecast, actual]``. The seed holds two issuances of one family, so its
    values are reused across every lead bucket and family. The row count and
    value width are representative, the values themselves are not.
    """
    snapshot = day_entry["s"][0]
    actual = day_entry["o"]["a"]
    rows = []
    for quarter in range(len(actual)):
        for lead in range(LEAD_BUCKETS):
            for family in range(FAMILIES):
                rows.append(
                    [quarter, lead, family, snapshot["p"][quarter], actual[quarter]]
                )
    return rows


def measure() -> dict[str, Any]:
    """Return every measured size (bytes) and count of the seeded forecast days."""
    index, months = _documents()
    sum_per_day = {day: _size(row["sum"]) for day, row in index["days"].items()}
    outcome_per_day: dict[str, int] = {}
    row_bytes_per_day: dict[str, int] = {}
    rows_per_day: dict[str, int] = {}
    sum_per_month: dict[str, int] = {}
    outcome_per_month: dict[str, int] = {}
    rows_per_month: dict[str, int] = {}
    for month, data in months.items():
        for day, entry in data["days"].items():
            outcome_per_day[day] = _size(entry["o"])
            rows = _candidate_rows(entry)
            rows_per_day[day] = len(rows)
            row_bytes_per_day[day] = _size(rows)
        month_days = list(data["days"])
        sum_per_month[month] = sum(sum_per_day[d] for d in month_days)
        outcome_per_month[month] = sum(outcome_per_day[d] for d in month_days)
        rows_per_month[month] = sum(row_bytes_per_day[d] for d in month_days)
    return {
        "days": sorted(outcome_per_day),
        "sum_per_day": sum_per_day,
        "outcome_per_day": outcome_per_day,
        "rows_per_day": rows_per_day,
        "row_bytes_per_day": row_bytes_per_day,
        "sum_per_month": sum_per_month,
        "outcome_per_month": outcome_per_month,
        "row_bytes_per_month": rows_per_month,
    }


def test_sizes_are_measured_per_day_and_per_month() -> None:
    result = measure()
    days = result["days"]
    assert len(days) == seed.FORECAST_DAYS
    assert set(result["sum_per_day"]) >= set(days)
    assert all(result["outcome_per_day"][d] > 0 for d in days)
    assert all(result["sum_per_day"][d] > 0 for d in days)
    # A month partition is the sum of its days.
    assert sum(result["outcome_per_month"].values()) == sum(
        result["outcome_per_day"].values()
    )
    assert sum(result["sum_per_month"].values()) == sum(
        result["sum_per_day"][d] for d in days
    )
    assert len(result["outcome_per_month"]) >= 2


def test_candidate_row_count_stays_within_the_stated_bound() -> None:
    assert ROW_BOUND_PER_DAY == 96 * 3 * 4
    result = measure()
    for day, count in result["rows_per_day"].items():
        quarters = seed.quarters_of(date.fromisoformat(day))
        assert count == quarters * LEAD_BUCKETS * FAMILIES
        assert count <= MAX_QUARTERS * LEAD_BUCKETS * FAMILIES
    assert max(result["rows_per_day"].values()) <= 1200
    # The nominal 96-quarter day sits exactly on the documented bound.
    assert ROW_BOUND_PER_DAY in result["rows_per_day"].values()


def test_the_measurement_is_deterministic() -> None:
    assert measure() == measure()
