"""Spread after round-trip efficiency and wear (invented numbers)."""

import pytest

from custom_components.alpha_ems_manager.ems.optimizer.margins import (
    charge_gain_per_ac_kwh,
)


def test_gain_is_spread_after_losses_and_wear() -> None:
    assert charge_gain_per_ac_kwh(0.10, 0.40, 0.9, 0.9, 0.0) == pytest.approx(
        0.40 * 0.81 - 0.10
    )
    assert charge_gain_per_ac_kwh(0.10, 0.40, 0.9, 0.9, 0.1) == pytest.approx(
        0.40 * 0.81 - 0.10 - 0.09
    )


def test_flat_price_never_pays() -> None:
    assert charge_gain_per_ac_kwh(0.20, 0.20, 0.95, 0.95, 0.0) < 0


def test_rejects_bad_efficiency() -> None:
    with pytest.raises(ValueError, match="efficiencies"):
        charge_gain_per_ac_kwh(0.1, 0.2, 0.0, 0.9, 0.0)


def test_resolved_defaults_feed_the_hurdle_unchanged() -> None:
    from custom_components.alpha_ems_manager.ems.optimizer.margins import (
        effective_hurdle,
    )
    from custom_components.alpha_ems_manager.ems.optimizer.params import (
        resolve_parameters,
    )

    p = resolve_parameters({})
    assert effective_hurdle(
        p["minimum_trade_gain"].value, 10.0, p["grid_charge_margin"].value, 0.0, 0.95
    ) == pytest.approx(0.10 / 10.0)
