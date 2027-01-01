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


# --- fix register (#5125) ---

import pytest  # noqa: E402

from custom_components.alpha_ems_manager.ems.insight.recurring_faults import (  # noqa: E402
    GAP_CAUSE_MAP,
    fix_register_report,
    gap_cause,
)

_FIX = [
    {
        "fix_id": "f1",
        "version": "1.0.0",
        "cause": "not_executed",
        "start_day": "2026-12-15",
    }
]


def _span(first: date, n: int, cause_days=(), cause="not_executed"):
    from datetime import timedelta

    out = []
    for i in range(n):
        d = first + timedelta(days=i)
        out.append(_day(d.isoformat(), {cause: 0.3} if i in cause_days else None))
    return out


def _report(before_hits, after_hits, after_n=14, before_n=14):
    days = _span(date(2026, 12, 1), before_n, before_hits) + _span(
        date(2026, 12, 15), after_n, after_hits
    )
    return fix_register_report(days, register=_FIX)["fix_register"][0]


def test_cause_before_and_absent_after_is_reduced_with_both_frequencies() -> None:
    e = _report(before_hits=(0, 3, 6, 9), after_hits=())
    assert e["verdict"] == "reduced"
    assert e["before"] == {"days_with_cause": 4, "days_known": 14}
    assert e["after"] == {"days_with_cause": 0, "days_known": 14}
    assert e["return"] is False


@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        ("charge_not_started", "not_commanded"),
        ("start_refused", "not_commanded"),
        ("export_not_armed", "not_commanded"),
        ("quarter_not_opened", "not_commanded"),
        ("early_stop", "not_executed"),
        ("campaign_end", None),
        ("restored_run", None),
        ("tick_return", None),
        ("booking_skip", None),
    ],
)
def test_gap_kind_maps_to_cause_or_is_unmapped(kind, expected) -> None:
    assert gap_cause(kind, "any_reason") == expected
    out = fix_register_report(
        [], gaps_by_day={"2026-12-20": {kind: {"r": 2}}}, register=[]
    )
    assert out["unmapped_gaps"] == (0 if expected else 2)


def test_gap_map_only_uses_known_causes_and_override_wins() -> None:
    from custom_components.alpha_ems_manager.ems.insight.day_history import (
        FAULT_CAUSES,
    )

    assert set(GAP_CAUSE_MAP.values()) <= set(FAULT_CAUSES)
    assert (
        gap_cause("early_stop", "x", {("early_stop", "x"): "hold_leak"}) == "hold_leak"
    )
    assert (
        gap_cause("early_stop", "y", {("early_stop", "x"): "hold_leak"})
        == "not_executed"
    )


def test_unmapped_gap_creates_no_cause_and_gap_days_count_as_known() -> None:
    gaps = {f"2026-12-{d:02d}": {"early_stop": {"r": 1}} for d in range(1, 29)}
    gaps["2026-12-20"] = {"campaign_end": {"r": 3}}
    out = fix_register_report([], gaps_by_day=gaps, register=_FIX)
    e = out["fix_register"][0]
    assert out["unmapped_gaps"] == 3
    assert e["before"]["days_with_cause"] == 14
    assert e["after"]["days_with_cause"] == 13  # the campaign_end day is no cause


def test_two_days_in_first_seven_after_fix_flags_return() -> None:
    e = _report(before_hits=(0, 1, 2, 3, 4, 5), after_hits=(2, 6))
    assert e["return"] is True
    assert (
        _report((0, 1, 2), after_hits=(2, 7))["return"] is False
    )  # 2nd hit past day 7
    assert _report((0, 1, 2), after_hits=(2,))["return"] is False


def test_too_few_days_gives_insufficient_days_not_a_verdict() -> None:
    e = _report(before_hits=(0, 1), after_hits=(0, 1), after_n=6)
    assert e["verdict"] == "insufficient_days"
    assert e["return"] is None
    e = _report(before_hits=(0, 1), after_hits=(), before_n=6)
    assert e["verdict"] == "insufficient_days"


def test_output_without_register_entry_keeps_existing_keys() -> None:
    days = [
        _day("2026-12-09", {"not_executed": 0.4}),
        _day("2026-12-10", {"not_executed": 0.5}),
    ]
    out = recurring_faults(days)
    assert out["fix_register"] == [] and out["unmapped_gaps"] == 0
    legacy = {
        k: v for k, v in out.items() if k not in ("fix_register", "unmapped_gaps")
    }
    assert set(legacy) == {
        "window_days",
        "min_days",
        "days_in_window",
        "days_unknown",
        "causes",
        "reason",
    }
    assert legacy["causes"][0]["flagged"] is True


def test_register_through_recurring_faults_with_gaps(monkeypatch) -> None:
    from custom_components.alpha_ems_manager.ems.insight import recurring_faults as rf

    monkeypatch.setattr(rf, "FIX_REGISTER", tuple(_FIX))
    gaps = {f"2026-12-{d:02d}": {"early_stop": {"r": 1}} for d in range(1, 15)}
    gaps.update({f"2026-12-{d:02d}": {} for d in range(15, 29)})
    out = recurring_faults([], gaps_by_day=gaps)
    assert out["fix_register"][0]["verdict"] == "reduced"


# --- charge_while_plan_hold (record only) ---


def _hold_sections(plan="hold", plain=0.51, executed=None):
    sections = {
        "quarter_history": {
            "quarters": {
                "04:30": {"planned_action": plan, "measured_battery_kwh": plain}
            }
        }
    }
    if executed is not None:
        sections["execution"] = {
            "quarters": {"04:30": {"measured_battery_kwh": executed}}
        }
    return sections


def _codes(day, sections, **kw):
    from custom_components.alpha_ems_manager.ems.insight.recurring_faults import (
        charge_while_hold_quarters,
    )

    n = charge_while_hold_quarters(sections)
    out = recurring_faults([day], hold_charge_by_day={day.date: n}, **kw)
    return _one(out, "unclassified")["reason_codes"], out


def test_charge_while_plan_hold_code_and_totals_unchanged() -> None:
    day = _day("2026-12-10", missed=0.9)
    codes, out = _codes(day, _hold_sections())
    assert codes == {"charge_while_plan_hold": 1}
    base = _one(recurring_faults([day]), "unclassified")
    assert _one(out, "unclassified")["total_eur"] == base["total_eur"] == 0.9
    for key in ("days_with_cause", "annualised_eur", "flagged"):
        assert _one(out, "unclassified")[key] == base[key]
    partly = _day("2026-12-10", {"hold_leak": 0.2}, missed=0.9)
    assert _codes(partly, _hold_sections())[0] == {"charge_while_plan_hold": 1}


def test_charge_while_plan_hold_not_counted_cases() -> None:
    nc = {"value": None, "label": "x", "reason": "no data"}
    for sections in (
        _hold_sections("self_consume", 0.51),
        _hold_sections("hold", 0.1),
        _hold_sections("hold", None, nc),
        _hold_sections("hold", None, {"value": True, "label": "x"}),
        _hold_sections("hold", True),
        {},
        None,
        {"quarter_history": "bad"},
    ):
        day = _day("2026-12-10", missed=0.9)
        assert _codes(day, sections)[0] == {"no_cause_recorded": 1}


def test_charge_while_plan_hold_execution_fallback_counts() -> None:
    day = _day("2026-12-10", missed=0.9)
    sections = _hold_sections("hold", None, {"value": 0.51, "label": "x"})
    assert _codes(day, sections)[0] == {"charge_while_plan_hold": 1}


def test_charge_while_plan_hold_keeps_fault_causes_unavailable() -> None:
    day = _day("2026-12-10", reason="split_unavailable", missed=0.9)
    assert _codes(day, _hold_sections())[0] == {"fault_causes_unavailable": 1}


def _strip(o):
    return [{k: v for k, v in c.items() if k != "reason_codes"} for c in o["causes"]]


def test_hold_charge_mapping_never_changes_causes() -> None:
    days = [
        _day("2026-12-09", {"hold_leak": 0.2}, missed=0.9),
        _day("2026-12-10", missed=0.9),
    ]
    plain = recurring_faults(days)
    fed = recurring_faults(days, hold_charge_by_day={"2026-12-10": 2, "2026-12-09": 1})
    assert _strip(plain) == _strip(fed)


def _gap_sections(*codes):
    return {
        "execution": {
            "quarters": {
                f"{i:02d}:00": {"execution_gap": c} for i, c in enumerate(codes)
            }
        }
    }


def test_gap_code_counts_on_unclassified_entry() -> None:
    from custom_components.alpha_ems_manager.ems.insight.recurring_faults import (
        execution_gap_code_counts,
    )

    days = [
        _day("2026-12-09", missed=0.3, reason="regret_not_computed"),
        _day("2026-12-10", missed=0.9, reason="regret_not_computed"),
    ]
    counts = execution_gap_code_counts(
        _gap_sections("hold_leak", "not_executed", "hold_leak", None, "bogus")
    )
    assert counts == {"hold_leak": 2, "not_executed": 1}
    base = recurring_faults(days)
    fed = recurring_faults(
        days, gap_codes_by_day={"2026-12-09": counts, "2026-12-10": {"hold_leak": 1}}
    )
    assert _one(fed, "unclassified")["gap_code_counts"] == {
        "hold_leak": 3,
        "not_executed": 1,
    }
    assert "gap_code_counts" not in _one(base, "unclassified")
    for key in ("annualised_eur", "total_eur", "flagged", "reason_codes"):
        assert _one(fed, "unclassified")[key] == _one(base, "unclassified")[key]


def test_gap_code_counts_malformed_or_pruned_is_empty() -> None:
    from custom_components.alpha_ems_manager.ems.insight.recurring_faults import (
        execution_gap_code_counts,
    )

    for bad in (None, {}, {"execution": None}, {"execution": {"quarters": []}}, 5):
        assert execution_gap_code_counts(bad) == {}
    days = [_day("2026-12-10", missed=0.9, reason="x")]
    out = recurring_faults(
        days, gap_codes_by_day={"2026-12-10": "junk", "2026-12-11": {"hold_leak": 1}}
    )
    assert "gap_code_counts" not in _one(out, "unclassified")
