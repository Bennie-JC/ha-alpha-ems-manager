"""Year-change clock sweep: 2026-12-31T22:00Z to 2027-01-01T01:00Z.

The clocks and the 48 h plan windows are SYNTHETIC: fixed UTC moments around
the hard date 2027-01-01T00:00 local (2026-12-31T23:00Z) and the bundled
supplier profiles, with the 2026 and 2027 profiles confirmed. In one sweep the
trade gate, the netting regime and the energy tax must all switch at that
local midnight. The bundled registry is read as it is; nothing is re-confirmed.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager.ems.tariffs.rules import netting_active_at
from tests.ems.test_netting_headroom import _new_year_basis, resolve
from tests.test_ems_runner_tariff_gate import (
    _AUTOMATIC,
    AMS,
    _boundary_window,
    _bundled_timeline,
    _calculator_expected,
)
from tests.year_transition_helpers import catalogue_suppliers

CLOCKS = (
    datetime(2026, 12, 31, 22, 0, tzinfo=UTC),
    datetime(2026, 12, 31, 22, 45, tzinfo=UTC),
    datetime(2026, 12, 31, 23, 0, tzinfo=UTC),
    datetime(2026, 12, 31, 23, 15, tzinfo=UTC),
    datetime(2027, 1, 1, 1, 0, tzinfo=UTC),
)
STEPS = 192  # 48 h: every clock moment crosses local midnight
SWITCH = datetime(2026, 12, 31, 23, 0, tzinfo=UTC)  # 2027-01-01T00:00 local
# Excl.-VAT energy tax per kWh, read once from the bundled rules
# (ems/tariffs/rules.py: energy_tax_eur_kwh of 2026 and of 2027).
TAX_2026 = 0.09161
TAX_2027 = 0.08802
# window start (local) per clock: _boundary_window rounds the clock down to the
# UTC hour; the window therefore holds the switch only for the first two clocks.
REGIMES = {
    CLOCKS[0]: ("netting_2026", "post_netting_2027"),
    CLOCKS[1]: ("netting_2026", "post_netting_2027"),
    CLOCKS[2]: ("post_netting_2027", "post_netting_2027"),
    CLOCKS[3]: ("post_netting_2027", "post_netting_2027"),
    CLOCKS[4]: ("post_netting_2027", "post_netting_2027"),
}


def _id(clock):
    return clock.strftime("%m-%dT%H:%MZ")


def _starts(clock):
    first = clock.replace(minute=0, second=0, microsecond=0)
    return [first + timedelta(minutes=15 * i) for i in range(STEPS)]


def test_literal_taxes_match_the_bundled_rules():
    from custom_components.alpha_ems_manager.ems.tariffs.rules import energy_tax_at

    assert TAX_2026 != TAX_2027
    assert energy_tax_at(date(2026, 12, 31))[0] == TAX_2026
    assert energy_tax_at(date(2027, 1, 1))[0] == TAX_2027


@pytest.mark.parametrize("clock", CLOCKS, ids=_id)
@pytest.mark.parametrize(("supplier", "contract"), catalogue_suppliers())
def test_year_change_clock_sweep(monkeypatch, clock, supplier, contract):
    from custom_components.alpha_ems_manager.ems.tariffs.calculator import (
        supplier_quarter_tariffs,
    )

    tl, registry = _bundled_timeline(supplier, contract, confirm_2027=True)
    snap, days, view = _boundary_window(
        monkeypatch,
        tl,
        clock.astimezone(AMS),
        (supplier, contract),
        STEPS,
        _AUTOMATIC,
        True,
    )
    # The snapshot's price rows start at the quarter of the clock itself.
    skip = (clock - clock.replace(minute=0)) // timedelta(minutes=15)
    starts = _starts(clock)[skip:]
    days = days[skip:]
    count = len(starts)
    local = [s.astimezone(AMS) for s in starts]
    assert count == STEPS - skip
    assert len(snap.import_prices) == count
    assert any(d.year == 2027 for d in days)

    # AC-2: the trade gate blocks no quarter, in particular none of 2027.
    assert snap.tariffs_confirmed is True
    assert len(snap.tariff_blocked_steps) == count
    assert not any(snap.tariff_blocked_steps)
    assert snap.tariff_global_block is not True
    assert "profile_needs_confirmation" not in snap.tariff_reasons
    assert "no_supplier_profile" not in snap.tariff_reasons

    # AC-3: first and last regime of the window.
    gate = snap.tariff_gate
    assert gate is not None
    assert (gate.regime_start, gate.regime_end) == REGIMES[clock]
    assert gate.blocked_steps == 0

    # AC-4: the netting flip lands on the quarter that starts at 23:00Z.
    # ``netting_quarters`` may be a shorter prefix: the quarters after it are off.
    netting = list(snap.netting_quarters)
    assert len(netting) <= count
    netting += [False] * (count - len(netting))
    for s, d, n in zip(starts, days, netting, strict=True):
        assert n is netting_active_at(d) is (s < SWITCH)
        if d.year == 2027:
            assert n is False
    if starts[0] < SWITCH:
        first_off = next(i for i, n in enumerate(netting) if not n)
        assert starts[first_off] == SWITCH
        assert local[first_off] == datetime(2027, 1, 1, 0, 0, tzinfo=AMS)
        assert all(netting[:first_off]) and not any(netting[first_off:])
    else:
        assert not any(netting)

    # AC-5: price equals the calculator and the literal tax of its own year.
    expected = _calculator_expected(
        registry, supplier, contract, view, starts[0], count
    )
    by_start = {
        iv.start_utc: iv.market_price_eur_kwh
        for f in view.price_forecasts.values()
        for iv in f.intervals
    }

    def priced(start, tax):
        (t,) = supplier_quarter_tariffs(
            [by_start[start]], [start], registry, supplier, contract, AMS,
            energy_tax_excl=tax, vat=0.21,
        )  # fmt: skip
        return t.import_price

    own_year_seen = set()
    for start, d, got, exp in zip(
        starts, days, snap.import_prices, expected, strict=True
    ):
        own, other = (TAX_2027, TAX_2026) if d.year >= 2027 else (TAX_2026, TAX_2027)
        own_year_seen.add(d.year)
        assert got == pytest.approx(exp.import_price)
        assert got == pytest.approx(priced(start, own))
        # A quarter with a zero tax-sensitive price could not tell the years apart.
        assert got != pytest.approx(priced(start, other), abs=1e-9)
    assert own_year_seen == {2026, 2027} or clock >= SWITCH


@pytest.mark.parametrize("clock", CLOCKS, ids=_id)
def test_headroom_is_zero_for_2027_quarters(clock):
    starts = [s for s in _starts(clock) if s >= SWITCH]
    for s in (starts[0], starts[-1]):
        imp, exp = _new_year_basis(s)
        r = resolve(imp, exp, s)
        assert r.headroom_kwh == 0.0
