"""Tests for the shared financial definitions."""

from __future__ import annotations

import ast
from datetime import date, timedelta
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.const import (
    ROI_PAYBACK_UNAVAILABLE_NO_BENEFIT,
    ROI_UNAVAILABLE_NO_INVESTMENT,
)
from custom_components.alpha_ems_manager.data_provider.types import Kind
from custom_components.alpha_ems_manager.ems.assets.battery import BatterySpec
from custom_components.alpha_ems_manager.ems.insight import returns
from custom_components.alpha_ems_manager.ems.insight.accounting import NetReturn
from custom_components.alpha_ems_manager.option_provenance import Origin

NET = NetReturn(30.0, 12.0, -5.0, 0.0, 37.0)
D0 = date(2025, 1, 1)


def test_module_imports_are_pure():
    tree = ast.parse(Path(returns.__file__).read_text())
    names = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            names += [a.name for a in n.names]
        elif isinstance(n, ast.ImportFrom):
            names.append(("." * n.level) + (n.module or ""))
            names += [a.name for a in n.names]
    joined = " ".join(names)
    for bad in ("homeassistant", "self_consumption_compare", "optimizer", "Plan"):
        assert bad not in joined


def test_net_return_hand_computed_and_wear_kept():
    r = returns.net_return_after_wear(NET, loss_kwh=1.5)
    assert r.value == pytest.approx(30 + 12 - 5)
    assert r.kind is Kind.REALISED and r.unit == "EUR"
    assert r.basis["wear_eur"] == -5.0 and r.basis["loss_kwh"] == 1.5
    zero_wear = returns.net_return_after_wear(NetReturn(1, 2, 0.0, 0, 3))
    assert zero_wear.basis["wear_eur"] == 0.0


def test_loss_uses_efficiency_band():
    spec = BatterySpec(capacity_kwh=10.0)
    assert returns.roundtrip_loss_kwh(10.0, spec, 1.0) == pytest.approx(
        10 * (1 - 0.97 * 0.97)
    )
    assert returns.roundtrip_loss_kwh(10.0, spec, 4.0) == pytest.approx(
        10 * (1 - 0.94 * 0.94)
    )
    with pytest.raises(ValueError, match="must be"):
        returns.roundtrip_loss_kwh(-1.0, spec, 1.0)


def test_savings_vs_no_battery_and_self_consumption():
    assert returns.savings_vs_baseline(NET).value == pytest.approx(42.0)
    sc = NetReturn(20.0, 10.0, 0.0, 0.0, 30.0)
    r = returns.savings_vs_baseline(NET, sc)
    assert r.quantity == "savings_vs_self_consumption"
    assert r.value == pytest.approx(37.0 - 30.0)
    # Totals are compared: the SoC adjust of both sides counts.
    system = NetReturn(20.0, 10.0, -3.0, 2.0, 29.0)
    baseline = NetReturn(0.0, 0.0, 0.0, 0.0, 26.5)
    assert returns.savings_vs_baseline(system, baseline).value == pytest.approx(2.5)


def test_residual_default_and_user_life_with_provenance():
    asof = date(2030, 1, 1)
    r = returns.residual_value(10000.0, D0, asof)
    age = (asof - D0).days / returns.DAYS_PER_YEAR
    assert r.value == pytest.approx(10000 * (1 - age / 15.0))
    assert r.basis["origin"] is Origin.UNCONFIRMED
    u = returns.residual_value(10000.0, D0, asof, life_years=10.0)
    assert u.value == pytest.approx(10000 * (1 - age / 10.0))
    assert u.basis["origin"] is Origin.USER


def test_residual_floored_and_not_before_purchase():
    assert returns.residual_value(1000.0, D0, date(2100, 1, 1)).value == 0.0
    assert returns.residual_value(1000.0, D0, date(2024, 1, 1)).value == 1000.0


@pytest.mark.parametrize("inv", [None, 0.0, -5.0])
def test_residual_unknown_investment(inv):
    r = returns.residual_value(inv, D0, date(2026, 1, 1))
    assert r.value is None and r.reason == ROI_UNAVAILABLE_NO_INVESTMENT


def test_residual_rejects_bad_life():
    with pytest.raises(ValueError, match="must be"):
        returns.residual_value(100.0, D0, D0, life_years=0)


MIN = returns.ROI_MIN_SAMPLE_DAYS


def test_payback_value():
    # (12,000 - 9) / 0.30 = 39,970 days, not the time to earn back depreciation.
    p = returns.payback_time(12000.0, 9.0, 0.30, MIN)
    assert p.value == pytest.approx(39970.0)
    assert p.unit == "d" and p.basis["recovered"] is False


@pytest.mark.parametrize("inv", [None, 0.0])
def test_payback_unknown_investment(inv):
    p = returns.payback_time(inv, 0.0, 2.0, MIN)
    assert p.value is None and p.reason == ROI_UNAVAILABLE_NO_INVESTMENT


@pytest.mark.parametrize("days", [0, MIN - 1])
def test_payback_insufficient_history(days):
    p = returns.payback_time(1000.0, 10.0, 2.0, days)
    assert p.value is None and p.reason == "insufficient_history"


@pytest.mark.parametrize("rate", [0.0, -1.0, None, float("nan")])
def test_payback_no_positive_rate(rate):
    p = returns.payback_time(1000.0, 10.0, rate, MIN)
    assert p.value is None and p.reason == ROI_PAYBACK_UNAVAILABLE_NO_BENEFIT


@pytest.mark.parametrize("cumulative", [1000.0, 1500.0])
def test_payback_fully_recovered_is_zero_flagged(cumulative):
    full = returns.payback_time(1000.0, cumulative, 1.0, MIN)
    assert full.value == 0.0 and full.basis["recovered"] is True


def test_device_return_and_summary():
    a = returns.device_return(
        "battery",
        NET,
        period_days=10,
        investment_eur=1000.0,
        invested_on=D0,
        as_of=D0,
    )
    assert a.net_return.value == 37.0
    b = returns.device_return(
        "boiler",
        NET,
        period_days=10,
        investment_eur=None,
        invested_on=None,
        as_of=D0,
        device_class="smart_boiler",
    )
    assert b.payback_days.reason == ROI_UNAVAILABLE_NO_INVESTMENT
    s = returns.summarize([a, b], {"battery": 1000.0, "boiler": None}, period_days=10)
    assert s.total.net_return.value == 74.0
    assert s.total.payback_days.reason == ROI_UNAVAILABLE_NO_INVESTMENT
    s2 = returns.summarize([a, a], {"battery": 1000.0}, period_days=10)
    assert s2.total.residual_value.value == 2000.0
    # Period of 10 days is below the minimum sample: unknown, not a number.
    assert s2.total.payback_days.reason == "insufficient_history"


def test_summary_payback_uses_summed_cumulative_and_mean():
    kw = {"investment_eur": 1000.0, "invested_on": D0, "as_of": D0, "period_days": MIN}
    a = returns.device_return("battery", NET, **kw)
    s = returns.summarize([a, a], {"battery": 1000.0}, period_days=MIN)
    cumulative = 2 * 37.0
    mean = 2 * 37.0 / MIN
    assert s.total.payback_days.value == pytest.approx((2000.0 - cumulative) / mean)


def test_reason_values_match_const_catalogue():
    from custom_components.alpha_ems_manager.data_provider import reasons

    assert reasons.REASON_NO_INVESTMENT == ROI_UNAVAILABLE_NO_INVESTMENT
    assert reasons.REASON_NO_REALISED_BENEFIT == ROI_PAYBACK_UNAVAILABLE_NO_BENEFIT


def _dates(start: date, days: int) -> list[date]:
    return [start + timedelta(days=i) for i in range(days)]


WINTER = _dates(date(2026, 12, 1), 90)  # Dec, Jan, Feb
SUMMER = _dates(date(2026, 6, 1), 92)  # Jun, Jul, Aug


def test_seasonal_profile_sums_to_one_and_has_twelve_months():
    assert len(returns.SEASONAL_PV_YIELD_SHARE) == 12
    assert sum(returns.SEASONAL_PV_YIELD_SHARE) == pytest.approx(1.0)


def test_seasonal_payback_summer_factor_below_one_is_longer_than_plain():
    # AC-3 literal: factor < 1 for the observed months -> longer than plain.
    plain = returns.payback_time(5000.0, 100.0, 2.0, len(SUMMER))
    seasonal = returns.payback_seasonal(5000.0, 100.0, 2.0, len(SUMMER), SUMMER)
    assert seasonal.basis["factor"] < 1.0
    assert seasonal.value > plain.value
    assert seasonal.value == pytest.approx(plain.value / seasonal.basis["factor"])


def test_seasonal_payback_winter_only_factor_above_one_is_shorter_than_plain():
    # The realistic case for winter-only data: low PV share -> factor > 1 ->
    # the trailing mean is scaled up and the seasonal payback is shorter.
    plain = returns.payback_time(5000.0, 100.0, 2.0, len(WINTER))
    seasonal = returns.payback_seasonal(5000.0, 100.0, 2.0, len(WINTER), WINTER)
    assert seasonal.basis["factor"] > 1.0
    assert 0 < seasonal.value < plain.value


def test_seasonal_payback_basis_names_source_label_and_coverage():
    # AC-5
    b = returns.payback_seasonal(5000.0, 100.0, 2.0, len(WINTER), WINTER).basis
    assert b["factor_source"] == "static_pv_yield_profile"
    assert b["label"] == "estimate"
    assert b["months_covered"] == 3
    assert b["days_covered"] == 90
    assert b["months_needed"] == returns.SEASONAL_MIN_MONTHS


def test_seasonal_payback_needs_enough_months_else_reason():
    # AC-2: 60 days in two months -> no number, a catalogue reason.
    two = _dates(date(2026, 1, 1), 59)
    r = returns.payback_seasonal(5000.0, 100.0, 2.0, len(two), two)
    assert r.value is None and r.reason == "insufficient_history"
    assert r.basis["months_covered"] == 2 and r.basis["factor"] is None
    # Months with fewer than the minimum days do not count.
    thin = _dates(date(2026, 1, 20), 40)  # 12 + 28 days in Jan, Feb: 2 months
    assert returns.payback_seasonal(5000.0, 100.0, 2.0, 40, thin).value is None
    assert returns.payback_seasonal(5000.0, 100.0, 2.0, 40, []).value is None


def test_seasonal_payback_carries_the_plain_reasons():
    none = returns.payback_seasonal(None, 100.0, 2.0, 90, WINTER)
    assert none.reason == ROI_UNAVAILABLE_NO_INVESTMENT
    few = returns.payback_seasonal(5000.0, 100.0, 2.0, 5, WINTER)
    assert few.reason == "insufficient_history"
    nobenefit = returns.payback_seasonal(5000.0, 100.0, 0.0, 90, WINTER)
    assert nobenefit.reason == ROI_PAYBACK_UNAVAILABLE_NO_BENEFIT
    done = returns.payback_seasonal(1000.0, 1500.0, 2.0, 90, WINTER)
    assert done.value == 0.0 and done.basis["recovered"] is True


def test_plain_payback_is_unchanged_by_the_seasonal_estimate():
    # AC-1: payback_days of a device return stays open / trailing mean.
    kw = {"investment_eur": 1000.0, "invested_on": D0, "as_of": D0, "period_days": MIN}
    a = returns.device_return("battery", NET, window_dates=WINTER[:MIN], **kw)
    b = returns.device_return("battery", NET, **kw)
    assert a.payback_days.value == b.payback_days.value
    assert a.payback_days.basis == {"recovered": False}
