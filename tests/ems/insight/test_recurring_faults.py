"""Tests for the recurring execution fault flag (pure)."""

from __future__ import annotations

from datetime import date

from custom_components.alpha_ems_manager.ems.insight.day_history import FinanceDay
from custom_components.alpha_ems_manager.ems.insight.recurring_faults import (
    recurring_faults,
)


def _day(d: str, causes=None, reason: str = "", missed=None) -> FinanceDay:
    return FinanceDay(
        date=d,
        missed_execution_eur=missed,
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


def test_unclassified_is_regret_minus_stored_causes() -> None:
    out = recurring_faults([_day("2026-12-10", {"hold_leak": 0.36}, missed=0.80)])
    c = _one(out, "unclassified")
    assert c["total_eur"] == 0.44
    assert c["days_with_cause"] == 1 and c["flagged"] is False
    assert _one(out, "hold_leak")["total_eur"] == 0.36


def test_unclassified_full_when_no_stored_causes() -> None:
    out = recurring_faults([_day("2026-12-10", missed=0.60)])
    assert _one(out, "unclassified")["total_eur"] == 0.6


def test_unclassified_skips_unknown_regret_and_keeps_days_unknown() -> None:
    out = recurring_faults(
        [
            _day("2026-12-09", reason="split_unavailable"),
            _day("2026-12-10", {"not_executed": 1.0}),
        ]
    )
    assert [c["cause"] for c in out["causes"]] == ["not_executed"]
    assert out["days_unknown"] == 1


def test_unclassified_zero_or_negative_remainder_not_counted() -> None:
    out = recurring_faults(
        [
            _day("2026-12-09", {"not_executed": 0.5}, missed=0.5),
            _day("2026-12-10", {"not_executed": 0.9}, missed=0.5),
            _day("2026-12-11", missed=0.0),
        ]
    )
    assert [c["cause"] for c in out["causes"]] == ["not_executed"]


def test_unclassified_flagged_from_two_days_and_annualised() -> None:
    out = recurring_faults(
        [_day("2026-12-09", missed=0.02), _day("2026-12-10", missed=0.04)]
    )
    c = _one(out, "unclassified")
    assert c["flagged"] is True
    assert c["mean_eur_per_day"] == 0.03
    assert c["annualised_eur"] == round(0.03 * 365, 2) == 10.95


def test_unclassified_with_named_cause_lists_both_and_stored_unchanged() -> None:
    days = [
        _day("2026-12-09", {"hold_leak": 0.3}, missed=0.5),
        _day("2026-12-10", {"hold_leak": 0.2}, missed=0.7),
    ]
    before = [dict(d.fault_causes) for d in days]
    out = recurring_faults(days)
    assert [c["cause"] for c in out["causes"]] == ["hold_leak", "unclassified"]
    assert _one(out, "hold_leak")["total_eur"] == 0.5
    assert _one(out, "unclassified")["total_eur"] == 0.7
    assert [d.fault_causes for d in days] == before


def test_only_unclassified_with_unknown_days_has_no_reason() -> None:
    out = recurring_faults(
        [
            _day("2026-12-09", reason="split_unavailable"),
            _day("2026-12-10", missed=0.6),
        ]
    )
    assert out["days_unknown"] == 1
    assert out["reason"] is None
    assert [c["cause"] for c in out["causes"]] == ["unclassified"]


def test_unclassified_reason_codes_one_day_per_code() -> None:
    from custom_components.alpha_ems_manager.ems.insight.recurring_faults import (
        UNCLASSIFIED_REASON_CODES,
    )

    for day, code in (
        (
            _day("2026-12-10", reason="split_unavailable", missed=0.6),
            "fault_causes_unavailable",
        ),
        (_day("2026-12-10", missed=0.6), "no_cause_recorded"),
        (_day("2026-12-10", {"hold_leak": 0.2}, missed=0.6), "partly_attributed"),
    ):
        entry = _one(recurring_faults([day]), "unclassified")
        assert entry["reason_codes"] == {code: 1}
        assert code in UNCLASSIFIED_REASON_CODES


def test_unclassified_reason_codes_sum_to_days_and_known_causes_unchanged() -> None:
    days = [
        _day("2026-12-08", reason="split_unavailable", missed=0.6),
        _day("2026-12-09", missed=0.4),
        _day("2026-12-10", missed=0.5),
        _day("2026-12-11", {"hold_leak": 0.2}, missed=0.6),
        _day("2026-12-12", {"hold_leak": 0.3}, missed=0.3),
    ]
    out = recurring_faults(days)
    entry = _one(out, "unclassified")
    assert entry["reason_codes"] == {
        "fault_causes_unavailable": 1,
        "no_cause_recorded": 2,
        "partly_attributed": 1,
    }
    assert sum(entry["reason_codes"].values()) == entry["days_with_cause"]
    assert _one(out, "hold_leak") == {
        "cause": "hold_leak",
        "days_with_cause": 2,
        "total_eur": 0.5,
        "mean_eur_per_day": 0.25,
        "annualised_eur": 91.25,
        "flagged": True,
    }
