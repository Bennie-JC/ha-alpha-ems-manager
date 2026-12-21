"""Tests for the pure per-device demand learner (invented synthetic data)."""

from __future__ import annotations

import math

import pytest

from custom_components.alpha_ems_manager.const import MIN_LEARNED_DEMAND_CONFIDENCE
from custom_components.alpha_ems_manager.ems.energy.load_flow import LoadFlow, separate
from custom_components.alpha_ems_manager.ems.forecast.device_demand import (
    QUARTERS_PER_DAY,
    learn_device_demand,
)

ROLES = {"boiler": "boiler", "ev": "ev"}


def _flow(days, boiler=0.1, ev=0.2, base=0.05, gap_at=(), nan_at=()):
    n = days * QUARTERS_PER_DAY
    b = [boiler] * n
    e = [ev] * n
    total = [base + boiler + ev] * n
    for i in gap_at:
        b[i] = None
    for i in nan_at:
        e[i] = math.nan
    return separate(total, {"boiler": b, "ev": e})


def test_known_flows_within_two_percent():
    out = learn_device_demand([_flow(10)], ROLES)
    assert out["boiler"].kwh_per_day == pytest.approx(0.1 * 96, rel=0.02)
    assert out["ev"].kwh_per_day == pytest.approx(0.2 * 96, rel=0.02)
    assert out["ev"].share_of_house_load == pytest.approx(0.2 / 0.35, rel=0.02)
    assert sum(d.share_of_house_load for d in out.values()) <= 1.0 + 1e-9
    assert 0 < out["ev"].confidence <= 1


def test_under_minimum_days_all_none():
    out = learn_device_demand([_flow(3)], ROLES)
    assert set(out) == {"boiler", "ev"}
    for d in out.values():
        assert (d.kwh_per_day, d.share_of_house_load, d.confidence) == (None, None, 0.0)


def test_gaps_and_nan_ignored_not_zero():
    flow = _flow(12, gap_at=range(0, 200), nan_at=range(300, 400))
    out = learn_device_demand([flow], ROLES)
    assert out["boiler"].kwh_per_day == pytest.approx(9.6, rel=0.02)
    assert out["ev"].kwh_per_day == pytest.approx(19.2, rel=0.02)
    full = learn_device_demand([_flow(12, gap_at=range(0, 200))], ROLES)
    assert out["ev"].confidence < full["ev"].confidence


def test_missing_role_stays_in_house_load_and_lowers_confidence():
    full = learn_device_demand([_flow(10)], ROLES)
    part = learn_device_demand([_flow(10)], {"boiler": "boiler"})
    assert set(part) == {"boiler"}
    assert part["boiler"].share_of_house_load == full["boiler"].share_of_house_load
    assert part["boiler"].confidence < full["boiler"].confidence


def test_shares_capped_when_components_exceed_total():
    n = 10 * QUARTERS_PER_DAY
    flow = LoadFlow(
        total=(0.1,) * n,
        base=(0.0,) * n,
        components={"boiler": (0.1,) * n, "ev": (0.1,) * n},
        residual=(-0.1,) * n,
    )
    out = learn_device_demand([flow], ROLES)
    assert sum(d.share_of_house_load for d in out.values()) <= 1.0 + 1e-9


def _staggered(ev_days, boiler_days, boiler_gap=(), unassigned=0.0, boiler=True):
    """EV sampled for ``ev_days``; boiler only for the last ``boiler_days``."""
    n = ev_days * QUARTERS_PER_DAY
    start = (ev_days - boiler_days) * QUARTERS_PER_DAY
    b = [None] * start + [0.1] * (n - start)
    for i in boiler_gap:
        b[i] = None
    comps = {"ev": [0.2] * n}
    if boiler:
        comps["boiler"] = b
    if unassigned:
        comps["other"] = [unassigned] * n
    total = [0.2 + (0.1 if boiler else 0.0) + unassigned] * n
    return LoadFlow(
        total=tuple(total),
        base=(0.0,) * n,
        components={k: tuple(v) for k, v in comps.items()},
        residual=(0.0,) * n,
    )


def test_new_boiler_does_not_lower_ev_confidence():
    with_boiler = learn_device_demand([_staggered(28, 8)], ROLES)
    without = learn_device_demand([_staggered(28, 8, boiler=False)], ROLES)
    assert with_boiler["ev"].confidence == 1.0
    assert with_boiler["ev"].confidence == without["ev"].confidence
    assert with_boiler["ev"].confidence >= MIN_LEARNED_DEMAND_CONFIDENCE


def test_new_boiler_reported_with_own_window_confidence():
    boiler = learn_device_demand([_staggered(28, 8)], ROLES)["boiler"]
    assert boiler.confidence == 0.2857
    assert boiler.confidence < MIN_LEARNED_DEMAND_CONFIDENCE
    assert boiler.kwh_per_day == pytest.approx(9.6, rel=0.01)


def test_boiler_reaches_threshold_at_fourteen_days():
    out = learn_device_demand([_staggered(28, 14)], ROLES)["boiler"]
    assert out.confidence == 0.5
    assert out.confidence >= MIN_LEARNED_DEMAND_CONFIDENCE
    assert learn_device_demand([_staggered(28, 13)], ROLES)["boiler"].confidence < 0.5


def test_gap_in_role_window_lowers_coverage_gap_before_does_not():
    start = 20 * QUARTERS_PER_DAY
    inside = learn_device_demand(
        [_staggered(28, 8, boiler_gap=range(start, start + 96))], ROLES
    )["boiler"]
    assert inside.confidence < 0.2857
    before = learn_device_demand([_staggered(28, 8)], ROLES)["boiler"]
    assert before.confidence == 0.2857


def test_unassigned_only_counts_in_role_window():
    out = learn_device_demand([_staggered(28, 8, unassigned=0.1)], ROLES)
    # other starts with the EV, so it is in the EV window and in the boiler's
    assert out["ev"].confidence == pytest.approx(1.0 - 0.1 / 0.4, abs=1e-4)
    assert out["boiler"].confidence == pytest.approx(8 / 28 * 0.75, abs=1e-4)
    late = _staggered(28, 8)
    n = 28 * QUARTERS_PER_DAY
    start = 20 * QUARTERS_PER_DAY
    other = tuple([None] * start + [0.1] * (n - start))
    flow = LoadFlow(
        total=tuple([0.3] * start + [0.4] * (n - start)),
        base=late.base,
        components={**late.components, "other": other},
        residual=late.residual,
    )
    out = learn_device_demand([flow], ROLES)
    # the unassigned load only exists in the last 8 days, which the EV window
    # shares with it; the first 20 days stay fully attributed
    assert out["ev"].confidence == pytest.approx(1.0 - 76.8 / 883.2, abs=1e-4)
    assert out["boiler"].confidence == pytest.approx(8 / 28 * 0.75, abs=1e-4)


def test_shares_never_exceed_one_with_staggered_roles():
    out = learn_device_demand([_staggered(28, 8)], ROLES)
    assert sum(d.share_of_house_load for d in out.values()) <= 1.0 + 1e-9
