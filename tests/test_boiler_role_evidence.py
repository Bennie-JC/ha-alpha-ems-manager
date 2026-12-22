"""Boiler role evidence helper: stored quarters only, never a zero fill."""

from __future__ import annotations

from datetime import date, timedelta
from types import SimpleNamespace

from custom_components.alpha_ems_manager.ems_runtime.boiler_evidence import (
    boiler_role_evidence,
)

ROLES = {"boiler": ("sensor.a_power", "sensor.b_power")}
START = date(2026, 12, 1)


def _rec(offset: int, valid: int, kwh: float = 0.1, n: int = 96, role="boiler"):
    series = [kwh] * valid + [None] * (n - valid)
    return SimpleNamespace(
        day=START + timedelta(days=offset), interval_count=n, role_kwh={role: series}
    )


def test_no_boiler_role_is_none() -> None:
    assert boiler_role_evidence([_rec(0, 96)], {}, 7) is None
    assert boiler_role_evidence([_rec(0, 96)], None, 7) is None
    assert boiler_role_evidence([_rec(0, 96)], {"ev": ("sensor.x",)}, 7) is None


def test_role_without_records_has_null_values_not_zero() -> None:
    block = boiler_role_evidence([], ROLES, 7)
    assert block == {
        "sources": 2,
        "mapped": True,
        "first_day": None,
        "complete_days": 0,
        "kwh_last_7_days": None,
        "valid_quarters_last_7_days": None,
        "min_days_required": 7,
        "learned": None,
    }


def test_day_counts_without_boiler_series_are_skipped() -> None:
    block = boiler_role_evidence([_rec(0, 96, role="ev")], ROLES, 7)
    assert block["first_day"] is None and block["kwh_last_7_days"] is None


def test_three_and_eight_complete_days() -> None:
    three = boiler_role_evidence([_rec(i, 96) for i in range(3)], ROLES, 7)
    assert three["complete_days"] == 3
    assert three["first_day"] == "2026-12-01"
    eight = boiler_role_evidence([_rec(i, 96) for i in range(8)], ROLES, 7, True)
    assert eight["complete_days"] == 8 and eight["learned"] is True
    # Last 7 days only: 7 days x 96 quarters x 0.1 kWh.
    assert eight["valid_quarters_last_7_days"] == 7 * 96
    assert eight["kwh_last_7_days"] == round(7 * 96 * 0.1, 3)


def test_exact_80_percent_edge() -> None:
    # 96 * 0.8 = 76.8 -> 77 counts, 76 does not; 100 quarters: 80 counts, 79 not.
    assert boiler_role_evidence([_rec(0, 77)], ROLES, 7)["complete_days"] == 1
    assert boiler_role_evidence([_rec(0, 76)], ROLES, 7)["complete_days"] == 0
    assert boiler_role_evidence([_rec(0, 80, n=100)], ROLES, 7)["complete_days"] == 1
    assert boiler_role_evidence([_rec(0, 79, n=100)], ROLES, 7)["complete_days"] == 0
    assert (
        boiler_role_evidence([_rec(0, 80, n=100)], ROLES, 7)[
            "valid_quarters_last_7_days"
        ]
        == 80
    )


def test_gaps_are_never_counted_as_zero_and_nan_is_missing() -> None:
    rec = _rec(0, 10, kwh=0.5)
    rec.role_kwh["boiler"][10] = float("nan")
    block = boiler_role_evidence([rec], ROLES, 7)
    assert block["valid_quarters_last_7_days"] == 10
    assert block["kwh_last_7_days"] == 5.0


def test_garbage_never_raises_and_exposes_no_entity_id() -> None:
    bad = SimpleNamespace(day=None, interval_count=96, role_kwh={"boiler": [1.0]})
    assert boiler_role_evidence([bad], ROLES, 7) is None
    block = boiler_role_evidence([_rec(0, 96)], ROLES, 7)
    assert "sensor." not in repr(block)
