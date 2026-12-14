"""A missing price or tariff component is never counted as 0 EUR."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.economic_snapshot import (
    EconomicInterval,
    _day_block,
)


def _entry(index: int, imp: float | None, exp: float | None) -> EconomicInterval:
    return EconomicInterval(
        index=index,
        action="hold",
        start_energy_dc_kwh=5.0,
        battery_delta_dc_kwh=0.0,
        battery_charge_ac_kwh=0.0,
        battery_discharge_ac_kwh=0.0,
        grid_import_kwh=1.0,
        grid_export_kwh=2.0,
        pv_curtailed_kwh=0.0,
        cost_eur=0.0,
        import_price_eur_kwh=imp,
        export_price_eur_kwh=exp,
        run_start=False,
        idle_import_kwh=2.0,  # avoided = 2.0 - 1.0
    )


def test_unpriced_entry_adds_nothing_and_is_counted():
    block = _day_block(
        (_entry(0, 0.30, 0.10), _entry(1, None, None)), fee_per_start_eur=0
    )
    assert block["grid_import_cost_eur"] == pytest.approx(0.30)
    assert block["export_revenue_eur"] == pytest.approx(0.20)
    assert block["avoided_import_no_battery_eur"] == pytest.approx(0.30)
    assert block["unpriced_intervals"] == 1
    assert block["intervals"] == 2


def test_only_one_missing_side_still_counts_the_interval_once():
    block = _day_block((_entry(0, 0.30, None),), fee_per_start_eur=0)
    assert block["unpriced_intervals"] == 1
    assert block["export_revenue_eur"] == 0.0


def test_fully_priced_day_has_zero_unpriced_and_empty_day_too():
    assert (
        _day_block((_entry(0, 0.3, 0.1),), fee_per_start_eur=0)["unpriced_intervals"]
        == 0
    )
    assert _day_block((), fee_per_start_eur=0)["unpriced_intervals"] == 0


def test_a_real_zero_price_is_priced_not_unpriced():
    block = _day_block((_entry(0, 0.0, 0.0),), fee_per_start_eur=0)
    assert block["unpriced_intervals"] == 0
