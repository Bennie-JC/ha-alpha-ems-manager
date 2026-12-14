"""Parity: the twin tariff equals the product calculator for import and export."""

from datetime import UTC, datetime

import numpy as np
import pytest
from twin.ems_core import load_ems
from twin.tariff import TariffParams

SPOTS = [-0.50, -0.20, -0.0182, -0.01, 0.0, 0.01, 0.05, 0.10, 0.25, 0.80]
START = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)


def _profile():
    """Synthetic contract with the same markups as the twin defaults, all confirmed."""
    reg = load_ems("tariffs").registry

    def comp(kind, value, incl_vat):
        return reg.Component(
            kind=kind,
            value=value,
            unit="eur_per_kwh",
            incl_vat=incl_vat,
            condition=None,
            confirmed=True,
            note=None,
        )

    return reg.Profile(
        supplier_id="synthetic",
        contract_id="dynamic",
        valid_from=START.date(),
        valid_to=None,
        version=1,
        source=reg.Source(
            url="https://example.invalid", retrieved_at=START.date(), doc_date=None
        ),
        resolution="quarter",
        battery_double_tax="unknown",
        components=(
            comp("purchase_markup", 0.01815, True),
            comp("feed_in_markup", 0.0182, False),
        ),
    )


@pytest.mark.parametrize("scenario", ["2026", "2027"])
def test_twin_prices_equal_product_prices(scenario):
    calc = load_ems("tariffs").calculator
    tariff = TariffParams.scenario(scenario)
    profile = _profile()
    for spot in SPOTS:
        product = calc._tariff_for(
            START, spot, profile, tariff.energy_tax_eur_kwh, tariff.vat, None
        )
        assert tariff.import_price(spot) == pytest.approx(
            product.import_price, abs=1e-12
        )
        assert tariff.export_price(spot) == pytest.approx(
            product.net_feed_in, abs=1e-12
        )
    arr = np.array(SPOTS)
    np.testing.assert_allclose(tariff.export_price(arr), arr + 0.0182, atol=1e-12)


def test_product_markup_basis_is_the_twin_basis():
    """0.01815 incl. VAT is 0.015 excl.; the export markup carries no VAT."""
    calc = load_ems("tariffs").calculator
    assert calc._markup_excl_vat(_profile(), 0.21) == pytest.approx(
        TariffParams().import_markup_eur_kwh
    )
