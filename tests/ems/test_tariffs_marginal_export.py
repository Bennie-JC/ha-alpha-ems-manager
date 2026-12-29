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
        (3.0, 2.9, True, [0.05, 0.05, 0.05]),
        (12.3, 0.0, True, [0.05, 0.05, 0.05]),
        (3.0, 2.9, False, [0.0625, 0.05, 0.05]),
        (0.0, 0.5, True, [0.05, 0.05, 0.05]),
        (3.0, 3.0, False, [0.05, 0.05, 0.05]),
        (6.0, 0.0, False, [0.30, 0.30, 0.30]),
    ],
)
def test_partial_year_headroom_is_zero_and_full_year_uses_balance(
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


def test_year_change_partial_year_has_no_headroom_and_2027_keeps_feed_in():
    res = marginal_export_prices(
        [IMP] * 4,
        [FEED] * 4,
        [True, True, True, False],
        [1.0] * 4,
        100.0,
        0.0,
        partial_year=True,
    )
    assert res.prices == pytest.approx((FEED,) * 4)
    assert res.partial_year is True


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
        False,
    ).prices
    assert p[:4] == (IMP,) * 4
    share = (headroom - 4 * capacity) / capacity
    assert p[4] == pytest.approx(share * IMP + (1 - share) * FEED)
    assert p[5:] == (FEED,) * 3


def _consumption_run(consumption, headroom, n=6, **kw):
    return marginal_export_prices(
        [IMP] * n,
        [FEED] * n,
        [True] * n,
        [4.0] * n,
        headroom,
        0.0,
        export_consumption_kwh=consumption,
        **kw,
    )


def test_consumption_omitted_equals_none():
    assert _run().prices == _consumption_run(None, 10.0).prices


def test_zero_planned_export_keeps_import_price():
    assert _consumption_run([0.0] * 6, 10.0).prices == (IMP,) * 6


def test_planned_export_consumes_headroom_not_capacity():
    p = _consumption_run([1.0] * 6, 6.0).prices
    assert p == pytest.approx((IMP, IMP, IMP, 0.2375, 0.175, 0.1125))


def test_remaining_headroom_after_each_quarter():
    # The price of quarter i+1 reveals the headroom left after quarter i.
    for k in range(1, 6):
        prices = _consumption_run([1.0] * 6, 6.0).prices
        left = 6.0 - k
        expected = (min(left, 4.0) * IMP + (4.0 - min(left, 4.0)) * FEED) / 4.0
        assert prices[k] == pytest.approx(expected)


def test_consumption_is_capped_by_remaining_headroom():
    p = _consumption_run([2.0, 0.0], 0.5, n=2).prices
    assert p[0] == pytest.approx((0.5 * IMP + 3.5 * FEED) / 4)
    assert p[1] == FEED


def test_partial_year_with_consumption_gives_no_headroom_whatever_the_export():
    kw = {"export_consumption_kwh": [1.0, 1.0]}
    args = ([IMP] * 2, [FEED] * 2, [True] * 2, [4.0] * 2)
    a = marginal_export_prices(*args, 2.0, 100.0, partial_year=True, **kw)
    b = marginal_export_prices(*args, 2.0, 0.0, partial_year=True, **kw)
    assert a.prices == b.prices == (FEED, FEED)


def test_non_netting_quarter_resets_headroom_with_consumption():
    p = _consumption_run([0.0] * 3, 100.0, n=3).prices
    assert p == (IMP,) * 3
    q = marginal_export_prices(
        [IMP] * 3,
        [FEED] * 3,
        [True, False, True],
        [4.0] * 3,
        100.0,
        0.0,
        export_consumption_kwh=[0.0] * 3,
    )
    assert q.prices == (IMP, FEED, FEED)


def _partial(headroom, n=3, capacity=4.0, year_export=0.0, partial_year=True):
    return marginal_export_prices(
        [IMP] * n,
        [FEED] * n,
        [True] * n,
        [capacity] * n,
        headroom,
        year_export,
        None,
        partial_year,
    ).prices


def test_partial_year_without_known_headroom_prices_every_quarter_at_feed_in():
    p = _partial(0.0)
    assert p == (FEED, FEED, FEED)
    assert all(x < IMP for x in p)


def test_partial_year_import_never_grants_headroom():
    for imp_kwh in (2.0, 4.0, 100.0):
        assert _partial(imp_kwh) == (FEED, FEED, FEED)


def test_partial_year_gives_zero_headroom_but_full_year_subtracts_export():
    assert _partial(2.0, year_export=2.0) == (FEED,) * 3
    assert _partial(4.0, year_export=2.0, partial_year=False)[0] == pytest.approx(
        (2 * IMP + 2 * FEED) / 4
    )
    assert _partial(2.0, year_export=2.0, partial_year=False) == (FEED,) * 3


# --- explicit starting headroom (#2669) ---------------------------------------


def test_headroom_kwh_is_the_starting_headroom_and_priced_within_it():
    # AC-1 / AC-8: within H at the import price, above H at the feed-in price.
    p = _run(headroom=0.0, headroom_kwh=6.0).prices
    assert p[0] == IMP
    assert p[1] == pytest.approx((2 * IMP + 2 * FEED) / 4)
    assert p[2:] == (FEED,) * 4


def test_headroom_kwh_overrides_partial_year_and_year_totals():
    # The partial-year zero and the year totals are ignored for the start.
    res = _run(headroom=500.0, headroom_kwh=4.0, partial_year=True)
    assert res.prices[0] == IMP
    assert res.prices[1:] == (FEED,) * 5
    assert res.partial_year is True


@pytest.mark.parametrize("headroom", [0.0, -3.0, float("nan")])
def test_headroom_kwh_without_room_gives_feed_in_everywhere(headroom):
    # AC-3: an unreliable resolver result carries 0.
    res = _run(headroom=500.0, headroom_kwh=headroom)
    assert res.prices == (FEED,) * 6


def test_headroom_kwh_does_not_survive_the_netting_end():
    # AC-6: from the first non-netting quarter nothing carries over.
    p = _run(n=4, headroom=0.0, headroom_kwh=100.0, flags=[True, False, True, True])
    assert p.prices == (IMP, FEED, FEED, FEED)


def test_without_headroom_kwh_the_year_totals_still_decide():
    # AC-9: default call behaves as before and keeps partial_year.
    res = _run(headroom=4.0)
    assert res.prices == _run(headroom=4.0, headroom_kwh=None).prices
    assert res.prices[:2] == (IMP, FEED)
    assert _run(headroom=4.0, partial_year=True).prices == (FEED,) * 6
    assert _run(headroom=4.0, partial_year=True).partial_year is True


def test_non_netting_without_feed_in_never_uses_the_import_price():
    flags = [False] * 3
    p = _run(n=3, flags=flags, feed=[None, None, None]).prices
    assert p == (0.0, 0.0, 0.0)


def test_non_netting_without_feed_in_uses_the_fallback_price():
    p = _run(
        n=3,
        flags=[False] * 3,
        feed=[None, FEED, None],
        fallback_export_prices=[0.07, 0.99, None],
    ).prices
    # Known feed-in wins, unknown fallback is 0.0, fallback is capped at import.
    assert p == (0.07, FEED, 0.0)
    capped = _run(
        n=1, flags=[False], feed=[None], fallback_export_prices=[IMP + 1.0]
    ).prices
    assert capped == (IMP,)
    nan = _run(
        n=1, flags=[False], feed=[None], fallback_export_prices=[float("nan")]
    ).prices
    assert nan == (0.0,)


def test_netting_quarter_ignores_the_fallback_price():
    kw = {"n": 3, "headroom": 0.0, "feed": [None, FEED, None]}
    assert _run(**kw, fallback_export_prices=[0.01] * 3) == _run(**kw)
