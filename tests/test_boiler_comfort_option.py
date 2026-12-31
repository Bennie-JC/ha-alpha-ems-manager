"""Boiler comfort option constant and the resolve helper (shadow, no consumer)."""

from __future__ import annotations

import pathlib

import pytest

from custom_components.alpha_ems_manager.const import (
    CONF_BOILER_COMFORT_C,
    CONF_BOILER_T_MAX_C,
    CONF_BOILER_T_MIN_C,
)
from custom_components.alpha_ems_manager.ems.assets.boiler_comfort import (
    ERR_COMFORT_ABOVE_MAX,
    ERR_COMFORT_BELOW_MIN,
    ERR_MIN_ABOVE_MAX,
    ERR_NOT_NUMERIC,
    derive_comfort_c,
    resolve_boiler_comfort,
)

MIN, MAX, COM = CONF_BOILER_T_MIN_C, CONF_BOILER_T_MAX_C, CONF_BOILER_COMFORT_C


def test_constant_value() -> None:
    assert CONF_BOILER_COMFORT_C == "boiler_comfort_c"


@pytest.mark.parametrize(
    ("lo", "hi"), [(10, 20), (30.5, 31.5), (0, 100), (-5, 5), (7, 7)]
)
def test_absent_option_is_derived_inside_band(lo: float, hi: float) -> None:
    res = resolve_boiler_comfort({MIN: lo, MAX: hi})
    assert res.error is None
    assert lo <= res.comfort_c <= hi
    assert res.comfort_c == derive_comfort_c(lo, hi) == (lo + hi) / 2


def test_absent_everything_is_inside_default_band() -> None:
    res = resolve_boiler_comfort({})
    assert res.error is None and res.min_c <= res.comfort_c <= res.max_c


def test_none_comfort_is_derived() -> None:
    assert resolve_boiler_comfort({MIN: 10, MAX: 20, COM: None}).comfort_c == 15.0


@pytest.mark.parametrize("bad", ["abc", True, [], float("nan"), float("inf")])
def test_non_numeric_comfort(bad: object) -> None:
    res = resolve_boiler_comfort({MIN: 10, MAX: 20, COM: bad})
    assert res.error == ERR_NOT_NUMERIC
    assert 10 <= res.comfort_c <= 20


def test_non_numeric_bound() -> None:
    res = resolve_boiler_comfort({MIN: "x", MAX: 20})
    assert res.error == ERR_NOT_NUMERIC


@pytest.mark.parametrize(
    ("opts", "err", "value"),
    [
        ({MIN: 10, MAX: 20, COM: 5}, ERR_COMFORT_BELOW_MIN, 10.0),
        ({MIN: 10, MAX: 20, COM: 25}, ERR_COMFORT_ABOVE_MAX, 20.0),
        ({MIN: 20, MAX: 10, COM: 15}, ERR_MIN_ABOVE_MAX, 20.0),
    ],
)
def test_out_of_order_reports_error_and_clamps(opts, err, value) -> None:
    res = resolve_boiler_comfort(opts)
    assert res.error == err
    assert res.comfort_c == value


def test_all_equal_is_valid() -> None:
    res = resolve_boiler_comfort({MIN: 12, MAX: 12, COM: 12})
    assert res.error is None and res.comfort_c == 12.0


def test_numeric_string_and_inside_value_kept() -> None:
    res = resolve_boiler_comfort({MIN: "10", MAX: 20, COM: "12.5"})
    assert res.error is None and res.comfort_c == 12.5


def test_no_other_module_reads_the_key() -> None:
    root = pathlib.Path(__file__).parent.parent / "custom_components"
    users = {
        str(p.relative_to(root))
        for p in root.rglob("*.py")
        if "CONF_BOILER_COMFORT_C" in p.read_text()
        or '"boiler_comfort_c"' in p.read_text()
    }
    # Shadow: only the constant, the helper, the migration and the config
    # surfaces (forms, keymap) know the key; no runtime consumer reads it.
    assert users == {
        "alpha_ems_manager/__init__.py",
        "alpha_ems_manager/config_flow.py",
        "alpha_ems_manager/config_keymap.py",
        "alpha_ems_manager/const.py",
        "alpha_ems_manager/ems/assets/boiler_comfort.py",
    }
