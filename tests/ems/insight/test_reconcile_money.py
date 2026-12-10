"""Tests for the measured-money reconciliation (invented values)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest

from custom_components.alpha_ems_manager.ems.insight.ledger import LedgerSample
from custom_components.alpha_ems_manager.ems.insight.reconcile_money import (
    MONEY_ABS_TOL_EUR,
    MONEY_REL_TOL,
    SlotPrice,
    money_from_measurements,
)

T0 = datetime(2026, 3, 2, 10, 0, tzinfo=UTC)
PRICE = SlotPrice(import_eur_kwh=0.30, export_eur_kwh=0.10)


def _s(i=0, net=0.0, imp=1.0, exp=0.0, dis=0.0, source="baseline", t0=T0, **kw):
    fields = {
        "measured_import_kwh": imp,
        "measured_export_kwh": exp,
        "measured_discharge_kwh": dis,
    }
    fields.update(kw)
    return LedgerSample(
        source=source,
        slot_start=t0 + timedelta(minutes=15 * i),
        net_eur=net,
        import_kwh=0.0,
        export_kwh=0.0,
        charge_kwh=0.0,
        discharge_kwh=0.0,
        **fields,
    )


def _prices(samples, price=PRICE):
    return {s.slot_start: price for s in samples}


def _four(net_each, imp=1.0):
    return [_s(i, net=net_each, imp=imp) for i in range(4)]


def test_constants():
    assert MONEY_ABS_TOL_EUR == 0.005
    assert MONEY_REL_TOL == 0.005


def test_money_delta_above_both_limits_fails():
    # four quarters of 0.25 kWh import: measured -0.30 EUR, ledger -0.31 EUR
    samples = [_s(i, net=-0.0775, imp=0.25) for i in range(4)]
    (r,) = money_from_measurements(samples, _prices(samples))
    assert r.measured_eur == pytest.approx(-0.30)
    assert r.ledger_eur == pytest.approx(-0.31)
    assert r.ok is False


def test_money_delta_within_absolute_limit():
    samples = [_s(0, net=-0.304, imp=1.0)]
    (r,) = money_from_measurements(samples, _prices(samples))
    assert r.delta == pytest.approx(0.004)
    assert r.ok is True


def test_money_percentage_branch():
    # ledger 10.00, measured 10.04: delta 0.04 > 0.005 but < 0.05
    samples = [_s(0, net=10.0, imp=0.0, exp=100.4)]
    (r,) = money_from_measurements(samples, _prices(samples))
    assert r.measured_eur == pytest.approx(10.04)
    assert r.ok is True


def test_money_wear_is_on_both_sides():
    # net = export 0 - import 0 - 0.02 * 2 / 0.9
    net = -0.02 * 2.0 / 0.9
    samples = [_s(0, net=net, imp=0.0, exp=0.0, dis=2.0)]
    prices = _prices(samples)
    (with_wear,) = money_from_measurements(
        samples, prices, wear_eur_per_dc_kwh=0.02, eta_discharge=0.9
    )
    (without,) = money_from_measurements(samples, prices)
    assert with_wear.ok is True
    assert without.ok is False


def test_money_discharge_required_only_with_wear():
    samples = [_s(0, net=-0.3, imp=1.0, dis=None)]
    prices = _prices(samples)
    (r0,) = money_from_measurements(samples, prices)
    assert (r0.usable, r0.unmeasured, r0.ok) == (1, 0, True)
    (r1,) = money_from_measurements(samples, prices, wear_eur_per_dc_kwh=0.02)
    assert (r1.usable, r1.unmeasured, r1.ok) == (0, 1, False)


def test_money_skipped_samples_are_counted():
    good = _s(0, net=-0.3)
    unpriced = _s(1, net=-5.0)
    unmeasured = _s(2, net=-7.0, measured_import_kwh=None)
    samples = [good, unpriced, unmeasured]
    prices = {good.slot_start: PRICE, unmeasured.slot_start: PRICE}
    (r,) = money_from_measurements(samples, prices)
    assert (r.usable, r.unpriced, r.unmeasured) == (1, 1, 1)
    assert r.ledger_eur == pytest.approx(-0.3)
    assert r.measured_eur == pytest.approx(-0.3)
    assert r.ok is True


def test_money_day_without_samples_is_not_ok():
    s = _s(0, net=0.0)
    (r,) = money_from_measurements([s], {})
    assert (r.usable, r.ok) == (0, False)
    assert (r.measured_eur, r.ledger_eur, r.delta) == (0.0, 0.0, 0.0)
    assert money_from_measurements([], {}) == []


def test_money_soc_adjustment_removed_from_ledger():
    s = _s(0, net=-0.3 + 0.5, imp=1.0)
    prices = _prices([s])
    (bad,) = money_from_measurements([s], prices)
    (good,) = money_from_measurements(
        [s], prices, soc_adjustment_eur={s.slot_start: 0.5}
    )
    assert bad.ok is False
    assert good.ok is True


def test_money_day_boundary_uses_tz():
    tz = timezone(timedelta(hours=1))
    a = _s(0, t0=datetime(2026, 3, 2, 22, 45, tzinfo=UTC))
    b = _s(0, t0=datetime(2026, 3, 2, 23, 0, tzinfo=UTC))
    prices = {**_prices([a]), **_prices([b])}
    utc_days = money_from_measurements([a, b], prices)
    local_days = money_from_measurements([a, b], prices, tz=tz)
    assert len(utc_days) == 1
    assert [r.day.day for r in local_days] == [2, 3]


def test_money_mixed_sources_raise():
    samples = [_s(0, source="dp"), _s(1, source="lp")]
    with pytest.raises(ValueError, match="one plan source"):
        money_from_measurements(samples, _prices(samples))
