"""The daily boiler export (#4908) is read-side only and never changes the plan.

Mode: shadow. Synthetic stores only.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import numpy as np

from custom_components.alpha_ems_manager.const import (
    BOILER_EXPORT_MAX_DAYS,
    SHADOW_LOG_RETENTION_DAYS,
)
from custom_components.alpha_ems_manager.diagnostics import _shadow_log_block
from custom_components.alpha_ems_manager.ems.insight import shadow_log as sl
from custom_components.alpha_ems_manager.ems.insight.shadow_log import (
    BOILER_EXPORT_MAX_BYTES,
    boiler_days,
    build_row,
    summarise,
)
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve

from .test_investment_plan_unchanged import _night_problem, _wear

_T0 = datetime(2030, 1, 1, 0, 0, tzinfo=UTC)


def _store(days: int, windows: int, *, quarters: int = 2) -> list[dict]:
    """``windows`` windows per day, each ``quarters`` long, with gaps between."""
    rows = []
    for d in range(days):
        for w in range(windows):
            start = _T0 + timedelta(days=d, minutes=15 * (w * (quarters + 1)))
            for k in range(quarters):
                rows.append(
                    build_row(
                        start + timedelta(minutes=15 * k),
                        "boiler",
                        0.5,
                        0.4,
                        0.2 + 0.01 * w,
                        simultaneity={"ev_charging": w == 0},
                    )
                )
    return rows


def test_day_cap_equals_retention() -> None:
    assert BOILER_EXPORT_MAX_DAYS == SHADOW_LOG_RETENTION_DAYS


def test_full_retention_at_twelve_windows_is_exported_completely() -> None:
    rows = _store(SHADOW_LOG_RETENTION_DAYS, 12)
    assert len(rows) <= 1359 + 400
    block = boiler_days(rows, max_days=BOILER_EXPORT_MAX_DAYS)
    assert len(block["days"]) == 14 and block["days_dropped"] == 0
    assert all(len(d["windows"]) == 12 for d in block["days"].values())
    assert all(d["windows_dropped"] == 0 for d in block["days"].values())
    assert len(json.dumps(block, separators=(",", ":"))) <= BOILER_EXPORT_MAX_BYTES
    day = block["days"]["2030-01-01"]
    assert day["kwh"] == 12.0 and day["on_quarters"] == 24
    first = day["windows"][0]
    assert first["quarters"] == 2 and first["kwh"] == 1.0
    assert first["price"] == 0.2 and first["ev"] is True
    assert day["windows"][1]["ev"] is False


def test_large_store_stays_within_byte_cap() -> None:
    rows = _store(14, 12, quarters=1) + _store(14, 12, quarters=2)
    block = boiler_days(rows)
    assert len(json.dumps(block, separators=(",", ":"))) <= BOILER_EXPORT_MAX_BYTES


def test_tiny_byte_cap_drops_oldest_days_first() -> None:
    rows = _store(5, 3)
    one = len(json.dumps(boiler_days(rows[-6:])["days"], separators=(",", ":")))
    block = boiler_days(rows, max_bytes=one + 200)
    keys = list(block["days"])
    assert keys and keys == sorted(keys)
    assert keys[-1] == "2030-01-05"
    assert block["days_dropped"] == 5 - len(keys) > 0
    assert boiler_days(rows, max_bytes=10) == {"days": {}, "days_dropped": 5}


def test_more_than_twelve_windows_reports_windows_dropped() -> None:
    block = boiler_days(_store(1, 15))
    day = block["days"]["2030-01-01"]
    assert len(day["windows"]) == 12 and day["windows_dropped"] == 3
    assert day["windows"][-1]["price"] == 0.34  # newest kept


def test_window_price_is_kwh_weighted_and_gap_splits() -> None:
    rows = [
        build_row(_T0, "boiler", 1.0, None, 0.1),
        build_row(_T0 + timedelta(minutes=15), "boiler", 3.0, None, 0.3),
        build_row(_T0 + timedelta(minutes=45), "boiler", 0.0, None, 0.3),
        build_row(_T0 + timedelta(minutes=60), "boiler", 1.0, None, None),
        build_row(_T0 + timedelta(minutes=75), "ev", 9.0, None, 0.3),
    ]
    day = boiler_days(rows)["days"]["2030-01-01"]
    assert [w["quarters"] for w in day["windows"]] == [2, 1]
    assert day["windows"][0]["price"] == 0.25
    assert day["windows"][1]["price"] is None
    assert "ev" not in day["windows"][0]
    assert boiler_days([]) == {"days": {}, "days_dropped": 0}


def test_summary_keys_unchanged_and_wired_into_diagnostics() -> None:
    rows = _store(2, 2)
    assert set(summarise(rows, 14.0)) == {
        "entries",
        "days_covered",
        "unknown",
        "retention_days_effective",
        "recent",
    }

    class _Store:
        def __init__(self, r: list[dict]) -> None:
            self.rows = r

        def summary(self) -> dict:
            return summarise(self.rows, 14.0)

    class _Coord:
        shadow_log_store = _Store(rows)

    block = _shadow_log_block(_Coord())  # type: ignore[arg-type]
    assert len(block["recent"]) == sl.RECENT_ROWS
    assert len(block["boiler_days"]["days"]) == 2
    empty = _shadow_log_block(type("C", (), {})())  # type: ignore[arg-type]
    assert empty["boiler_days"] == {"days": {}, "days_dropped": 0}


def test_night_plan_identical_with_and_without_daily_export() -> None:
    wear = _wear({}).eur_per_dc_kwh
    before = build_and_solve(_night_problem(wear))
    boiler_days(_store(3, 4))
    after = build_and_solve(_night_problem(wear))
    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh
