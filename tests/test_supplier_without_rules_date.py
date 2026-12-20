"""Beta.61 state: supplier set, empty ``tariff_rules_from``, own-store prices.

Regression pin (#1174). All data is invented market prices; the supplier is a
bundled registry profile. Before the fix the price sensors were unknown and the
LP saw the bare market price.
"""

from __future__ import annotations

from datetime import date, datetime
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from custom_components.alpha_ems_manager.const import PRICE_SENSOR_PRECISION
from custom_components.alpha_ems_manager.ems.tariffs.registry import load_effective
from custom_components.alpha_ems_manager.ems_runtime import registry_notice
from tests import test_price_sensors as ps


def make_config() -> SimpleNamespace:
    return SimpleNamespace(
        tariff_rules_from="",
        energy_tax_eur_kwh=None,
        feed_in_fee_eur_kwh=None,
        supplier_id="zonneplan",
        contract_id="dynamic",
        # Zonneplan 2027 is version 2 since its purchase fee was added (#2647).
        user_terms={"confirmed_profile_version": 2},
    )


@pytest.fixture(autouse=True)
def supplier_today(monkeypatch):
    # The bundled registry is primed by setup; load it here so the test does not
    # depend on another test having primed the module cache.
    bundled, state = load_effective(None)
    monkeypatch.setattr(registry_notice, "_BUNDLED", bundled)
    monkeypatch.setattr(registry_notice, "_STATE", state)
    monkeypatch.setattr(ps.sensor_module.dt_util, "utcnow", lambda: ps.NOW)
    with patch.object(registry_notice.dt_util, "now") as now:
        now.return_value = datetime(2030, 1, 10, 12, 0)
        assert now.return_value.date() == date(2030, 1, 10)
        yield


def test_price_sensors_have_a_value_with_supplier_and_empty_date():
    coord = ps.make_coordinator(config=make_config())
    assert coord.priced_quarters()
    for key in ("import_price", "export_price"):
        value = ps.state_of(key, coord)
        assert isinstance(value, float), key


def test_lp_import_price_is_all_in_and_differs_from_export():
    imports, exports = ps.optimizer_input(make_config())
    assert len(imports) == len(exports) == len(ps.MARKET)
    assert imports != list(ps.MARKET)
    assert imports != exports
    # tax and VAT make every import price exceed the market price
    assert all(i > m for i, m in zip(imports, ps.MARKET, strict=True))
    # the sensors show the same series the LP gets
    coord = ps.make_coordinator(config=make_config())
    sensor_imp = ps.attrs_of("import_price", coord)["prices"]["values"]
    # The sensor shows the LP series at its display precision; the 2027 energy
    # tax (#3188) gives the LP values a 7th decimal.
    assert sensor_imp == [round(x, PRICE_SENSOR_PRECISION) for x in imports]
