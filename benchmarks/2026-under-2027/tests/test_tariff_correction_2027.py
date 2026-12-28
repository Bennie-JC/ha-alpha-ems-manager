"""Pin the 2027 tariff correction (commit 7f2735a) at the benchmark's price path.

Every 2026 quarter is priced with the 2027 Frank profile from the bundled tariff
registry (``scripts/tariffs_2027.py`` ``price_quarters``), through the
integration's own ``calculator.supplier_quarter_tariffs``:

* import = (market + purchase markup excl. VAT + energy tax) x (1 + VAT)
  = (m + 0.01815 / 1.21 + 0.08802) x 1.21, so 0.1246542 EUR/kWh at m = 0;
* export = max(m + 0.01815 feed-in markup, 0.5 x m), the floor only at m > 0,
  no feed-in cost per kWh in the profile, no VAT, no netting;
* the annual tax reduction (519.58 excl. VAT, x 1.21 as in the integration's
  ``ems/comparison/simulator.py``) is a fixed item, counted once per period and
  never per kWh.
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

_BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_BASE / "scripts"))

import run_benchmark as rb  # noqa: E402
import strategies as st  # noqa: E402

T27 = rb._tariffs()
# fictional example: the rows below carry no battery flow, so only the start SoC
# and the time zone are read (the canonical file is kept outside git)
CAL = st.load_calibration(_BASE / "config" / "calibration.example.json")
# 2026 quarters (winter and summer time): the correction must give them the 2027
# profile with its markups.
STARTS_2026 = (
    datetime(2026, 2, 10, 11, 0, tzinfo=UTC),
    datetime(2026, 7, 15, 10, 0, tzinfo=UTC),
)


def _registry_values():
    regime = T27.load_regime()
    reg_mod = T27._load("registry")
    profile = reg_mod.profile_at(
        regime.registry, T27.DEFAULT_SUPPLIER, T27.DEFAULT_CONTRACT, T27.REGIME_DATE
    )
    markups = {
        c.kind: c for c in profile.components if c.confirmed and c.unit == "eur_per_kwh"
    }
    return regime, markups


def test_registry_derivation_of_the_expected_prices():
    regime, markups = _registry_values()
    assert regime.energy_tax_excl == 0.08802 and regime.vat == 0.21
    purchase = markups["purchase_markup"]
    assert purchase.value == 0.01815 and purchase.incl_vat
    assert markups["feed_in_markup"].value == 0.01815
    assert "feed_in_fee_per_kwh" not in markups  # no export cost per kWh
    import_at_0 = (0.0 + purchase.value / (1 + regime.vat) + 0.08802) * 1.21
    assert round(import_at_0, 5) == 0.12465


@pytest.mark.parametrize("start", STARTS_2026)
@pytest.mark.parametrize(
    ("market", "imp", "exp"),
    [
        (0.0, 0.1246542, 0.01815),
        (0.10, 0.2456542, 0.11815),
        (-0.05, 0.0641542, -0.03185),
        (-0.20, -0.1173458, -0.18185),
    ],
)
def test_2026_quarter_prices_under_the_2027_correction(start, market, imp, exp):
    (q,) = T27.price_quarters([market], [start], T27.load_regime())
    assert q.start == start  # own timestamp kept, only the profile date moves
    assert q.import_price == pytest.approx(imp, abs=1e-9)
    assert q.export_price == pytest.approx(exp, abs=1e-9)
    assert round(q.import_price, 5) == round(imp, 5)


def test_market_zero_gives_the_client_figures():
    (q,) = T27.price_quarters([0.0], [STARTS_2026[0]], T27.load_regime())
    assert round(q.import_price, 5) == 0.12465
    assert round(q.export_price, 5) == 0.01815


def _row(imp_kwh: float, exp_kwh: float, n: int = 96):
    regime = T27.load_regime()
    start = STARTS_2026[0]
    starts = [start + timedelta(minutes=15 * i) for i in range(n)]
    prices = T27.price_quarters([0.05] * n, starts, regime)
    days = n / 96.0
    fixed = T27.fixed_items(regime)
    tr = st.MonthTrace(
        imp=[imp_kwh] * n,
        exp=[exp_kwh] * n,
        charge=[0.0] * n,
        discharge=[0.0] * n,
        soc=[CAL.start_soc_kwh] * n,
        curtail=[0.0] * n,
        start_soc=CAL.start_soc_kwh,
    )
    row = rb.strategy_row(
        tr,
        CAL,
        T27,
        prices,
        fixed.cost_eur(days),
        0.2,
        regime.energy_tax_excl * (1 + regime.vat),
        fixed.tax_reduction_eur_year * days / 365.0,
    )
    return row, prices, fixed, days


def test_tax_reduction_is_counted_once_not_per_kwh():
    small, prices, fixed, days = _row(0.1, 0.0)
    large, _, _, _ = _row(1.0, 0.5)
    # Credit once per period: 519.58 x 1.21 pro rata per day, independent of kWh.
    credit = 519.58 * 1.21 * days / 365.0
    assert small["tax_reduction_eur"] == pytest.approx(credit)
    assert large["tax_reduction_eur"] == small["tax_reduction_eur"]
    assert (
        large["fixed_eur"]
        == small["fixed_eur"]
        == pytest.approx(
            (fixed.fixed_monthly_eur + fixed.feed_in_fixed_month_eur)
            * 12
            * days
            / 365.0
            - credit
        )
    )
    # The cost difference is exactly the per-kWh prices: no reduction per kWh.
    d_cost = sum(0.9 * p.import_price - 0.5 * p.export_price for p in prices)
    assert large["total_cost_eur"] - small["total_cost_eur"] == pytest.approx(d_cost)
    # Energy tax owed scales with the import; the reduction does not.
    assert large["energy_tax_owed_eur"] == pytest.approx(
        10 * small["energy_tax_owed_eur"]
    )
    assert small["energy_tax_owed_eur"] == pytest.approx(0.1 * 96 * 0.08802 * 1.21)


def test_export_never_nets_against_import():
    # Same kWh in and out: the import price is far above the export price, so
    # the per-kWh cost is not zero (no salderen in 2027).
    row, prices, _, _ = _row(0.5, 0.5)
    assert row["variable_cost_eur"] == pytest.approx(
        sum(0.5 * (p.import_price - p.export_price) for p in prices)
    )
    assert row["variable_cost_eur"] > 0
