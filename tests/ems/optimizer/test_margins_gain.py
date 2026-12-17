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


def test_thin_spread_night_charge_admitted_by_default_blocked_at_margin_005() -> None:
    """Synthetic thin-spread night charge (invented numbers).

    Models the LP rule (the gain after losses must exceed the hurdle); it is
    not an LP solve. Wear is counted once, in the hurdle, so the gain is
    taken before wear.
    """
    from custom_components.alpha_ems_manager.ems.optimizer.margins import (
        effective_hurdle,
    )
    from custom_components.alpha_ems_manager.ems.optimizer.params import (
        resolve_parameters,
    )

    cycle, wear, eta = 10.0, 0.01, 0.95
    p = resolve_parameters({})
    assert p["grid_charge_margin"].value == 0.0
    assert p["minimum_trade_gain"].value == pytest.approx(0.10)
    trade = p["minimum_trade_gain"].value

    def hurdle(margin: float, w: float = wear) -> float:
        return effective_hurdle(trade, cycle, margin, w, eta)

    h_default = hurdle(p["grid_charge_margin"].value)
    h_005 = hurdle(0.05)
    h_002 = hurdle(0.02)
    assert h_005 == pytest.approx(0.0405)
    assert h_002 == pytest.approx(0.0105)
    assert h_default == pytest.approx(0.0005)

    gain = charge_gain_per_ac_kwh(0.10, 0.14404, eta, eta, 0.0)
    assert gain == pytest.approx(0.03, abs=1e-4)

    # Outcomes: admitted with defaults, BLOCKED at margin 0.05, admitted at 0.02.
    assert gain > h_default
    assert not gain > h_005
    assert gain > h_002

    # Wear is counted once: the hurdle falls by exactly wear * eta_charge.
    assert hurdle(0.05, 0.0) - h_005 == pytest.approx(wear * eta)


def test_effective_export_margin_is_max_not_sum() -> None:
    from custom_components.alpha_ems_manager.ems.optimizer.margins import (
        effective_export_margin,
    )

    assert effective_export_margin(0.01, 0.03) == pytest.approx(0.03)
    assert effective_export_margin(0.04, 0.03) == pytest.approx(0.04)
    assert effective_export_margin(0.02, 0.0) == pytest.approx(0.02)
    with pytest.raises(ValueError, match="margins"):
        effective_export_margin(-0.01, 0.0)


def test_effective_export_margin_is_the_max_of_flat_and_uncertainty() -> None:
    from custom_components.alpha_ems_manager.ems.optimizer.margins import (
        effective_export_margin,
    )

    assert effective_export_margin(0.02, 0.01) == 0.02
    assert effective_export_margin(0.02, 0.03) == 0.03  # not 0.05
    assert effective_export_margin(0.0, 0.0) == 0.0
