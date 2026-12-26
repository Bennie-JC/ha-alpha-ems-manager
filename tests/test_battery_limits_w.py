"""Physical battery limits of the raw flow meter evidence (config, no literals)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator


def _coord(discharge, charge, ac_kw) -> AlphaEmsCoordinator:
    coord = object.__new__(AlphaEmsCoordinator)
    coord.config = SimpleNamespace(
        battery_max_discharge_kw=discharge, battery_max_charge_kw=charge
    )
    coord._inverter_ac_limit_kw = lambda: ac_kw  # type: ignore[method-assign]
    return coord


def test_configured_limits_are_used_in_watts() -> None:
    assert _coord(7.0, 5.0, 12.0)._battery_limits_w() == (7000.0, 5000.0)


def test_missing_limit_falls_back_to_1_2_times_inverter_ac() -> None:
    discharge, charge = _coord(None, 5.0, 10.0)._battery_limits_w()
    assert discharge == pytest.approx(12_000.0)
    assert charge == 5000.0


def test_without_config_or_inverter_limit_there_are_no_limits() -> None:
    assert _coord(None, None, None)._battery_limits_w() is None
    assert _coord(7.0, None, None)._battery_limits_w() is None
