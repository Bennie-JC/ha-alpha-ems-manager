"""Tests for the 2027 tariff cost module (scripts/tariffs_2027.py)."""

from __future__ import annotations

import dataclasses
import hashlib
import importlib.util
import json
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import private_results
import pytest

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parent / "scripts" / "tariffs_2027.py"
ASSUMPTIONS = HERE.parent / "assumptions.md"
ROOT = HERE.parents[2]

_spec = importlib.util.spec_from_file_location("tariffs_2027", SCRIPT)
t27 = importlib.util.module_from_spec(_spec)
sys.modules["tariffs_2027"] = t27
_spec.loader.exec_module(t27)

VAT = 0.21
TAX = 0.08802
MARKUP_EXCL = 0.01815 / 1.21  # 0.015
FEED_IN_MARKUP = 0.01815
START = datetime(2027, 3, 1, 12, 0, tzinfo=t27.TZ)


def _prices(market, regime=None):
    regime = regime or t27.load_regime()
    starts = [START + timedelta(minutes=15 * i) for i in range(len(market))]
    return t27.price_quarters(market, starts, regime)


# AC-1 -------------------------------------------------------------------
@pytest.mark.parametrize("market", [-0.05, 0.02, 0.25])
def test_prices_equal_hand_calculation(market):
    (p,) = _prices([market])
    assert p.import_price == pytest.approx((market + 0.015 + 0.08802) * 1.21)
    # The floor (0.5 x market, positive market only) never binds here.
    floor = 0.5 * market if market > 0 else float("-inf")
    assert p.export_price == pytest.approx(max(market + FEED_IN_MARKUP, floor))
    assert p.export_price == pytest.approx(market + FEED_IN_MARKUP)


def test_hand_values_are_literal():
    a, b, c = _prices([-0.05, 0.02, 0.25])
    assert a.import_price == pytest.approx(0.0641542)
    assert b.import_price == pytest.approx(0.1488542)
    assert c.import_price == pytest.approx(0.4271542)
    assert (a.export_price, b.export_price, c.export_price) == pytest.approx(
        (-0.03185, 0.03815, 0.26815)
    )


def _with_feed_in_cost(fee):
    """Registry copy whose 2027 profile carries a feed-in cost per kWh."""
    reg = t27.load_regime()
    reg_mod = t27._load("registry")
    profile = reg_mod.profile_at(
        reg.registry, t27.DEFAULT_SUPPLIER, "dynamic", t27.REGIME_DATE
    )
    comp = dataclasses.replace(
        next(c for c in profile.components if c.kind == "purchase_markup"),
        kind="feed_in_fee_per_kwh",
        value=fee,
        incl_vat=True,
        confirmed=True,
        status="confirmed",
    )
    new = dataclasses.replace(profile, components=(*profile.components, comp))
    registry = dataclasses.replace(
        reg.registry,
        profiles=tuple(new if p is profile else p for p in reg.registry.profiles),
    )
    return dataclasses.replace(reg, registry=registry)


def test_floor_binds_at_positive_market_not_at_negative():
    # Synthetic 0.20 EUR/kWh feed-in cost drags the base below 0.5 x market.
    regime = _with_feed_in_cost(0.20)
    neg, pos = _prices([-0.05, 0.25], regime)
    assert pos.export_price == pytest.approx(0.125)  # floor 0.5 x 0.25 binds
    assert neg.export_price == pytest.approx(-0.05 + FEED_IN_MARKUP - 0.20)  # no floor
    assert neg.export_price < 0.5 * -0.05


def test_floor_rule_evaluated_at_025_via_integration_floor_feed_in():
    floor = t27._load("calculator").floor_feed_in
    assert floor(0.26815, 0.25, 0.5) == pytest.approx(0.26815)
    assert floor(0.06, 0.25, 0.5) == pytest.approx(0.125)
    assert floor(-0.03185, -0.05, 0.5) == pytest.approx(-0.03185)


def test_regime_is_2027_without_netting():
    r = t27.load_regime()
    assert r.energy_tax_excl == 0.08802 and r.vat == 0.21
    assert r.tax_reduction_eur_year == 519.58


# AC-2 -------------------------------------------------------------------
def test_fixed_items_never_enter_per_kwh_prices():
    base = _prices([0.05])[0]
    for fixed in (0.0, 7.0, 7.25, 1000.0):
        regime = t27.load_regime()
        t27.fixed_items(regime, fixed)
        assert _prices([0.05], regime)[0] == base
    assert base.import_price == pytest.approx((0.05 + 0.015 + 0.08802) * 1.21)
    assert not hasattr(base, "fixed_monthly_eur")
    assert not hasattr(base, "tax_reduction_eur_year")


def test_tax_reduction_changes_no_price():
    r = t27.load_regime()
    other = dataclasses.replace(r, tax_reduction_eur_year=0.0)
    assert _prices([0.05], other) == _prices([0.05], r)


def test_fixed_items_default_and_sensitivity():
    r = t27.load_regime()
    default = t27.fixed_items(r)
    assert default.fixed_monthly_eur == 7.25
    assert default.feed_in_fixed_month_eur == 0.0
    assert default.tax_reduction_excl_vat_eur_year == 519.58
    assert default.tax_reduction_eur_year == pytest.approx(628.69, abs=0.005)
    sens = t27.fixed_items(r, 7.00)
    assert sens.fixed_monthly_eur == 7.00
    assert default.cost_eur(365) == pytest.approx(7.25 * 12 - 628.6918)
    assert sens.cost_eur(365) == pytest.approx(7.00 * 12 - 628.6918)
    assert default.cost_eur(0) == 0


def test_variable_cost_is_per_kwh_only():
    prices = _prices([-0.05, 0.25])
    cost = t27.variable_cost_eur([1.0, 0.0], [0.0, 2.0], prices)
    assert cost == pytest.approx(prices[0].import_price - 2 * prices[1].export_price)


def test_missing_profile_raises():
    r = dataclasses.replace(t27.load_regime(), supplier_id="no-such-supplier")
    with pytest.raises(ValueError, match="no registry profile"):
        _prices([0.1], r)


# AC-3 -------------------------------------------------------------------
def _registry_json():
    return json.loads(t27.registry_path().read_text(encoding="utf-8"))


def test_row_status_equals_registry_status():
    doc = _registry_json()
    profile = next(
        p
        for p in doc["profiles"]
        if p["supplier_id"] == t27.DEFAULT_SUPPLIER and p["valid_to"] is None
    )
    stat = next(s for s in doc["statutory_rules"] if s["year"] == 2027)
    rows = t27.value_rows(t27.load_regime())
    by = {}
    for r in rows:
        by.setdefault(r["name"], []).append(r)
    assert by["energy_tax"][0]["status"] == stat["status"]
    assert by["tax_reduction"][0]["status"] == stat["status"]
    for comp in profile["components"]:
        match = [r for r in by[comp["kind"]] if r["value"] == comp["value"]]
        assert match, comp
        assert match[0]["status"] == comp["status"]


def test_fixed_monthly_shows_status_and_pending_note():
    row = next(
        r for r in t27.value_rows(t27.load_regime()) if r["name"] == "fixed_monthly"
    )
    assert row["value"] == 7.25 and row["status"] == "confirmed"
    assert "pending" in row["flag"]
    assert "re-confirmation" in row["note"]
    md = ASSUMPTIONS.read_text(encoding="utf-8")
    line = next(x for x in md.splitlines() if x.startswith("| fixed_monthly"))
    assert "confirmed" in line and "pending" in line


def test_feed_in_costs_are_an_assumption_of_zero():
    rows = {r["name"]: r for r in t27.value_rows(t27.load_regime())}
    for name in ("feed_in_fee_per_kwh", "feed_in_fee_fixed_month"):
        assert rows[name]["status"] == "assumption"
        assert rows[name]["value"] == 0.0
    md = ASSUMPTIONS.read_text(encoding="utf-8")
    assert "| feed_in_fee_per_kwh | 0.0 | EUR/kWh | assumption |" in md


def test_assumptions_md_matches_generator():
    assert ASSUMPTIONS.read_text(encoding="utf-8") == t27.render_assumptions()


# AC-4 -------------------------------------------------------------------
def test_assumptions_pin_data_version_and_sha256():
    path = t27.registry_path()
    doc = json.loads(path.read_text(encoding="utf-8"))
    md = ASSUMPTIONS.read_text(encoding="utf-8")
    assert f"registry data_version: {doc['data_version']}" in md
    assert hashlib.sha256(path.read_bytes()).hexdigest() in md


# AC-5 -------------------------------------------------------------------
def test_nothing_under_custom_components_changed():
    """No commit of this benchmark changes the integration (custom_components)."""
    assert private_results.benchmark_commits_touching("custom_components") == []


def test_cli_report_runs_read_only():
    before = t27.registry_sha256()
    out = subprocess.run(
        [sys.executable, "-I", str(SCRIPT), "--report", "--fixed-monthly", "7.00"],
        capture_output=True,
        text=True,
        check=True,
    )
    data = json.loads(out.stdout)
    assert data["fixed_items"]["fixed_monthly_eur"] == 7.0
    assert t27.registry_sha256() == before


def test_tax_reduction_vat_matches_integration_simulator():
    """VAT treatment pinned: 519.58 x 1.21 = 628.69, like the simulator."""
    r = t27.load_regime()
    items = t27.fixed_items(r)
    assert items.tax_reduction_eur_year == pytest.approx(628.6918)
    assert round(items.tax_reduction_eur_year, 2) == 628.69
    src = ROOT / "custom_components/alpha_ems_manager/ems/comparison/simulator.py"
    assert "(red_rule.value or 0.0) * (1.0 + vat)" in src.read_text(encoding="utf-8")
    md = ASSUMPTIONS.read_text(encoding="utf-8")
    assert "628.69" in md and "VAT on the tax reduction" in md


# 2026 quarters are priced with the 2027 profile (tariff-fix) ---------------
def _expected_prices(regime, market):
    """All-in prices derived from the registry profile, not hard-coded."""
    profile = t27._load("registry").profile_at(
        regime.registry, regime.supplier_id, regime.contract_id, t27.REGIME_DATE
    )
    reg = t27._load("registry")
    markup = sum(
        c.value / (1 + regime.vat) if c.incl_vat else c.value
        for c in profile.components
        if c.kind == "purchase_markup" and c.confirmed
    )
    bonus = sum(
        reg.feed_in_sign(c.kind) * c.value
        for c in profile.components
        if c.kind in reg.FEED_IN_PER_KWH_KINDS
        and c.confirmed
        and c.unit == "eur_per_kwh"
    )
    return (
        (market + markup + regime.energy_tax_excl) * (1 + regime.vat),
        market + bonus,
    )


@pytest.mark.parametrize("market", [0.0, 0.10])
@pytest.mark.parametrize(
    "start",
    [
        datetime(2026, 7, 1, 12, 0, tzinfo=t27.TZ),  # 2026 summer
        datetime(2026, 12, 31, 23, 45, tzinfo=t27.TZ),  # last 2026 quarter
    ],
)
def test_2026_quarter_gets_the_2027_profile_with_markups(start, market):
    regime = t27.load_regime()
    (p,) = t27.price_quarters([market], [start], regime)
    exp_import, exp_export = _expected_prices(regime, market)
    assert p.start == start  # the quarter keeps its own timestamp
    assert p.import_price == pytest.approx(exp_import)
    assert p.export_price == pytest.approx(exp_export)
    # Pinned literals (market 0 / 0.10): 2026 profile would give 0.1065 / 0.10.
    assert p.import_price == pytest.approx(
        {0.0: 0.12465, 0.10: 0.24565}[market], abs=1e-4
    )
    assert p.export_price == pytest.approx(
        {0.0: 0.01815, 0.10: 0.11815}[market], abs=1e-4
    )


def test_2026_and_2027_quarters_price_identically():
    regime = t27.load_regime()
    a = t27.price_quarters([0.05], [datetime(2026, 3, 1, tzinfo=t27.TZ)], regime)[0]
    b = t27.price_quarters([0.05], [datetime(2027, 3, 1, tzinfo=t27.TZ)], regime)[0]
    assert (a.import_price, a.export_price) == (b.import_price, b.export_price)


def test_fixed_items_use_the_2027_profile():
    regime = t27.load_regime()
    profile = t27._load("registry").profile_at(
        regime.registry, regime.supplier_id, regime.contract_id, t27.REGIME_DATE
    )
    fixed = sum(
        c.value if c.incl_vat else c.value * (1 + regime.vat)
        for c in profile.components
        if c.kind == "fixed_monthly" and c.confirmed
    )
    feed_fee = sum(
        c.value for c in profile.components if c.kind == "feed_in_fee_fixed_month"
    )
    items = t27.fixed_items(regime)
    assert items.fixed_monthly_eur == pytest.approx(fixed)
    assert items.feed_in_fixed_month_eur == pytest.approx(feed_fee)


# DST: the real timestamp still drives the quarter count and local time -------
def _local_day_starts(day: datetime) -> list[datetime]:
    """UTC quarter starts from local midnight to the next local midnight."""
    start = day.astimezone(UTC)
    end = (day + timedelta(days=1)).astimezone(UTC)
    n = int((end - start) / timedelta(minutes=15))
    return [start + timedelta(minutes=15 * i) for i in range(n)]


def _hours(spring: bool) -> list[int]:
    if spring:  # 02:00-02:45 does not exist
        return [h for h in range(24) if h != 2 for _ in range(4)]
    # 02:00-02:45 happens twice
    return [h for h in range(24) for _ in range(8 if h == 2 else 4)]


@pytest.mark.parametrize(
    ("day", "count", "spring"),
    [
        (datetime(2026, 3, 29, tzinfo=t27.TZ), 92, True),
        (datetime(2026, 10, 25, tzinfo=t27.TZ), 100, False),
    ],
)
def test_dst_day_keeps_real_starts_local_hours_and_2027_markups(day, count, spring):
    regime = t27.load_regime()
    starts = _local_day_starts(day)
    assert len(starts) == count
    market = [i / 1000 for i in range(count)]  # non-flat: a distinct price each
    prices = t27.price_quarters(market, starts, regime)
    assert len(prices) == count
    # Each result keeps its own start (fails if REGIME_STAMP were passed on).
    assert [p.start for p in prices] == starts
    assert all(p.start != t27.REGIME_STAMP for p in prices)
    assert [p.start.astimezone(t27.TZ).hour for p in prices] == _hours(spring)
    # Price i belongs to market i: order and pairing survive the DST shift.
    assert [p.market for p in prices] == market
    for p, m in zip(prices, market, strict=True):
        exp_import, exp_export = _expected_prices(regime, m)
        assert p.import_price == pytest.approx(exp_import)
        assert p.export_price == pytest.approx(exp_export)
    # Pinned literal: the first quarter at local 03:00 (index 8 in spring, 16 in
    # autumn) carries the 2027 purchase markup and feed-in markup.
    k = 8 if spring else 16
    assert prices[k].start.astimezone(t27.TZ).hour == 3
    m = k / 1000
    assert prices[k].import_price == pytest.approx(
        {8: 0.1343342, 16: 0.1440142}[k], abs=1e-9
    )
    assert prices[k].export_price == pytest.approx(m + 0.01815, abs=1e-12)
