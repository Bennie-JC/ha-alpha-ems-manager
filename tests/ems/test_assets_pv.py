"""PV array and inverter model."""

from __future__ import annotations

import math

import pytest

from custom_components.alpha_ems_manager.ems.assets.pv import (
    InverterSpec,
    PvArray,
    PvSystem,
)

INV = InverterSpec(max_ac_kw=5.0, curtail_supported=False)


def test_total_kwp_sums_arrays() -> None:
    s = PvSystem([PvArray("array_a", 3.0), PvArray("array_b", 1.5)], INV)
    assert s.total_kwp == pytest.approx(4.5)


def test_empty_system_has_zero_kwp() -> None:
    assert PvSystem([], INV).total_kwp == 0


@pytest.mark.parametrize("kwp", [-0.1, math.nan, math.inf])
def test_bad_kwp_raises(kwp: float) -> None:
    with pytest.raises(ValueError, match="kWp"):
        PvArray("array_a", kwp)


def test_zero_kwp_allowed() -> None:
    assert PvArray("array_a", 0.0).kwp == 0.0


def test_empty_name_raises() -> None:
    with pytest.raises(ValueError, match="name"):
        PvArray("", 1.0)


@pytest.mark.parametrize("ac", [0.0, -1.0, math.nan, math.inf])
def test_bad_ac_limit_raises(ac: float) -> None:
    with pytest.raises(ValueError, match="max_ac_kw"):
        InverterSpec(max_ac_kw=ac, curtail_supported=True)


def test_non_finite_curtail_price_raises() -> None:
    with pytest.raises(ValueError, match="curtail_min_price"):
        InverterSpec(5.0, True, curtail_min_price_eur_kwh=math.nan)


def test_inverter_defaults() -> None:
    assert INV.curtail_min_price_eur_kwh == 0.0
    assert not INV.curtail_supported


def test_duplicate_names_raise() -> None:
    with pytest.raises(ValueError, match="unique"):
        PvSystem([PvArray("array_a", 1.0), PvArray("array_a", 2.0)], INV)
