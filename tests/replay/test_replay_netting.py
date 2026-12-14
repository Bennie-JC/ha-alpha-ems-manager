"""Net metering replay across 2026/2027: on, ending and off (synthetic series).

Each case replays a 96-quarter window through the LP and the references. The
netting flag per quarter is ``on`` (forced), ``off`` (forced) or ``ending``
(``netting_active_at`` of the local date of each quarter, around 31 December).
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager.ems.optimizer import TerminalValue
from custom_components.alpha_ems_manager.ems.tariffs import (
    DUTCH_RULES,
    netting_active_at,
)
from tests.ems.lp_scenario_helpers import battery
from tests.replay.harness import (
    NETTING_HAIRCUT,
    TOL,
    Scenario,
    prices_for,
    replay,
    synthetic_series,
)

AMS = ZoneInfo("Europe/Amsterdam")
N = 96
Q = timedelta(minutes=15)
MODES = ["on", "ending", "off"]
YEARS = [2026, 2027]


def _quarter_dates(year: int) -> list[date]:
    """Local date of each quarter of a window from 12:00 on 31 Dec of ``year``."""
    t = datetime(year, 12, 31, 12, tzinfo=AMS).astimezone(UTC)
    return [(t + k * Q).astimezone(AMS).date() for k in range(N)]


def _flags(mode: str, year: int) -> list[bool]:
    if mode == "on":
        return [True] * N
    if mode == "off":
        return [False] * N
    return [netting_active_at(d) for d in _quarter_dates(year)]


def _scenario(mode: str, year: int, flat: bool = False) -> tuple[Scenario, list[bool]]:
    flags = _flags(mode, year)
    market, load, pv = synthetic_series(seed=11 + year, steps=N)
    if flat:
        market = [0.10] * N  # no time spread: only the haircut and losses remain
    imp, exp = prices_for(market, flags)
    bat = battery(min_soc_frac=0.1, wear=0.0)
    term = TerminalValue.constant(bat.usable_kwh, 0.15)
    s = Scenario(tuple(imp), tuple(exp), tuple(load), tuple(pv), bat, 4.0, None, term)
    return s, flags


@pytest.mark.parametrize("year", YEARS)
@pytest.mark.parametrize("mode", MODES)
def test_prices_follow_the_netting_flag_per_quarter(mode, year) -> None:
    s, flags = _scenario(mode, year)
    for t, on in enumerate(flags):
        gap = s.import_price[t] - s.export_price[t]
        if on:
            assert gap == pytest.approx(NETTING_HAIRCUT), t
        else:
            assert gap > 0.05, t  # energy tax and VAT are not paid back


@pytest.mark.parametrize(
    ("year", "mode", "expected"),
    [
        (2026, "on", (96, 0)),
        (2026, "off", (0, 96)),
        (2026, "ending", (48, 48)),  # noon to midnight on, then off
        (2027, "ending", (0, 96)),  # netting ended on 1 January 2027
    ],
)
def test_flag_counts_match_the_end_date(year, mode, expected) -> None:
    assert DUTCH_RULES.netting_ends == date(2027, 1, 1)
    flags = _flags(mode, year)
    assert (flags.count(True), flags.count(False)) == expected


@pytest.mark.parametrize("year", YEARS)
@pytest.mark.parametrize("mode", MODES)
def test_replay_is_explained_and_never_worse_than_no_battery(mode, year) -> None:
    s, _ = _scenario(mode, year)
    res = replay(s)
    for name, r in res.items():
        assert r.unexplained() == [], (name, r.purchases)
        assert r.floor_violations == [], name
    assert res["lp"].adjusted_total_eur <= res["no_battery"].adjusted_total_eur + TOL
    assert (
        res["lp"].adjusted_total_eur <= res["self_consumption"].adjusted_total_eur + TOL
    )


@pytest.mark.parametrize("year", YEARS)
@pytest.mark.parametrize("mode", MODES)
def test_netting_quarters_export_only_own_energy(mode, year) -> None:
    # On a flat market, energy exported in netting quarters comes from PV surplus
    # or the stored start energy; a grid-to-battery-to-grid cycle would exceed
    # that bound (with a time spread the LP may legitimately buy cheap, sell dear).
    s, flags = _scenario(mode, year, flat=True)
    f = replay(s)["lp"].flows
    band = s.battery.bands[0]
    own = sum(
        max(0.0, s.pv_kwh[t] - s.load_kwh[t]) for t, on in enumerate(flags) if on
    ) + band.eta_discharge * (
        s.soc0_kwh - s.battery.capacity_kwh * s.battery.min_soc_frac
    )
    exported = sum(f.export_kwh[t] for t, on in enumerate(flags) if on)
    assert exported <= own + TOL
