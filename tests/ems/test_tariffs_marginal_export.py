"""Marginal export price per quarter from the remaining annual import volume."""

import pytest

from custom_components.alpha_ems_manager.ems.tariffs.marginal_export import (
    marginal_export_prices,
)

IMP = 0.30
FEED = 0.05


def _run(n=6, headroom=10.0, flags=None, planned=None, feed=None, **kw):
    return marginal_export_prices(
        [IMP] * n,
        feed if feed is not None else [FEED] * n,
        flags if flags is not None else [True] * n,
        [4.0] * n,
        headroom,
        0.0,
        planned,
        **kw,
    )


def test_headroom_is_consumed_in_time_order():
    p = _run().prices
    assert p[0] == p[1] == IMP
    assert p[2] == pytest.approx((2 * IMP + 2 * FEED) / 4)
    assert p[3:] == (FEED, FEED, FEED)


@pytest.mark.parametrize("headroom", [0.0, -5.0])
def test_no_headroom_gives_feed_in(headroom):
    assert _run(headroom=headroom).prices == (FEED,) * 6


def test_year_boundary_drops_netting_and_carries_nothing():
    p = _run(n=4, headroom=100.0, flags=[True, True, False, False]).prices
    assert p == (IMP, IMP, FEED, FEED)
    # netting flag flipping back on later does not revive headroom
    q = _run(n=3, headroom=100.0, flags=[False, True, True]).prices
    assert q == (FEED, FEED, FEED)


def test_planned_import_defaults_to_zero_and_raises_later_headroom():
    base = _run(n=4, headroom=4.0).prices
    assert base == (IMP, FEED, FEED, FEED)
    plan = _run(n=4, headroom=4.0, planned=[4.0, 0.0, 0.0, 0.0]).prices
    assert plan == (IMP, IMP, FEED, FEED)


def test_price_never_exceeds_import_and_partial_year_passes_through():
    res = marginal_export_prices(
        [0.10, 0.10],
        [0.50, 0.50],
        [True, False],
        [4.0, 4.0],
        0.0,
        0.0,
        partial_year=True,
    )
    assert all(p <= 0.10 for p in res.prices)
    assert res.partial_year is True
    assert _run().partial_year is False


def test_missing_feed_in_keeps_import_price():
    p = _run(n=3, headroom=0.0, feed=[None, FEED, None]).prices
    assert p == (IMP, FEED, IMP)


def _netting3(imp_kwh, exp_kwh, partial_year):
    return marginal_export_prices(
        [IMP] * 3,
        [FEED] * 3,
        [True] * 3,
        [2.0] * 3,
        imp_kwh,
        exp_kwh,
        None,
        partial_year,
    ).prices


@pytest.mark.parametrize(
    ("imp_kwh", "exp_kwh", "partial_year", "expected"),
    [
        (3.0, 2.9, True, [0.30, 0.175, 0.05]),
        (3.0, 2.9, False, [0.0625, 0.05, 0.05]),
        (0.0, 0.5, True, [0.05, 0.05, 0.05]),
        (3.0, 3.0, False, [0.05, 0.05, 0.05]),
    ],
)
def test_partial_year_headroom_ignores_ledger_export(
    imp_kwh, exp_kwh, partial_year, expected
):
    assert _netting3(imp_kwh, exp_kwh, partial_year) == pytest.approx(expected)


def _year_change(headroom):
    """Three 2026 netting quarters, then one 2027 quarter; 1 kWh per quarter."""
    return marginal_export_prices(
        [IMP] * 4,
        [FEED] * 4,
        [True, True, True, False],
        [1.0] * 4,
        headroom,
        0.0,
    ).prices


def test_year_change_partial_headroom_is_used_in_2026_only():
    assert _year_change(2.0) == pytest.approx((IMP, IMP, FEED, FEED))


def test_year_change_large_headroom_is_not_carried_into_2027():
    assert _year_change(100.0) == pytest.approx((IMP, IMP, IMP, FEED))


def test_year_change_exhausted_headroom_prices_2026_at_feed_in():
    assert _year_change(0.0) == pytest.approx((FEED, FEED, FEED, FEED))


def test_headroom_runs_out_inside_the_horizon_at_full_export_capacity():
    """Each netting quarter spends its full export capacity of the headroom.

    The price therefore falls to the feed-in price a few quarters in, even while
    netting stays active, because the horizon's capacity exceeds the headroom.
    """
    capacity, headroom = 2.5, 12.3
    p = marginal_export_prices(
        [IMP] * 8,
        [FEED] * 8,
        [True] * 8,
        [capacity] * 8,
        headroom,
        0.0,
        None,
        True,
    ).prices
    assert p[:4] == (IMP,) * 4
    share = (headroom - 4 * capacity) / capacity
    assert p[4] == pytest.approx(share * IMP + (1 - share) * FEED)
    assert p[5:] == (FEED,) * 3
