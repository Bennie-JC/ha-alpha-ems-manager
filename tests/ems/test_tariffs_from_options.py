"""Tests for the option-driven price builder."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager.ems.tariffs import (
    TariffOptions,
    options_from_mapping,
    prices_for_quarters,
)

AMS = ZoneInfo("Europe/Amsterdam")
D = date(2027, 1, 1)


def _starts(first_local: datetime, n: int) -> list[datetime]:
    first = first_local.astimezone(UTC)
    return [first + timedelta(minutes=15 * i) for i in range(n)]


def _opts(**kw) -> TariffOptions:
    return TariffOptions(rules_from=D, energy_tax_eur_kwh=0.10, **kw)


def test_after_date_uses_2027_rules():
    s = _starts(datetime(2027, 1, 1, tzinfo=AMS), 1)
    imp, exp = prices_for_quarters([0.10], s, _opts(), AMS)
    assert imp[0] == pytest.approx(0.26015, abs=1e-9)
    assert exp[0] == pytest.approx(0.1182, abs=1e-9)


def test_before_date_nets():
    s = _starts(datetime(2026, 12, 31, 23, 45, tzinfo=AMS), 1)
    imp, exp = prices_for_quarters([0.10], s, _opts(), AMS)
    assert exp == imp
    assert imp[0] == pytest.approx(0.26015, abs=1e-9)


def test_straddle_switches_at_local_midnight():
    s = _starts(datetime(2026, 12, 31, 23, 0, tzinfo=AMS), 8)
    imp, exp = prices_for_quarters([0.10] * 8, s, _opts(), AMS)
    assert exp[:4] == imp[:4]
    for e in exp[4:]:
        assert e == pytest.approx(0.1182, abs=1e-9)


def test_refund_only_on_or_after_date():
    s = _starts(datetime(2026, 12, 31, 23, 0, tzinfo=AMS), 8)
    _, base = prices_for_quarters([0.10] * 8, s, _opts(), AMS)
    _, ref = prices_for_quarters(
        [0.10] * 8, s, _opts(export_tax_refund_eur_kwh=0.03), AMS
    )
    assert ref[:4] == base[:4]
    for a, b in zip(ref[4:], base[4:], strict=True):
        assert a - b == pytest.approx(0.03, abs=1e-12)


def test_negative_market_not_clamped():
    s = _starts(datetime(2027, 1, 1, tzinfo=AMS), 1)
    _, exp = prices_for_quarters([-0.05], s, _opts(), AMS)
    assert exp[0] == pytest.approx(-0.0318, abs=1e-9)


def test_local_date_used_not_utc():
    # 00:00 local on 1 Jan is 23:00 UTC on 31 Dec.
    s = _starts(datetime(2027, 1, 1, 0, 0, tzinfo=AMS), 1)
    assert s[0].date() == date(2026, 12, 31)
    _, exp = prices_for_quarters([0.10], s, _opts(), AMS)
    assert exp[0] == pytest.approx(0.1182, abs=1e-9)


def test_empty_and_length():
    assert prices_for_quarters([], [], _opts(), AMS) == ([], [])
    s = _starts(datetime(2027, 3, 28, tzinfo=AMS), 92)
    imp, exp = prices_for_quarters([0.1] * 92, s, _opts(), AMS)
    assert len(imp) == len(exp) == 92


@pytest.mark.parametrize("opts", [{}, {"tariff_rules_from": ""}])
def test_mapping_none(opts):
    assert options_from_mapping(opts) is None


def test_mapping_ok():
    o = options_from_mapping(
        {
            "tariff_rules_from": "2027-01-01",
            "energy_tax_eur_kwh": 0.1,
            "export_tax_refund_eur_kwh": "0.02",
        }
    )
    assert o == TariffOptions(D, 0.1, 0.02)


@pytest.mark.parametrize(
    "opts",
    [
        {"tariff_rules_from": "nope"},
        {"tariff_rules_from": "2027-01-01", "energy_tax_eur_kwh": -0.1},
        {"tariff_rules_from": "2027-01-01", "energy_tax_eur_kwh": float("nan")},
        {"tariff_rules_from": "2027-01-01", "export_tax_refund_eur_kwh": -1},
        {"tariff_rules_from": "2027-01-01", "export_tax_refund_eur_kwh": "x"},
    ],
)
def test_mapping_invalid(opts):
    with pytest.raises(ValueError, match="must"):
        options_from_mapping(opts)


def test_length_mismatch_raises():
    with pytest.raises(ValueError, match="must"):
        prices_for_quarters([0.1], [], _opts(), AMS)
