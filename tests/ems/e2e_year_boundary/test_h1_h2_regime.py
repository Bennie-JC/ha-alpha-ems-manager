"""H1/H2 year-boundary proofs: the regime switch at 00:00 NL and the all-in value table.

H1 runs real ShadowRunner rounds from 23:00 on 31-12 to 00:30 on 1-1 and reads the
regime from the tariff-gate diagnostics every round; the first ``post_netting_2027``
round is the one at 23:00Z. H2 pins the all-in import price and export valuation per
quarter as a literal table, computed once with the tariff calculator and the registry
rules, so any change of a rule or of the boundary shows in the diff.
Synthetic market prices only; the boundary is shifted by one quarter as counter-check.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime, timedelta

import pytest
from homeassistant.util import dt as dt_util

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.diagnostics import _tariff_gate_block
from custom_components.alpha_ems_manager.ems.tariffs.calculator import (
    supplier_quarter_tariffs,
)
from custom_components.alpha_ems_manager.ems.tariffs.from_options import (
    TariffOptions,
    tax_at,
)
from custom_components.alpha_ems_manager.ems.tariffs.status_check import (
    check_next_year,
)
from custom_components.alpha_ems_manager.ems_runtime import registry_notice
from tests.ems.integration.test_year_boundary_round import (
    AMS,
    _calculator_expected,
    _rig,
    _round_view,
    no_registry_cache,  # noqa: F401  (fixture)
)
from tests.test_ems_runner_tariff_gate import _bundled_timeline

SUPPLIER, CONTRACT = "frank-energie", "dynamic"
BOUNDARY_UTC = datetime(2026, 12, 31, 23, 0, tzinfo=UTC)  # 00:00 NL on 1-1-2027
FIRST = datetime(2026, 12, 31, 23, 0, tzinfo=AMS)
ROUNDS = 7  # 23:00 .. 00:30 every 15 minutes
PLAN_ROUND = 2  # 23:30


def _run_rounds(monkeypatch):
    """Run the rounds; return per round (now, regime, snapshot, view, registry)."""
    tl, registry = _bundled_timeline(SUPPLIER, CONTRACT, confirm_2027=True)
    monkeypatch.setattr(registry_notice, "resolve_timeline", lambda cfg, tz: tl)
    coord = _rig(SUPPLIER, CONTRACT, tl)
    runner = coord.ems_shadow
    clock = {"now": FIRST}
    monkeypatch.setattr(dt_util, "now", lambda tzinfo=None: clock["now"])
    monkeypatch.setattr(dt_util, "utcnow", lambda: clock["now"].astimezone(UTC))
    monkeypatch.setattr(
        registry_notice,
        "resolve_supplier",
        lambda cfg: tl.resolutions([clock["now"].astimezone(UTC)])[0],
    )
    snaps = []
    real_snapshot = ems_runner.snapshot_from_refresh

    def spy(*args, **kwargs):
        snap = real_snapshot(*args, **kwargs)
        snaps.append(snap)
        return snap

    monkeypatch.setattr(ems_runner, "snapshot_from_refresh", spy)

    out = []
    for n in range(ROUNDS):
        now = FIRST + timedelta(minutes=15 * n)
        clock["now"] = now
        view = _round_view(monkeypatch, now)
        coord.tariff_status_check = check_next_year(tl, local_today=now.date())
        assert asyncio.run(runner.async_run(coord, now, view)) is not None
        # The gate reports per local date; the round's own regime is the gate's
        # regime at the round instant (start of the window).
        regime = runner.tariff_gate.regime_start
        assert regime == _tariff_gate_block(coord, now.date())["regime_today"]
        out.append((now, regime, snaps[-1], view, registry))
    return out


def test_h1_regime_switches_at_the_quarter_starting_midnight_nl(
    monkeypatch,
    no_registry_cache,  # noqa: F811
):
    rounds = _run_rounds(monkeypatch)
    regimes = [(now.astimezone(UTC), regime) for now, regime, *_ in rounds]

    first_2027 = [t for t, r in regimes if r == "post_netting_2027"]
    # Rounds run 23:00..00:30 NL (22:00Z..23:30Z); 00:00 NL is the instant 23:00Z.
    assert first_2027[0] == BOUNDARY_UTC
    assert all(r == "netting_2026" for t, r in regimes if t < BOUNDARY_UTC)
    assert all(r == "post_netting_2027" for t, r in regimes if t >= BOUNDARY_UTC)
    assert len(regimes) == ROUNDS
    # Mutation: the boundary one quarter later (or earlier) is not what happens.
    for shift in (timedelta(minutes=15), -timedelta(minutes=15)):
        moved = BOUNDARY_UTC + shift
        assert [t >= moved for t, _ in regimes] != [
            r == "post_netting_2027" for _, r in regimes
        ]


def test_h1_plan_at_2330_prices_each_side_with_its_own_year_rules(
    monkeypatch,
    no_registry_cache,  # noqa: F811
):
    rounds = _run_rounds(monkeypatch)
    now, regime, snap, view, registry = rounds[PLAN_ROUND]
    assert now == datetime(2026, 12, 31, 23, 30, tzinfo=AMS)
    assert regime == "netting_2026"
    first = now.astimezone(UTC)
    count = len(snap.import_prices)
    starts = [first + timedelta(minutes=15 * i) for i in range(count)]
    assert any(s < BOUNDARY_UTC for s in starts)  # window crosses midnight
    assert any(s >= BOUNDARY_UTC for s in starts)

    expected = _calculator_expected(registry, SUPPLIER, CONTRACT, view, first, count)
    assert list(snap.import_prices) == pytest.approx([t.import_price for t in expected])
    # Netting holds for the 2026 quarters only: the first two quarters.
    flags = list(snap.netting_quarters)
    assert flags == [s < BOUNDARY_UTC for s in starts][: len(flags)]
    assert flags[:2] == [True, True]
    assert not any(flags[2:])
    # Export valuation: 2027 quarters are never netted and carry the calculator's
    # net feed-in; 2026 quarters hold the feed-in price they would have outside netting.
    for i, s_ in enumerate(starts):
        if s_ >= BOUNDARY_UTC:
            assert snap.export_prices[i] == pytest.approx(expected[i].net_feed_in)
    assert snap.feed_in_prices[:2] == pytest.approx(
        [expected[0].net_feed_in, expected[1].net_feed_in]
    )
    # 2027 quarters carry the 2027 energy tax, 2026 quarters the 2026 one.
    for i, s in enumerate(starts):
        year = s.astimezone(AMS).year
        assert year == (2026 if s < BOUNDARY_UTC else 2027)
        wrong_tax = tax_at(TariffOptions(), date(2027 if year == 2026 else 2026, 6, 1))
        (wrong,) = supplier_quarter_tariffs(
            [view_market(view, s)],
            [s],
            registry,
            SUPPLIER,
            CONTRACT,
            AMS,
            energy_tax_excl=wrong_tax,
            vat=0.21,
        )
        assert wrong.import_price != pytest.approx(snap.import_prices[i])
    # Counter-check: with the boundary one quarter later the first 2027 quarter
    # would be priced with 2026 rules, which is not what the plan holds.
    late = starts[2]
    (shifted,) = supplier_quarter_tariffs(
        [view_market(view, late)],
        [late],
        registry,
        SUPPLIER,
        CONTRACT,
        AMS,
        energy_tax_excl=tax_at(TariffOptions(), date(2026, 12, 31)),
        vat=0.21,
    )
    assert snap.import_prices[2] != pytest.approx(shifted.import_price)


def view_market(view, start):
    for f in view.price_forecasts.values():
        for iv in f.intervals:
            if iv.start_utc == start:
                return iv.market_price_eur_kwh
    raise AssertionError(start)


# (local NL start, import EUR/kWh incl. VAT, net feed-in EUR/kWh) for a flat market of
# 0.10 EUR/kWh excl. VAT with the bundled frank-energie/dynamic profile. The energy
# tax drops from 0.09161 (2026) to 0.08802 (2027) at 00:00; the feed-in markup and
# fee are unchanged by the boundary.
TABLE = [
    (datetime(2026, 12, 31, 12, 0, tzinfo=AMS), 0.2499981, 0.11815),
    (datetime(2026, 12, 31, 23, 30, tzinfo=AMS), 0.2499981, 0.11815),
    (datetime(2026, 12, 31, 23, 45, tzinfo=AMS), 0.2499981, 0.11815),
    (datetime(2027, 1, 1, 0, 0, tzinfo=AMS), 0.2456542, 0.11815),
    (datetime(2027, 1, 1, 0, 15, tzinfo=AMS), 0.2456542, 0.11815),
    (datetime(2027, 1, 1, 12, 0, tzinfo=AMS), 0.2456542, 0.11815),
]


def _calc(start, shift=timedelta(0)):
    """Calculator value of a quarter; ``shift`` moves the tax switch (counter-check)."""
    _, registry = _bundled_timeline(SUPPLIER, CONTRACT, confirm_2027=True)
    utc = start.astimezone(UTC)
    tax_day = (utc - shift).astimezone(AMS).date()
    (t,) = supplier_quarter_tariffs(
        [0.10],
        [utc],
        registry,
        SUPPLIER,
        CONTRACT,
        AMS,
        energy_tax_excl=tax_at(TariffOptions(), tax_day),
        vat=0.21,
    )
    return t


@pytest.mark.parametrize(("start", "imp", "exp"), TABLE, ids=lambda v: str(v))
def test_h2_all_in_import_and_export_value_table(start, imp, exp):
    t = _calc(start)
    assert t.import_price == pytest.approx(imp, abs=1e-7)
    assert t.net_feed_in == pytest.approx(exp, abs=1e-7)


def test_h2_table_fails_when_the_boundary_moves_one_quarter():
    # Tax switch one quarter late: the 00:00 quarter would carry the 2026 price.
    late = datetime(2027, 1, 1, 0, 0, tzinfo=AMS)
    shifted = _calc(late, shift=timedelta(minutes=15))
    assert shifted.import_price != pytest.approx(TABLE[3][1], abs=1e-7)
    # Tax switch one quarter early: 23:45 would carry the 2027 price.
    early = datetime(2026, 12, 31, 23, 45, tzinfo=AMS)
    shifted = _calc(early, shift=-timedelta(minutes=15))
    assert shifted.import_price != pytest.approx(TABLE[2][1], abs=1e-7)
