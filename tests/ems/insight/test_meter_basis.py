"""Pure meter-basis helper (#3712). Synthetic."""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from custom_components.alpha_ems_manager.ems.insight.meter_basis import (
    meter_basis_diff,
    meter_basis_eur,
)


@dataclass
class R:
    energy_kwh: float
    coverage: float = 1.0


def test_constant_offset_gives_the_signed_difference() -> None:
    kwh, reason = meter_basis_diff(R(0.131), R(0.0), R(0.125), R(0.0))
    assert kwh == pytest.approx(0.006)
    assert reason is None


def test_export_quarter_is_signed_not_clamped() -> None:
    kwh, reason = meter_basis_diff(R(0.0), R(0.100), R(0.0), R(0.1125))
    assert kwh == pytest.approx(0.0125)
    kwh, _ = meter_basis_diff(R(0.0), R(0.1125), R(0.0), R(0.100))
    assert kwh == pytest.approx(-0.0125)
    assert reason is None


@pytest.mark.parametrize("missing", range(4))
def test_missing_or_low_coverage_is_none_with_reason(missing: int) -> None:
    for broken in (None, R(0.1, coverage=0.5)):
        parts = [R(0.1), R(0.0), R(0.1), R(0.0)]
        parts[missing] = broken
        assert meter_basis_diff(*parts) == (None, "low_coverage")


def test_eur_is_kwh_times_price_and_none_without_either() -> None:
    assert meter_basis_eur(0.01, 0.30) == pytest.approx(0.003)
    assert meter_basis_eur(0.01, None) is None
    assert meter_basis_eur(None, 0.30) is None
    assert meter_basis_eur(0.0, 0.30) == 0.0
