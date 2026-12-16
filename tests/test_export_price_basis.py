"""Export price sensor: the export basis is truthful under netting."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import MagicMock

import pytest

from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager.const import (
    EXPORT_BASIS_MARGINAL_NETTING_BLEND,
    EXPORT_BASIS_NETTING_IMPORT_PRICE,
    EXPORT_BASIS_SUPPLIER_FEED_IN,
)
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator

IMPORT = 0.30
EXPORT = 0.30  # netting: the export column equals the import price


def _coordinator(start: datetime, supplier: float | None) -> MagicMock:
    coord = MagicMock(spec=AlphaEmsCoordinator)
    coord.display_price_rows.return_value = [(start, 0.1, IMPORT, EXPORT)]
    coord.price_rows_unconfirmed.return_value = False
    coord.current_prices.return_value = (IMPORT, supplier)
    return coord


def _attrs(monkeypatch, start: datetime, supplier: float | None) -> dict:
    monkeypatch.setattr(sensor_module.dt_util, "utcnow", lambda: start)
    monkeypatch.setattr(sensor_module, "unconfirmed_components", lambda c: [])
    description = next(d for d in sensor_module.SENSORS if d.key == "export_price")
    return description.attributes_fn(_coordinator(start, supplier))


def test_last_netting_day_names_the_import_price(monkeypatch):
    attrs = _attrs(monkeypatch, datetime(2026, 12, 31, 10, 0, tzinfo=UTC), 0.159)
    assert attrs["export_basis"] == EXPORT_BASIS_NETTING_IMPORT_PRICE
    assert attrs["plan_export_basis"] == EXPORT_BASIS_MARGINAL_NETTING_BLEND


def test_first_day_after_netting_names_the_feed_in(monkeypatch):
    attrs = _attrs(monkeypatch, datetime(2027, 1, 1, 10, 0, tzinfo=UTC), 0.159)
    assert attrs["export_basis"] == EXPORT_BASIS_SUPPLIER_FEED_IN


def test_supplier_feed_in_is_shown_when_known(monkeypatch):
    attrs = _attrs(monkeypatch, datetime(2026, 12, 31, 10, 0, tzinfo=UTC), 0.159)
    assert attrs["supplier_feed_in_eur_kwh"] == pytest.approx(0.159)


@pytest.mark.parametrize("supplier", [None, "n/a"])
def test_supplier_feed_in_is_none_when_unknown(monkeypatch, supplier):
    attrs = _attrs(monkeypatch, datetime(2026, 12, 31, 10, 0, tzinfo=UTC), supplier)
    assert attrs["supplier_feed_in_eur_kwh"] is None


def test_the_state_value_is_unchanged(monkeypatch):
    start = datetime(2026, 12, 31, 10, 0, tzinfo=UTC)
    monkeypatch.setattr(sensor_module.dt_util, "utcnow", lambda: start)
    description = next(d for d in sensor_module.SENSORS if d.key == "export_price")
    assert description.value_fn(_coordinator(start, 0.159)) == EXPORT
