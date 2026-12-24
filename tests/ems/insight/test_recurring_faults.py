"""Tests for the recurring execution fault flag (pure)."""

from __future__ import annotations

from datetime import date

from custom_components.alpha_ems_manager.ems.insight.day_history import FinanceDay
from custom_components.alpha_ems_manager.ems.insight.recurring_faults import (
    recurring_faults,
)


def _day(d: str, causes=None, reason: str = "") -> FinanceDay:
    return FinanceDay(
        date=d,
        fault_causes=dict(causes or {}),
        reasons={"fault_causes": reason} if reason else {},
    )


def _one(out: dict, code: str = "not_executed") -> dict:
    return next(c for c in out["causes"] if c["cause"] == code)


def test_two_days_flagged_and_annualised_is_mean_times_365() -> None:
    out = recurring_faults(
        [
            _day("2026-12-09", {"not_executed": 0.40}),
            _day("2026-12-10", {"not_executed": 0.52}),
        ]
    )
    c = _one(out)
    assert c["days_with_cause"] == 2
    assert c["mean_eur_per_day"] == 0.46
    assert c["annualised_eur"] == round(0.46 * 365, 2) == 167.9
    assert c["flagged"] is True
    assert out["reason"] is None


def test_single_day_listed_not_flagged() -> None:
    out = recurring_faults([_day("2026-12-10", {"not_commanded": 1.0})])
    c = _one(out, "not_commanded")
    assert (c["days_with_cause"], c["flagged"]) == (1, False)


def test_no_eur_threshold_tiny_cause_flagged() -> None:
    out = recurring_faults(
        [
            _day("2026-12-09", {"discharged_instead": 0.02}),
            _day("2026-12-10", {"discharged_instead": 0.02}),
        ]
    )
    c = _one(out, "discharged_instead")
    assert c["flagged"] is True
    assert c["annualised_eur"] == 7.3


def test_unknown_days_counted_not_zero() -> None:
    out = recurring_faults(
        [
            _day("2026-12-08", {"not_executed": 1.0}),
            _day("2026-12-09", reason="split_unavailable"),
            _day("2026-12-10", {"not_executed": 3.0}),
        ]
    )
    assert out["days_unknown"] == 1
    c = _one(out)
    # mean over the 2 known days with the cause, the unknown day is not a 0
    assert c["mean_eur_per_day"] == 2.0
    assert c["days_with_cause"] == 2


def test_clean_day_without_reason_is_not_unknown_and_zero_is_no_cause() -> None:
    out = recurring_faults(
        [_day("2026-12-09"), _day("2026-12-10", {"not_executed": 0.0})]
    )
    assert out["days_unknown"] == 0
    assert out["causes"] == []
    assert out["reason"] == "no fault cause in the window"
    assert out["days_in_window"] == 2


def test_seven_days_all_with_cause() -> None:
    rows = [_day(f"2026-12-{n:02d}", {"not_executed": 1.0}) for n in range(4, 11)]
    c = _one(recurring_faults(rows))
    assert c["days_with_cause"] == 7
    assert c["total_eur"] == 7.0
    assert c["annualised_eur"] == 365.0


def test_window_edge_eighth_day_excluded() -> None:
    rows = [
        _day("2026-12-03", {"not_executed": 1.0}),  # 8th date back: outside
        _day("2026-12-04", {"not_executed": 1.0}),  # 7th date: inside
        _day("2026-12-10", {"not_executed": 1.0}),
    ]
    c = _one(recurring_faults(rows))
    assert c["days_with_cause"] == 2
    only_old = recurring_faults(
        [_day("2026-12-03", {"not_executed": 1.0}), _day("2026-12-10")]
    )
    assert only_old["causes"] == []


def test_reference_date_ignores_later_rows() -> None:
    rows = [_day("2026-12-09", {"not_executed": 1.0}), _day("2026-12-12")]
    out = recurring_faults(rows, date(2026, 12, 9))
    assert _one(out)["days_with_cause"] == 1
    assert out["days_in_window"] == 1


def test_empty_gives_empty_list_and_reason() -> None:
    out = recurring_faults([])
    assert out["causes"] == []
    assert out["reason"] == "no sealed finance days stored yet"


def test_window_parameter_default_is_seven_and_override_widens() -> None:
    rows = [_day(f"2026-12-{d:02d}", {"not_executed": 1.0}) for d in range(1, 21)]
    default = recurring_faults(rows)
    assert default["window_days"] == 7 and default["days_in_window"] == 7
    wide = recurring_faults(rows, window_days=14)
    assert wide["window_days"] == 14 and wide["days_in_window"] == 14
    assert recurring_faults([], window_days=30)["window_days"] == 30


def test_hold_leak_flagged_at_two_days_without_eur_minimum() -> None:
    out = recurring_faults(
        [
            _day("2026-12-23", {"hold_leak": 0.08}),
            _day("2026-12-24", {"hold_leak": 0.08}),
        ]
    )
    c = _one(out, "hold_leak")
    assert c["days_with_cause"] == 2
    assert c["annualised_eur"] == 29.2
    assert c["flagged"] is True
