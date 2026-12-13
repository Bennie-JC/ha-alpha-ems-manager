"""Boiler as a forecast-only load: balance effect, no columns, no write path."""

from __future__ import annotations

import ast
import pathlib

import pytest

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager.ems.assets import (
    BoilerForecastLoad,
    HouseLoad,
    with_boiler,
)

EMS = pathlib.Path(const.__file__).parent / "ems"


def test_flag_off_returns_the_house_load_unchanged() -> None:
    house = HouseLoad((1.0, 2.0, 3.0))
    boiler = BoilerForecastLoad((0.5, 0.5, 0.5))
    assert with_boiler(house, boiler, False) is house
    assert with_boiler(house, None, True) is house


def test_flag_on_adds_to_the_balance_without_columns() -> None:
    house = HouseLoad((1.0, 2.0), (0.5, 1.0), (1.5, 3.0))
    out = with_boiler(house, BoilerForecastLoad((0.5, 1.0)), True)
    assert out.load_kwh(0.5) == [0.75, 1.5]
    assert out.p10_kw == (1.0, 2.0)
    assert out.p90_kw == (2.0, 4.0)
    assert out.variables(2) == [] and out.bounds(2) == [] and out.rows(2, 0) == []


def test_length_mismatch_is_rejected() -> None:
    with pytest.raises(ValueError, match="length"):
        with_boiler(HouseLoad((1.0,)), BoilerForecastLoad((1.0, 1.0)), True)


def test_thermal_series_becomes_electrical_kw() -> None:
    load = BoilerForecastLoad.from_thermal([3.0, 6.0], 3.0)
    assert load.series_kw == (1.0, 2.0)
    with pytest.raises(ValueError, match="cop"):
        BoilerForecastLoad.from_thermal([1.0], 0.0)


def test_control_flag_defaults_off_and_forecast_flag_defaults_off() -> None:
    assert const.DEFAULT_BOILER_FORECAST_ENABLED is False


def _py_files() -> list[pathlib.Path]:
    return sorted(EMS.rglob("*.py"))


def test_no_service_call_in_ems_mentions_a_boiler() -> None:
    """AST: no call in ems/ whose arguments or target mention a boiler."""
    offenders = []
    for path in _py_files():
        for node in ast.walk(ast.parse(path.read_text())):
            if not isinstance(node, ast.Call):
                continue
            text = ast.dump(node).lower()
            if "boiler" in text and any(
                w in text for w in ("service", "async_call", "turn_on", "set_value")
            ):
                offenders.append(f"{path.name}:{node.lineno}")
    assert not offenders


def test_retired_control_confirmed_is_only_named_by_the_migration() -> None:
    root = pathlib.Path(const.__file__).parent
    names = {"CONF_BOILER_CONTROL_CONFIRMED", "boiler_control_confirmed"}
    for path in root.rglob("*.py"):
        if path.name == "__init__.py" and path.parent == root:
            continue  # the 2.5 -> 2.6 migration names it as a plain string
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and node.id in names:
                pytest.fail(f"{path} reads {node.id}")
            if isinstance(node, ast.Constant) and node.value in names:
                pytest.fail(f"{path} reads {node.value!r}")
