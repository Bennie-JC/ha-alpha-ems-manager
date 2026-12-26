"""Unit and sign normalisation.

The single most important property asserted here is that an unusable reading
becomes ``None`` and never ``0``. A zero would be learned as a quarter-hour of
no consumption, quietly dragging the household profile down every time a cloud
integration hiccups.
"""

from __future__ import annotations

import math

import pytest

from custom_components.alpha_ems_manager.const import (
    SIGN_BATTERY_NEGATIVE_IS_CHARGE,
    SIGN_BATTERY_POSITIVE_IS_CHARGE,
    SIGN_GRID_NEGATIVE_IS_IMPORT,
    SIGN_GRID_POSITIVE_IS_IMPORT,
)
from custom_components.alpha_ems_manager.normalization import (
    PowerFlows,
    assess_flow_plausibility,
    is_energy_unit,
    is_power_unit,
    normalize_energy_kwh,
    normalize_power_w,
    parse_numeric,
    split_battery_power,
    split_grid_power,
)


@pytest.mark.parametrize(
    ("value", "unit", "expected"),
    [
        (1500, "W", 1500.0),
        ("1500", "W", 1500.0),
        (1.5, "kW", 1500.0),
        ("1.5", "kW", 1500.0),
        (0.0015, "MW", 1500.0),
        (-664, "W", -664.0),
        (0, "W", 0.0),
    ],
)
def test_power_units_normalise_to_watts(value, unit, expected) -> None:
    """W, kW and MW all reduce to watts, sign preserved."""
    assert normalize_power_w(value, unit) == pytest.approx(expected)


@pytest.mark.parametrize(
    ("value", "unit", "expected"),
    [
        (2500, "Wh", 2.5),
        (2.5, "kWh", 2.5),
        (0.0025, "MWh", 2.5),
    ],
)
def test_energy_units_normalise_to_kwh(value, unit, expected) -> None:
    """Wh, kWh and MWh all reduce to kilowatt-hours."""
    assert normalize_energy_kwh(value, unit) == pytest.approx(expected)


@pytest.mark.parametrize(
    "value",
    [
        None,
        "unknown",
        "unavailable",
        "",
        "   ",
        "none",
        "not a number",
        "1,5",
        float("nan"),
        float("inf"),
        float("-inf"),
        True,
        False,
        [1],
        {"a": 1},
    ],
)
def test_unusable_values_become_none_never_zero(value) -> None:
    """Every unusable input normalises to ``None``.

    This is the guard that stops an unavailable sensor from being learned as a
    quarter of zero household consumption.
    """
    assert parse_numeric(value) is None
    assert normalize_power_w(value, "W") is None
    assert normalize_energy_kwh(value, "kWh") is None


def test_nan_is_rejected_rather_than_propagated() -> None:
    """A NaN reading must not leak into arithmetic downstream."""
    result = normalize_power_w(float("nan"), "W")
    assert result is None
    assert not (result is not None and math.isnan(result))


@pytest.mark.parametrize("unit", [None, "", "kWh", "degC", "%", "A", "V"])
def test_unrecognised_power_unit_is_rejected(unit) -> None:
    """An unscalable unit yields ``None`` rather than an unscaled guess."""
    assert normalize_power_w(100, unit) is None


@pytest.mark.parametrize("unit", [None, "", "W", "kW", "%", "A"])
def test_unrecognised_energy_unit_is_rejected(unit) -> None:
    """Energy normalisation is equally strict about units."""
    assert normalize_energy_kwh(100, unit) is None


def test_unit_predicates_agree_with_the_converters() -> None:
    """The config-flow predicates and the converters accept the same units."""
    for unit in ("W", "kW", "MW"):
        assert is_power_unit(unit)
        assert normalize_power_w(1, unit) is not None
    for unit in ("Wh", "kWh", "MWh"):
        assert is_energy_unit(unit)
        assert normalize_energy_kwh(1, unit) is not None
    for unit in (None, "", "degC"):
        assert not is_power_unit(unit)
        assert not is_energy_unit(unit)


# -- battery sign -----------------------------------------------------------


def test_battery_negative_is_charge_matches_alphaess() -> None:
    """The observed -664 W while charging maps to 664 W of charging.

    This is the convention AlphaESS uses and the default this integration ships,
    but it stays configurable because the wider ecosystem disagrees with itself.
    """
    charge, discharge = split_battery_power(-664.0, SIGN_BATTERY_NEGATIVE_IS_CHARGE)
    assert charge == pytest.approx(664.0)
    assert discharge == pytest.approx(0.0)


def test_battery_negative_is_charge_handles_discharge() -> None:
    """A positive reading under the same convention is discharging."""
    charge, discharge = split_battery_power(1264.0, SIGN_BATTERY_NEGATIVE_IS_CHARGE)
    assert charge == pytest.approx(0.0)
    assert discharge == pytest.approx(1264.0)


def test_battery_positive_is_charge_inverts_cleanly() -> None:
    """The opposite convention produces the mirror-image split."""
    charge, discharge = split_battery_power(664.0, SIGN_BATTERY_POSITIVE_IS_CHARGE)
    assert charge == pytest.approx(664.0)
    assert discharge == pytest.approx(0.0)

    charge, discharge = split_battery_power(-1264.0, SIGN_BATTERY_POSITIVE_IS_CHARGE)
    assert charge == pytest.approx(0.0)
    assert discharge == pytest.approx(1264.0)


# -- grid sign --------------------------------------------------------------


def test_grid_positive_is_import() -> None:
    """The common Dutch meter convention splits as expected."""
    imported, exported = split_grid_power(500.0, SIGN_GRID_POSITIVE_IS_IMPORT)
    assert imported == pytest.approx(500.0)
    assert exported == pytest.approx(0.0)

    imported, exported = split_grid_power(-336.0, SIGN_GRID_POSITIVE_IS_IMPORT)
    assert imported == pytest.approx(0.0)
    assert exported == pytest.approx(336.0)


def test_grid_negative_is_import() -> None:
    """The inverted meter convention is supported too."""
    imported, exported = split_grid_power(-500.0, SIGN_GRID_NEGATIVE_IS_IMPORT)
    assert imported == pytest.approx(500.0)
    assert exported == pytest.approx(0.0)


@pytest.mark.parametrize(
    "convention", [SIGN_BATTERY_NEGATIVE_IS_CHARGE, SIGN_BATTERY_POSITIVE_IS_CHARGE]
)
def test_missing_battery_reading_stays_missing(convention) -> None:
    """``None`` propagates so idle and unavailable stay distinguishable."""
    assert split_battery_power(None, convention) == (None, None)


@pytest.mark.parametrize(
    "convention", [SIGN_GRID_POSITIVE_IS_IMPORT, SIGN_GRID_NEGATIVE_IS_IMPORT]
)
def test_missing_grid_reading_stays_missing(convention) -> None:
    """``None`` propagates for the grid split as well."""
    assert split_grid_power(None, convention) == (None, None)


@pytest.mark.parametrize("raw", [-5000.0, -1.0, 0.0, 1.0, 5000.0])
def test_split_components_are_never_negative(raw) -> None:
    """Both halves of every split are non-negative by construction."""
    for convention in (
        SIGN_BATTERY_NEGATIVE_IS_CHARGE,
        SIGN_BATTERY_POSITIVE_IS_CHARGE,
    ):
        for component in split_battery_power(raw, convention):
            assert component is not None and component >= 0
    for convention in (SIGN_GRID_POSITIVE_IS_IMPORT, SIGN_GRID_NEGATIVE_IS_IMPORT):
        for component in split_grid_power(raw, convention):
            assert component is not None and component >= 0


@pytest.mark.parametrize("raw", [-5000.0, -664.0, 0.0, 1264.0])
def test_only_one_direction_is_ever_active(raw) -> None:
    """A flow is either charging or discharging, never both at once."""
    charge, discharge = split_battery_power(raw, SIGN_BATTERY_NEGATIVE_IS_CHARGE)
    assert charge == 0.0 or discharge == 0.0


@pytest.mark.parametrize("unit", ["W", "w", "kW", "KW", "kw", "Kw", "MW", "mw"])
def test_power_unit_match_is_case_insensitive(unit) -> None:
    """The same number in any casing of one unit gives the same watts."""
    scale = {"w": 1.0, "kw": 1_000.0, "mw": 1_000_000.0}[unit.lower()]
    assert normalize_power_w(2, unit) == pytest.approx(2 * scale)


@pytest.mark.parametrize("unit", ["VA", "kVA", "var", "Wh"])
def test_other_power_like_units_stay_unknown(unit) -> None:
    assert normalize_power_w(100, unit) is None


@pytest.mark.parametrize(
    ("unit", "device_class", "state_class", "expected"),
    [
        ("kWh", "energy", "total_increasing", "cumulative_energy"),
        ("kWh", None, "total", "cumulative_energy"),
        ("W", "power", "total_increasing", "cumulative_energy"),
        ("Wh", None, None, "cumulative_energy"),
        ("W", "power", "measurement", "power"),
        ("kW", None, None, "power"),
        ("VA", None, "measurement", "unknown"),
        (None, None, None, "unknown"),
    ],
)
def test_classify_sensor(unit, device_class, state_class, expected) -> None:
    from custom_components.alpha_ems_manager.validation import classify_sensor

    assert classify_sensor(unit, device_class, state_class) == expected


def _flows(house, charge=0.0, discharge=0.0, imp=0.0, exp=0.0, pv=0.0):
    return PowerFlows(
        house_load_w=house,
        pv_w=pv,
        battery_charge_w=charge,
        battery_discharge_w=discharge,
        grid_import_w=imp,
        grid_export_w=exp,
    )


_OK = (True, None)
_RATING = (False, "exceeds_inverter_rating")
_BALANCE = (False, "balance_mismatch")


# Rounded synthetic samples. Expected: (a) 10 kW, (b) 5 kW, (c) no rating.
# The 5 kW rating is synthetic, not the owner's. Four of the five spike samples
# balance on their own, so they are only caught through the rating.
@pytest.mark.parametrize(
    ("flows", "a", "b", "c"),
    [
        (_flows(505, charge=650, imp=1155), _OK, _OK, _OK),
        (_flows(530, discharge=530), _OK, _OK, _OK),
        (_flows(531, discharge=530), _OK, _OK, _OK),
        (_flows(7589, discharge=7300, imp=285), _OK, _RATING, _OK),
        (_flows(5593, discharge=10700, exp=5121), _OK, _RATING, _OK),
        (_flows(1017, discharge=7479, exp=9697), _BALANCE, _BALANCE, _BALANCE),
        (_flows(5091, discharge=11450, exp=6359), _OK, _RATING, _OK),
        (_flows(7850, discharge=7788, imp=62), _OK, _RATING, _OK),
    ],
)
def test_plausibility_synthetic_samples(flows, a, b, c) -> None:
    assert assess_flow_plausibility(flows, 10.0) == a
    assert assess_flow_plausibility(flows, 5.0) == b
    assert assess_flow_plausibility(flows, None) == c


def test_plausibility_pv_none_skips_balance() -> None:
    flows = PowerFlows(
        house_load_w=505,
        pv_w=None,
        battery_charge_w=650,
        battery_discharge_w=0,
        grid_import_w=1155,
        grid_export_w=0,
    )
    assert assess_flow_plausibility(flows, 10.0) == _OK


@pytest.mark.parametrize(
    "field",
    [
        "battery_charge_w",
        "battery_discharge_w",
        "grid_import_w",
        "grid_export_w",
        "house_load_w",
    ],
)
def test_plausibility_rating_breach_per_field(field) -> None:
    # Only the field under test is set; the others are None, so no balance verdict.
    over = PowerFlows(**{field: 6001.0})
    assert assess_flow_plausibility(over, 5.0) == _RATING
    assert assess_flow_plausibility(over, None) == _OK
    at_limit = PowerFlows(**{field: 6000.0})
    assert assess_flow_plausibility(at_limit, 5.0) == _OK


def test_plausibility_all_missing_is_plausible() -> None:
    assert assess_flow_plausibility(PowerFlows(), 5.0) == _OK
    assert assess_flow_plausibility(PowerFlows(), None) == _OK


def test_plausibility_balance_tolerance_edge() -> None:
    # Largest term 4000 W -> tolerance max(500, 1000) = 1000 W.
    at_edge = _flows(4000, discharge=3000)  # residual 1000
    assert assess_flow_plausibility(at_edge, None) == _OK
    over = _flows(4000, discharge=2999)  # residual 1001
    assert assess_flow_plausibility(over, None) == _BALANCE
    # Small flows use the 500 W floor.
    assert assess_flow_plausibility(_flows(500), None) == _OK
    assert assess_flow_plausibility(_flows(501), None) == _BALANCE
