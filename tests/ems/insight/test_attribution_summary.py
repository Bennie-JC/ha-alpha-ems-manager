"""Per-day attribution summary and recurring categories."""

from __future__ import annotations

from datetime import date

from custom_components.alpha_ems_manager.ems.insight.attribution_summary import (
    day_summary,
    recurring_categories,
)
from custom_components.alpha_ems_manager.ems.insight.regret_attribution import (
    CATEGORIES,
    build_attribution,
    unavailable_attribution,
)


def _section(**eur: float) -> dict:
    cats = {c: {"value": eur.get(c, 0.0)} for c in CATEGORIES}
    cats["non_executable"] = {"value": None, "reason": "no_signal"}
    return {
        "split": "computed",
        "reason": None,
        "categories": cats,
        "quarters": {
            "00:00": {c: eur.get(c, 0.0) for c in CATEGORIES},
            "00:15": dict.fromkeys(CATEGORIES, 0.0),
        },
    }


def _day(d: int, **eur: float) -> dict:
    return day_summary(_section(**eur), f"2026-03-{d:02d}")


def _cat(block: dict, name: str) -> dict | None:
    return next((c for c in block["categories"] if c["category"] == name), None)


def test_day_summary_values_share_and_quarters() -> None:
    s = day_summary(_section(price=1.0, unknown=1.0), "2026-03-01")
    assert s["status"] == "computed"
    assert s["regret_eur"] == 2.0
    assert s["categories"]["price"] == 1.0
    assert s["categories"]["non_executable"] is None
    assert s["unknown_share"] == 0.5
    assert s["quarters"]["price"] == 1
    assert s["quarters"]["unknown"] == 1


def test_unavailable_section_has_reason_and_no_category_values() -> None:
    s = day_summary(unavailable_attribution("no_prices"), "2026-03-01")
    assert s["status"] == "unavailable"
    assert s["reason"] == "no_prices"
    assert s["categories"] == dict.fromkeys(CATEGORIES)
    assert s["regret_eur"] is None
    assert s["unknown_share"] is None
    assert not any(s["quarters"].values())


def test_day_summary_unavailable_is_unknown_never_zero() -> None:
    for sec in (unavailable_attribution("no_prices"), None, "x"):
        s = day_summary(sec, "2026-03-01")
        assert s["status"] == "unavailable"
        assert s["regret_eur"] is None
        assert all(v is None for v in s["categories"].values())
    assert day_summary(unavailable_attribution("no_prices"))["reason"] == "no_prices"


def test_day_summary_of_build_attribution_roundtrip() -> None:
    regret = {
        "split": "computed",
        "quarters": {
            "00:00": {"execution": 1.0, "forecast": 0.0, "model_threshold": 0.5}
        },
    }
    s = day_summary(build_attribution(regret, {}), "2026-03-01")
    assert s["categories"]["execution"] == 1.0
    assert s["categories"]["model"] == 0.5


def test_flag_at_two_days_not_at_one() -> None:
    block = recurring_categories(
        [_day(1, price=1.0), _day(2, price=2.0, execution=1.0)]
    )
    assert _cat(block, "price")["flagged"] is True
    assert _cat(block, "price")["days_with_category"] == 2
    assert _cat(block, "price")["total_eur"] == 3.0
    assert _cat(block, "price")["annualised_eur"] == round(1.5 * 365, 2)
    assert _cat(block, "execution")["flagged"] is False


def test_window_and_reference_date() -> None:
    days = [_day(1, price=1.0), _day(9, price=1.0), _day(10, execution=1.0)]
    # 03-01 is outside the 7 days ending 03-10: price is on one day only.
    block = recurring_categories(days)
    assert block["days_in_window"] == 2
    assert _cat(block, "price")["flagged"] is False
    # Days after the reference date are ignored.
    block = recurring_categories(days, date(2026, 3, 9))
    assert block["days_in_window"] == 1
    assert _cat(block, "execution") is None
    # 03-04 is inside the window ending 03-10, 03-03 is not.
    assert (
        recurring_categories([_day(3, price=1.0), _day(10, price=1.0)])[
            "days_in_window"
        ]
        == 1
    )
    assert (
        recurring_categories([_day(4, price=1.0), _day(10, price=1.0)])[
            "days_in_window"
        ]
        == 2
    )


def test_unavailable_day_counts_unknown_and_adds_no_euros() -> None:
    gone = day_summary(unavailable_attribution("no_prices"), "2026-03-02")
    block = recurring_categories([_day(1, price=1.0), gone])
    assert block["days_unknown"] == 1
    assert _cat(block, "price")["flagged"] is False
    assert _cat(block, "price")["total_eur"] == 1.0


def test_unknown_above_half_counts_unknown_but_half_does_not() -> None:
    assert recurring_categories([_day(1, unknown=3.0, price=1.0)])["days_unknown"] == 1
    assert recurring_categories([_day(1, unknown=1.0, price=1.0)])["days_unknown"] == 0
    assert recurring_categories([_day(1)])["days_unknown"] == 0


def test_model_unknown_and_uncomputed_non_executable_never_flagged() -> None:
    block = recurring_categories(
        [_day(1, model=1.0, unknown=1.0), _day(2, model=1.0, unknown=1.0)]
    )
    assert block["categories"] == []
    assert block["reason"]


def test_non_executable_flaggable_when_computed() -> None:
    def day(d: int) -> dict:
        sec = _section(price=1.0)
        sec["categories"]["non_executable"] = {"value": 0.4}
        return day_summary(sec, f"2026-03-{d:02d}")

    block = recurring_categories([day(1), day(2)])
    assert _cat(block, "non_executable")["flagged"] is True


def test_empty_and_bad_dates() -> None:
    assert recurring_categories([])["reason"]
    bad = day_summary(_section(price=1.0), "nope")
    assert recurring_categories([bad])["days_in_window"] == 0
